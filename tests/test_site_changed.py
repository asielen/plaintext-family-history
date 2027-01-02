"""
test_site_changed.py - `fha site --changed` (tools/site_changes.py).

After an edit the researcher can rebuild only the pages it reaches. Each
case edits a copy of example-archive, catches the index up, runs the
`--changed` build on top of the last build's folder and compares it, file
by file, with a full build into an empty folder (tests/site_equivalence.py).
What the quick build can rebuild exactly must come out byte for byte the
same. What it notes for the next full build instead (a changed relationship
wording, a privacy change) must be in the folder's pending-rebuild log, and
only the pages that log names may differ; a privacy change also puts the
"not ready to share" file in a shared folder, and a full build clears both
and removes the withheld person or claim from every file. Only a missing or
foreign build record, a hand-edited folder, or a shared page that went still
build everything at once. The log itself and `fha lint`'s W204 levels are
checked too.
"""

from __future__ import annotations

import atexit
import contextlib
import io
import json
import os
import random
import re
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import index as index_mod  # noqa: E402
from site_equivalence import site_differences, site_files, full_build_files  # noqa: E402

from fha import _load_site_module  # noqa: E402
import _lib  # noqa: E402
import site_changes  # noqa: E402
import site_journal  # noqa: E402
import site_menu  # noqa: E402
import site_noop  # noqa: E402
import site_shared  # noqa: E402

site = _load_site_module()

ARTHUR = 'people/stubs/penrose__arthur_p-scy53nxt2z.md'
THOMAS = 'people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/hartley__thomas_edward_p-de957bcda1.md'
JAMES = "people/002 James Robert Bradford [Alex]/bradford__james_robert_p-2b3c4d5e6f.md"
CALVIN = 'people/stubs/hartley__calvin_george_p-fa7541e871.md'
NOTES = 's-fa1234567b'      # the Hartley family notes, a typescript naming Calvin
MARRIAGE_1898 = 'sources/vital-record/calvin-hartley-marriage-1898_s-fb2345678c.md'
CENSUS_1880 = 'sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md'
OBITUARY_1948 = 'sources/newspaper/fairview-gazette-hartley-obituary-1948_s-vme3hhkdm1.md'
HOME = 'notes/home.md'
LODGE_ROSTER = 'sources/other/hartley-lodge-roster_s-3m7k9n2p4q.md'
PORTRAIT = 'sources/photos/thomas-hartley-studio-portrait_s-a4pr5tpsmt.md'


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


def _touch_later(path: Path) -> None:
    """Give an edited file the time of the edit (a rename keeps the old
    one), as an editor would."""
    now = time.time_ns()
    os.utime(path, ns=(now, now))


# example-archive's photo catalog as `fha photoindex` leaves it, written by
# hand so the cases need no exiftool: (path, group, primary, role, caption,
# date, source), and each file's keywords, people and named faces.
_PHOTOS = [
    ('bradford-home-1954.jpg', 'bradford-home-1954', 1, None, None, None, None),
    ('caleb-chastina-hartley-back.jpg', 'caleb-chastina-hartley', 0, 'back',
     'Father and Mother, at home', None, None),
    ('caleb-chastina-hartley-crop.jpg', 'caleb-chastina-hartley', 0, 'crop', None, None, None),
    ('caleb-chastina-hartley.jpg', 'caleb-chastina-hartley', 1, None, None, None, None),
    ('calvin-hartley-garden.jpg', 'calvin-hartley-garden', 1, None, None, None, None),
    ('clara-frost-portrait.jpg', 'clara-frost-portrait', 1, None, None, None, None),
    ('coronado-tent-city-postcard.jpg', 'coronado-tent-city-postcard', 1, None, None, None, None),
    ('ethel-hartley-portrait.jpg', 'ethel-hartley-portrait', 1, None, None, None, None),
    ('frances-hartley-winter.jpg', 'frances-hartley-winter', 1, None, None, '1937-01-27', None),
    ('hartley-family-gathering.jpg', 'hartley-family-gathering', 1, None, None, None, None),
    ('margaret-cole-portrait.jpg', 'margaret-cole-portrait', 1, None, None, None, None),
    ('thomas-hartley-portrait.jpg', None, 1, None, None, None, 's-a4pr5tpsmt'),
]
_PHOTO_KEYWORDS = {
    'bradford-home-1954.jpg': ['PUBLISH: Family Site', 'RELATED: p-2b3c4d5e6f',
                               'RELATED: l-7c1a9f4e22'],
    'caleb-chastina-hartley.jpg': ['PUBLISH: Family Site', 'RELATED: l-7c1a9f4e22',
                                   'ALBUM: Old Fairview'],
    'clara-frost-portrait.jpg': ['p-7g8h9jkamb', 'PUBLISH: Family Site'],
    'frances-hartley-winter.jpg': ['snow', 'p-83e768cacb', 'PUBLISH: Family Site'],
    'hartley-family-gathering.jpg': ['PUBLISH: Family Site', 'RELATED: e-ghwvgcn0g7',
                                     'RELATED: l-7c1a9f4e22', 'ALBUM: Old Fairview'],
    'thomas-hartley-portrait.jpg': ['SOURCE: s-a4pr5tpsmt', 'p-de957bcda1'],
}
_PHOTO_PEOPLE = {
    'caleb-chastina-hartley.jpg': [('p-075114a0f8', 'name-match'), ('p-d00c678c1a', 'name-match')],
    'caleb-chastina-hartley-back.jpg': [('p-075114a0f8', 'name-match'),
                                        ('p-d00c678c1a', 'name-match')],
    'caleb-chastina-hartley-crop.jpg': [('p-075114a0f8', 'name-match'),
                                        ('p-d00c678c1a', 'name-match')],
    'clara-frost-portrait.jpg': [('p-7g8h9jkamb', 'pid-keyword')],
    'frances-hartley-winter.jpg': [('p-83e768cacb', 'pid-keyword')],
    'thomas-hartley-portrait.jpg': [('p-de957bcda1', 'pid-keyword')],
}
_PHOTO_FACES = {
    'caleb-chastina-hartley.jpg': [
        ('Chastina Augusta Reed', '{"H":0.109,"Unit":"normalized","W":0.117,"X":0.345,"Y":0.234}'),
        ('Caleb Comstock Hartley', '{"H":0.117,"Unit":"normalized","W":0.164,"X":0.626,"Y":0.211}')],
}


def write_photo_catalog(root: Path, *, extra_keywords: dict | None = None,
                        captions: dict | None = None, later: int = 10_000,
                        extra_people: dict | None = None, folders: dict | None = None,
                        extra_files: dict | None = None) -> None:
    """example-archive's photo catalog (`_PHOTOS`), fresh, as `fha
    photoindex` writes it after a scan; the file is made anew each time, as
    a rescan touches it even when nothing in it changed. `captions` sets a
    file's caption; `later` is how many seconds ahead the file's time is;
    `extra_people` adds people a file's tags name, (p-id, how) pairs;
    `folders` puts a file in a folder under `photos/`, where it was moved;
    `extra_files` adds other files the catalog lists ({archive path:
    keywords})."""
    import sqlite3
    from photoindex import _DDL
    path = root / '.cache' / 'photos.sqlite'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    conn = sqlite3.connect(str(path))
    conn.executescript(_DDL)
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('build_config', ?)",
                 ('{"photos_ignore": [], "photos_root": "photos"}',))
    for rel, keywords in (extra_files or {}).items():
        st = (root / rel).stat()
        conn.execute('INSERT INTO photos(path, mtime, size, is_primary) VALUES (?,?,?,1)',
                     (rel, st.st_mtime, st.st_size))
        for kw in keywords:
            conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (rel, kw))
    for name, group, primary, role, caption, edtf, sid in _PHOTOS:
        rel = f'photos/{(folders or {})[name]}/{name}' if name in (folders or {}) else f'photos/{name}'
        caption = (captions or {}).get(name, caption)
        group = group and f'STEM:photos:{group}' or f'SOURCE:{sid}'
        st = (root / rel).stat()
        conn.execute('INSERT INTO photos(path, mtime, size, caption, edtf, source_id, group_id, '
                     'is_primary, variant_role) VALUES (?,?,?,?,?,?,?,?,?)',
                     (rel, st.st_mtime, st.st_size, caption, edtf, sid, group, primary, role))
        if primary:
            conn.execute('INSERT INTO photo_groups(group_id, primary_path, edtf_resolved, '
                         'file_count) VALUES (?,?,?,?)',
                         (group, rel, edtf, sum(1 for p in _PHOTOS if p[1] == group[12:])
                          or 1))
        for kw in _PHOTO_KEYWORDS.get(name, []) + (extra_keywords or {}).get(name, []):
            conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (rel, kw))
        for pid, via in _PHOTO_PEOPLE.get(name, []) + (extra_people or {}).get(name, []):
            conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                         (rel, pid, via))
        for face, area in _PHOTO_FACES.get(name, []):
            conn.execute('INSERT INTO photo_face_regions(path, name, region_type, area_json) '
                         'VALUES (?,?,?,?)', (rel, face, 'Face', area))
    conn.commit()
    conn.close()
    when = time.time() + later
    os.utime(path, (when, when))
    _lib.write_path_manifest(_lib.photoindex_manifest_path(root), {
        **{_lib.path_to_alias(p, 'photos', {}, root): p.stat().st_mtime
           for p in (root / 'photos').rglob('*') if p.is_file()},
        **_lib.photoindex_record_manifest(root)})


# Every case starts from the same thing: example-archive plus the class's own
# changes (`prepare_archive`), indexed and built once in full. That start is
# built once a test run per kind of start (the process's first case of that
# kind builds it as before and keeps a copy); every later case copies the
# copy (a fraction of a second) instead of building again. A case never
# touches the kept copy: it edits its own.
_STARTS: dict[tuple, tuple[Path, Path, Path]] = {}
_STARTS_TMP: tempfile.TemporaryDirectory | None = None


def _start_dir() -> Path:
    global _STARTS_TMP
    if _STARTS_TMP is None:
        _STARTS_TMP = tempfile.TemporaryDirectory()
        atexit.register(_STARTS_TMP.cleanup)
    return Path(_STARTS_TMP.name)


def reads_the_start_only(test):
    """Mark a test that only reads the start as built (it edits nothing and
    builds nothing): once the start is kept, it reads the kept copy itself,
    read only, instead of copying it first."""
    test.reads_the_start_only = True
    return test


class _ArchiveCase(unittest.TestCase):
    """A fresh copy of example-archive, indexed, with one full build of its
    site (and that build's record) in `self.out`."""

    linked = False
    # With the example archive's photo catalog (`write_photo_catalog`), so
    # the site has its photo pages and galleries.
    photos = False

    def _start_key(self) -> tuple:
        return (type(self).prepare_archive, self.linked, getattr(self, 'recording_ok', None),
                self.photos)

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        self.out = Path(self._tmp.name) / 'site'
        key = self._start_key()
        kept = _STARTS.get(key)
        if kept is not None:
            if getattr(getattr(self, self._testMethodName), 'reads_the_start_only', False):
                self.root, self.out = kept[0] / 'archive', kept[0] / 'site'
                return
            self._copy_start(kept)
            return
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        self.prepare_archive()
        _quiet(index_mod.build_index, self.root, {})
        if self.photos:
            write_photo_catalog(self.root)
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked)
        self.assertEqual(result['status'], 'ok', result['messages'])
        keep = _start_dir() / f'start{len(_STARTS)}'
        shutil.copytree(self._tmp.name, keep, ignore=shutil.ignore_patterns('site-full'))
        _STARTS[key] = (keep, self.root, self.out)

    def _copy_start(self, kept: tuple[Path, Path, Path]) -> None:
        """This case's own copy of the kept start. The build record is named
        for the site folder's path, so it moves to this copy's name."""
        folder, built_root, built_out = kept
        shutil.copytree(folder / 'archive', self.root)
        shutil.copytree(folder / 'site', self.out)
        record = self.root / site_changes.MANIFEST_DIR / site_changes.manifest_path(
            self.root, built_out).name
        text = record.read_text(encoding='utf-8')
        # The record names the files a page read by full path.
        for form in (str, Path.as_posix):
            text = text.replace(json.dumps(form(built_root), ensure_ascii=False)[1:-1],
                                json.dumps(form(self.root), ensure_ascii=False)[1:-1])
        record.unlink()
        journal = site_changes.manifest_path(self.root, self.out)
        journal.write_text(text, encoding='utf-8')
        # The key that lets a quick build with nothing to do stop at once
        # (`site_noop`) moves with it, naming this copy's folder and journal.
        key = self.root / site_changes.MANIFEST_DIR / site_journal.key_path(
            self.root, built_out).name
        if key.is_file():
            text = key.read_text(encoding='utf-8')
            for form in (str, Path.as_posix):
                text = text.replace(json.dumps(form(built_root), ensure_ascii=False)[1:-1],
                                    json.dumps(form(self.root), ensure_ascii=False)[1:-1])
            data = json.loads(text)
            data['out'] = site_noop._out_key(self.out)
            data['journal'] = site_journal.file_sig(journal)
            key.unlink()
            site_journal.key_path(self.root, self.out).write_text(json.dumps(data),
                                                                  encoding='utf-8')

    def prepare_archive(self) -> None:
        """Changes to the archive before its first index and build."""

    # - edits -

    def edit(self, rel: str, old: str, new: str, count: int = 1) -> None:
        path = self.root / rel
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text, f'{old!r} not in {rel}')
        path.write_text(text.replace(old, new, count), encoding='utf-8', newline='\n')
        _touch_later(path)

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')
        _touch_later(path)

    # - builds -

    def changed_build(self) -> dict:
        """Catch the index up, as every write command does, then `--changed`.
        With photos, the catalog is scanned again first, as the owner does
        after an edit (a person's record is part of its freshness)."""
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        if self.photos:
            write_photo_catalog(self.root, extra_keywords=getattr(self, 'extra_keywords', None),
                                captions=getattr(self, 'captions', None),
                                extra_files=getattr(self, 'extra_files', None))
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return result

    def assert_matches_full(self, msg: str = '') -> dict[str, bytes]:
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        got = site_files(self.out)
        if site_changes.NOT_READY_FILE in got:
            # A shared folder a quick build left anything in (a `links` or
            # `related` entry, say) says it is not ready to share until the
            # full build; every page still matches one.
            self.assertTrue(self.pending(), 'not ready to share, with nothing waiting')
            del got[site_changes.NOT_READY_FILE]
        lines = site_differences(got, want)
        if lines:
            self.fail((msg + ': ' if msg else '') + '; '.join(lines))
        return want

    def assert_matches_full_but_pending(self, exact_for=(), withheld: str | None = None,
                                        words_of: tuple = ()) -> None:
        """The folder matches a full build byte for byte except the pages the
        pending-rebuild log says may wait (`site_changes.pending_pages`: the
        pages that can show a record it names), and the "not ready to share"
        file. `exact_for` names the records whose files the test edited: the
        build reaches every page that shows them, so those pages must be
        exact even when the log names the record too. `withheld` must be in
        no page that has to be exact. Only a `*` entry lets any page differ,
        and even then the set of record pages must match a full build's: a
        page that has to go is gone at once, and a new page exists.

        For test writers: `pages_naming` maps a logged record broadly (on a
        connected family a privacy entry can cover most pages, and it does
        not read prose links), so a privacy test stays strict only through
        `exact_for` and `withheld`. Pass both whenever the test edits a
        record and withholds something."""
        import sqlite3
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        got = {k: v for k, v in site_files(self.out).items()
               if k != site_changes.NOT_READY_FILE}
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        try:
            allowed = site_changes.pending_pages(self.root, self.out, conn)
            exact = site_changes.pages_naming(conn, exact_for) if exact_for else set()
        finally:
            conn.close()
        self.assertTrue(self.pending(), 'expected something left for a full build')
        if allowed is None:
            pages = ('persons/', 'sources/', 'places/', 'events/')
            self.assertEqual(sorted(k for k in got if k.startswith(pages)),
                             sorted(k for k in want if k.startswith(pages)))
            return
        allowed -= exact
        self.assertEqual(sorted(k for k in set(got) ^ set(want) if k not in allowed), [])
        differ = sorted(k for k in set(got) & set(want) if got[k] != want[k])
        self.assertEqual([k for k in differ if k not in allowed], [], differ)
        if withheld:
            # `words_of`: records whose own words may print the name (SPEC 21).
            for sid in words_of:
                rel = f'sources/{sid}.html'
                got[rel] = re.sub(rb'<section id="transcription" class="section section-transcription source-reads".*?</section>', b'',
                                  got[rel], flags=re.S)
            needle = withheld.encode('utf-8')
            self.assertEqual([k for k, v in got.items() if k not in allowed and needle in v], [])

    def file_times(self) -> dict[str, int]:
        return {rel: os.stat(self.out / rel).st_mtime_ns for rel in site_files(self.out)}

    def assert_rewrites_only_what_changes(self, edit, changed=()) -> dict:
        """Run `edit`, then a quick build: no file whose bytes come out the
        same was written again (its time is the same), each of `changed`
        was, and the folder matches a full build."""
        before, times = site_files(self.out), self.file_times()
        edit()
        result = self.changed_build()
        self.assert_targeted(result)
        after, times_after = site_files(self.out), self.file_times()
        rewritten = sorted(rel for rel, data in before.items()
                           if after.get(rel) == data and times_after[rel] != times[rel])
        self.assertEqual(rewritten, [], 'files written again with the same bytes')
        for rel in changed:
            self.assertNotEqual(after[rel], before[rel], rel)
        self.assert_matches_full()
        return result

    def pending(self) -> list[tuple[str, str]]:
        """What the folder's pending-rebuild log holds."""
        return _lib.pending_rebuild_read(_lib.pending_rebuild_path(
            self.root, site_changes.log_target(self.out)))[1]

    def assert_privacy_waiting(self, result: dict, *ids: str, exact_for=(),
                               withheld: str | None = None, words_of: tuple = ()) -> None:
        """A privacy change was noted, not built: the log names it, the
        shared folder says it is not ready to share, and every page but the
        ones the log names matches a full build (`exact_for`, `withheld`:
        `assert_matches_full_but_pending`)."""
        self.assert_targeted(result)
        entries = self.pending()
        for rid in ids:
            self.assertIn((rid, 'privacy'), entries)
        self.assertTrue(any(reason == 'privacy' for _e, reason in entries), entries)
        self.assertTrue((self.out / site_changes.NOT_READY_FILE).is_file())
        self.assertTrue(any('before sharing' in n for n in result['notes']), result['notes'])
        self.assert_matches_full_but_pending(exact_for, withheld, words_of)

    def full_build(self) -> dict:
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assertEqual(self.pending(), [])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        return result

    def assert_targeted(self, result: dict) -> None:
        self.assertIsNotNone(result['rebuilt'], f'expected a targeted build: {result["notes"]}')

    def assert_full(self, result: dict) -> None:
        self.assertIsNone(result['rebuilt'], 'expected every page to be built')

    def assert_somewhere(self, text: str) -> None:
        """`text` is in the site before the edit, so its absence after
        means something."""
        needle = text.encode('utf-8')
        self.assertTrue(any(needle in data for data in site_files(self.out).values()), text)

    def assert_nowhere(self, text: str, words_of: tuple = ()) -> None:
        """`text` appears in no file of the site folder (SPEC §21), except
        in the own words ("Transcript") of the records `words_of`: a
        record kept for a dead person's facts may print a living person's
        name there, but never lists, links or labels him."""
        needle = text.encode('utf-8')
        files = site_files(self.out)
        for sid in words_of:
            rel = f'sources/{sid}.html'
            files[rel] = re.sub(rb'<section id="transcription" class="section section-transcription source-reads".*?</section>', b'',
                                files[rel], flags=re.S)
        found = [rel for rel, data in files.items() if needle in data]
        self.assertEqual(found, [], f'{text!r} still in {found[:5]}')

    def assert_calvin_unnamed(self) -> None:
        """Calvin, newly living, is gone from every page; the Hartley
        family notes, kept for the dead family's facts, may still print his
        name in their own typed words (SPEC §21), never as a link."""
        self.assert_nowhere('Calvin George Hartley', words_of=(NOTES,))
        self.assert_nowhere('p-fa7541e871')


class TestChangedBuildBattery(_ArchiveCase):
    """One edit at a time; each `--changed` build must equal a full build."""

    def test_nothing_changed_rebuilds_no_record_page(self) -> None:
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual([k for k in result['rebuilt'] if not k.startswith('e:')], [])
        self.assert_matches_full()

    def test_claim_rejected(self) -> None:
        self.edit(CENSUS_1880, 'status: accepted', 'status: rejected')
        self.changed_build()
        self.assert_matches_full()

    def test_claim_accepted(self) -> None:
        self.edit(PORTRAIT, 'status: suggested', 'status: accepted')
        self.changed_build()
        self.assert_matches_full()

    def test_fact_edited(self) -> None:
        self.edit(MARRIAGE_1898, 'value: Calvin George Hartley married Harriet Frances Webb, 22 April 1898',
                  'value: Calvin George Hartley married Harriet Frances Webb at the courthouse, 22 April 1898')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()

    def test_claim_date_edited(self) -> None:
        self.edit(MARRIAGE_1898, 'date: 1898-04-22', 'date: 1898-04-23')
        self.changed_build()
        self.assert_matches_full()

    def test_a_changed_date_rewrites_the_home_pages_calendar_data(self) -> None:
        """With the calendar on, the dates near today come from a data file
        the home page loads; a corrected wedding day must reach it in a quick
        build, and the quick build must match a full one."""
        self.edit('fha.yaml', '  timeline_record_pictures: true', '  calendar: true\n  timeline_record_pictures: true')
        self.changed_build()
        data = self.out / 'data' / 'calendar-data.js'
        self.assertIn('"04-22"', data.read_text(encoding='utf-8'))
        self.edit(MARRIAGE_1898, 'date: 1898-04-22', 'date: 1898-04-23')
        self.changed_build()
        text = data.read_text(encoding='utf-8')
        self.assertIn('"04-23"', text)
        self.assertNotIn('"04-22"', text)
        april = (self.out / 'calendar' / '04.html').read_text(encoding='utf-8')
        self.assertIn('id="d-23"', april)
        self.assertNotIn('id="d-22"', april)
        self.assert_matches_full()

    def test_the_home_pages_sections_reach_the_page_in_a_quick_build(self) -> None:
        self.edit('fha.yaml', '  timeline_record_pictures: true',
                  '  calendar: true\n  home:\n    sections: [places, this-week]\n    headings:\n'
                  '      places: Where they lived\n  timeline_record_pictures: true')
        result = self.changed_build()
        self.assert_targeted(result)
        home = (self.out / 'index.html').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'<section id="([a-z-]+)"', home), ['places', 'this-month'])
        self.assertIn('Where they lived</h2>', home)
        self.assert_matches_full()

    def test_a_quick_build_in_a_new_year_makes_the_new_years_calendar(self) -> None:
        """Nothing in the archive changed, only the year: every calendar
        page is made again, and switching the calendar off takes them all
        away, folder and all."""
        from unittest import mock
        self.edit('fha.yaml', '  timeline_record_pictures: true', '  calendar: true\n  timeline_record_pictures: true')
        with mock.patch.object(site, '_today', return_value='2026-12-31'):
            self.changed_build()
        months = sorted((self.out / 'calendar').iterdir())
        self.assertEqual([p.name for p in months], [f'{n:02d}.html' for n in range(1, 13)])
        with mock.patch.object(site, '_today', return_value='2027-01-01'):
            self.changed_build()
            # The front page names no year; each month is drawn for the new one.
            for page in months:
                text = page.read_text(encoding='utf-8')
                self.assertIn('2027', text, page.name)
                self.assertNotIn('2026', text, page.name)
            self.assert_matches_full()
        self.edit('fha.yaml', '  calendar: true\n', '')
        self.changed_build()
        self.assertFalse((self.out / 'calendar.html').exists())
        self.assertFalse((self.out / 'calendar').exists())
        self.assert_matches_full()

    def test_a_quick_build_in_a_new_year_moves_the_years_the_day_squares_go_back(self) -> None:
        """Calvin married in 1898. With 128 years in the squares he is in
        one through 2026 and only in the list from 2027."""
        from unittest import mock
        self.edit('fha.yaml', '  timeline_record_pictures: true',
                  '  calendar: true\n  calendar_box_years: 128\n  timeline_record_pictures: true')
        april = self.out / 'calendar' / '04.html'
        for today, shown in (('2026-12-31', True), ('2027-01-01', False)):
            with mock.patch.object(site, '_today', return_value=today):
                self.changed_build()
                html = april.read_text(encoding='utf-8')
                grid, listed = html.split('<div class="wall-list">', 1)
                self.assertEqual('(1898)' in grid, shown, today)
                self.assertIn('(1898)', listed)
                self.assert_matches_full()

    def test_a_quick_build_puts_a_newspaper_article_on_its_day(self) -> None:
        """A clipping filed, redated, retitled, made private or taken out
        reaches the calendar month it lands on, and leaves the one it was on,
        in a quick build that equals a full one."""
        self.edit('fha.yaml', '  timeline_record_pictures: true', '  calendar: true\n  timeline_record_pictures: true')
        self.changed_build()
        march, april = (self.out / 'calendar' / f'{n}.html' for n in ('03', '04'))
        title = 'Obituary - Louisa May Hartley, Fairview Gazette, March 1948'
        self.assertIn(title, march.read_text(encoding='utf-8'))
        self.assertIn('1 newspaper article printed on 4 March', march.read_text(encoding='utf-8'))

        self.edit(OBITUARY_1948, "source_date: '1948-03-04'", "source_date: '1948-04-05'")
        self.assert_targeted(self.changed_build())
        self.assertNotIn(title, march.read_text(encoding='utf-8'))
        self.assertIn('1 newspaper article printed on 5 April', april.read_text(encoding='utf-8'))
        self.assert_matches_full('redated')

        self.edit(OBITUARY_1948, f'title: {title}', 'title: Mrs. Louisa Hartley')
        self.edit(OBITUARY_1948, 'newspaper: Fairview Gazette', 'newspaper: Easton Star')
        self.changed_build()
        self.assertRegex(april.read_text(encoding='utf-8'), 'Easton Star \u00b7 1948</span> <a [^>]*>Mrs. Louisa Hartley<')
        self.assert_matches_full('retitled')

        new = 'sources/newspaper/barn-raising_s-a1b2c3d4e5.md'
        self.write(new, '---\nid: s-a1b2c3d4e5\ntitle: Barn raising at Fairview\nsource_type: newspaper\n'
                        "source_date: '1890-04-05'\nnewspaper: Fairview Champion\n"
                        'citation: "Fairview Champion, 5 April 1890 (fictional example record)."\n---\n\n## Claims\n')
        self.changed_build()
        self.assertIn('2 newspaper articles printed on 5 April', april.read_text(encoding='utf-8'))
        self.assert_matches_full('filed')

        self.edit(new, 'source_type: newspaper', 'source_type: newspaper\nrestricted: true')
        self.changed_build()
        for page in sorted((self.out / 'calendar').iterdir()):
            self.assertNotIn('Barn raising', page.read_text(encoding='utf-8'), page.name)
        self.assertIn('1 newspaper article printed on 5 April', april.read_text(encoding='utf-8'))
        quick = {p.name: p.read_bytes() for p in (self.out / 'calendar').iterdir()}
        self.full_build()
        self.assertEqual(quick, {p.name: p.read_bytes() for p in (self.out / 'calendar').iterdir()})

    def test_a_quick_build_takes_a_person_made_private_off_the_calendar(self) -> None:
        """Calvin asks to be left off: his wedding day is gone from the
        month's page, the year's count and the panel's data at once, without
        waiting for a full build."""
        self.edit('fha.yaml', '  timeline_record_pictures: true', '  calendar: true\n  timeline_record_pictures: true')
        self.changed_build()
        april = self.out / 'calendar' / '04.html'
        self.assertIn('Calvin George Hartley', april.read_text(encoding='utf-8'))
        self.edit(CALVIN, 'living: false', 'living: false\nrestricted: by-request')
        self.changed_build()
        files = [self.out / 'calendar.html', *sorted((self.out / 'calendar').iterdir()),
                 self.out / 'data' / 'calendar-data.js']
        self.assertEqual(len(files), 14)
        quick = {p: p.read_bytes() for p in files}
        for path, data in quick.items():
            self.assertNotIn(b'Calvin George Hartley', data, path.name)
        self.full_build()
        self.assertEqual(quick, {p: p.read_bytes() for p in files})

    def test_a_stub_page_follows_a_quick_build(self) -> None:
        """Calvin is a stub with his own page; a corrected wedding date
        reaches it in a quick build, as it would a curated person's."""
        page = self.out / 'persons' / 'p-fa7541e871.html'
        self.assertTrue(page.is_file())
        self.edit(MARRIAGE_1898, 'date: 1898-04-22', 'date: 1898-04-23')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertIn('p:p-fa7541e871', result['rebuilt'])
        self.assertIn('23 April 1898', page.read_text(encoding='utf-8'))
        self.assert_matches_full()

    def test_biography_edited(self) -> None:
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()

    def test_a_quick_build_rewrites_only_the_files_that_change(self) -> None:
        """After one edited biography, every file that comes out the same
        (the lists, the search data, the other pages, the pictures) keeps
        its time, so a copy or a sync of the folder sends only what changed;
        his own page is written."""
        self.assert_rewrites_only_what_changes(
            lambda: self.edit(THOMAS, 'He spent most of his adult life',
                              'He spent nearly all of his adult life'),
            changed=['persons/p-de957bcda1.html'])

    def test_a_renamed_stub_rewrites_only_the_files_that_name_him(self) -> None:
        """A new name reaches the lists and the search data, which are
        written; a list that does not name him keeps its time."""
        self.assert_rewrites_only_what_changes(
            lambda: self.edit(CALVIN, 'name: Calvin George Hartley', 'name: Calvin G. Hartley'),
            changed=['people.html', 'persons/p-fa7541e871.html'])

    def test_source_notes_edited(self) -> None:
        self.edit(MARRIAGE_1898, 'Transcribed from a photocopy of the register page.',
                  'Transcribed from a photocopy of the register page, checked twice.')
        result = self.changed_build()
        self.assert_targeted(result)
        # The source page and the pages that cite it (Calvin, Harriet and
        # their family, stubs included), never the whole site.
        self.assertLess(len(result['rebuilt']), 30)
        self.assert_matches_full()

    def test_home_page_edited(self) -> None:
        self.edit(HOME, 'A record of the Hartley family', 'Welcome, cousins.\n\nA record of the Hartley family')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual([k for k in result['rebuilt'] if not k.startswith('e:')], [])
        self.assert_matches_full()

    def test_a_quick_build_keeps_the_phone_copy_of_the_banner(self) -> None:
        """The home page is rebuilt on every quick build; its smaller banner
        copy comes back from the saved pictures, not from the original."""
        self.edit(HOME, 'A record of the Hartley family', 'Welcome, cousins.\n\nA record of the Hartley family')
        from unittest import mock
        with mock.patch.object(site, '_make_derivative', wraps=site._make_derivative) as spy:
            self.changed_build()
        self.assertEqual(spy.call_count, 0)
        html = (self.out / 'index.html').read_text(encoding='utf-8')
        small = re.search(r'<source media="\(max-width: 600px\)" srcset="(media/hero/[0-9a-f]{16}-800\.jpg)"', html)
        self.assertIsNotNone(small, 'the banner lost its phone copy')
        self.assertTrue((self.out / small.group(1)).is_file())
        self.assert_matches_full()

    def test_person_renamed(self) -> None:
        """Every page that names him is rebuilt."""
        self.edit(CALVIN, 'name: Calvin George Hartley', 'name: Calvin G. Hartley')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()

    def test_a_renamed_stub_is_renamed_on_every_page_that_shares_a_record(self) -> None:
        """Arthur Penrose shares records with people more than three family
        steps away; their "who shares records" charts name him, so a quick
        build rebuilds them too and matches a full build byte for byte."""
        self.edit('people/stubs/penrose__arthur_p-scy53nxt2z.md',
                  'name: Arthur', 'name: Arthur J.')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()

    def test_a_half_brothers_mother_renamed(self) -> None:
        """Terry's mother never married his father, so she is three steps
        from his half-sister Joan, whose page heads his box with her name."""
        self.write('people/stubs/bell__ann_p-zz22222222.md',
                   '---\nid: p-zz22222222\nname: Ann Bell\nsex: F\nliving: false\ntier: stub\n---\n')
        self.write('sources/other/terrys-mother_s-zz22222222.md', (
            "---\nid: s-zz22222222\ntitle: A letter about Terry's mother\nsource_type: letter\n"
            'source_date: 1901\nsource_class: original\n---\n\n## Claims\n```yaml\n'
            '- value: Terry was the child of Ann Bell\n  id: c-zz00000002\n  type: relationship\n'
            '  subtype: biological\n  persons: [p-3676j3k7rk, p-zz22222222]\n'
            '  roles:\n    child: [p-3676j3k7rk]\n    parent: [p-zz22222222]\n'
            '  status: accepted\n  confidence: high\n```\n'))
        self.changed_build()
        joan = self.out / 'persons' / 'p-0gzzc64207.html'
        self.assertRegex(joan.read_text(encoding='utf-8'), r'children of <a href="[^"]+">Ann Bell</a>')
        self.edit('people/stubs/bell__ann_p-zz22222222.md', 'name: Ann Bell', 'name: Ann Moss')
        self.assert_targeted(self.changed_build())
        self.assertRegex(joan.read_text(encoding='utf-8'), r'children of <a href="[^"]+">Ann Moss</a>')
        self.assert_matches_full()

    def test_home_person_renamed(self) -> None:
        """The person pages are rebuilt, and nothing waits for a full build:
        no page says how anyone is related to the home person by name."""
        self.edit(THOMAS, 'name: Thomas Edward Hartley', 'name: Thomas Edwin Hartley')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertNotIn(('*', 'kin'), self.pending())
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assert_matches_full()

    def test_relationship_added(self) -> None:
        text = (self.root / CENSUS_1880).read_text(encoding='utf-8')
        block = ('```yaml\n- value: Calvin George Hartley was the brother-in-law of Frank Odell\n'
                 '  id: c-zz00000001\n  type: relationship\n  persons:\n'
                 '    - "[[p-fa7541e871|Calvin George Hartley]]"\n'
                 '    - "[[p-kc7n0jhg99|Frank Odell]]"\n'
                 '  roles:\n    parent: [p-fa7541e871]\n    child: [p-kc7n0jhg99]\n'
                 '  status: accepted\n  confidence: low\n')
        self.assertIn('```yaml\n', text)
        self.edit(CENSUS_1880, '```yaml\n', block)
        self.changed_build()
        self.assert_matches_full()

    def test_source_added(self) -> None:
        self.write('sources/other/new-letter_s-zz11111111.md', (
            '---\nid: s-zz11111111\ntitle: A letter from Calvin\nsource_type: letter\n'
            'source_date: 1901\nsource_class: original\n---\n\n## Claims\n```yaml\n'
            '- value: Calvin George Hartley lived in Fairview in 1901\n  id: c-zz11111112\n'
            '  type: residence\n  persons:\n    - "[[p-fa7541e871|Calvin George Hartley]]"\n'
            '  place: l-7c1a9f4e22\n  date: 1901\n  status: accepted\n  confidence: high\n```\n'))
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertIn('s:s-zz11111111', result['rebuilt'])
        self.assert_matches_full()
    def _connect_data(self) -> dict:
        text = (self.out / 'data' / 'connect-data.js').read_text(encoding='utf-8')
        return json.loads(text[text.index('=') + 1:].strip().rstrip(';'))

    def _source_at(self, sid: str) -> int:
        text = (self.out / 'data' / 'sources-data.js').read_text(encoding='utf-8')
        listed = json.loads(text[text.index('=') + 1:].strip().rstrip(';'))['sources']
        return [e['href'] for e in listed].index(f'sources/{sid}.html')

    def test_a_new_record_naming_two_people_reaches_the_connections_file(self) -> None:
        """The relationship page's file of connections through records is
        rewritten by a quick build: a new letter naming Calvin and Frank
        Odell joins them, and setting its claim aside takes the link away."""
        letter = 'sources/other/new-letter_s-zz22222222.md'
        self.write(letter, (
            '---\nid: s-zz22222222\ntitle: A letter from Calvin\nsource_type: letter\n'
            'source_date: 1901\nsource_class: original\n---\n\n## Claims\n```yaml\n'
            '- value: Calvin George Hartley wrote to Frank Odell in 1901\n  id: c-zz22222223\n'
            '  type: residence\n  persons:\n    - "[[p-fa7541e871|Calvin George Hartley]]"\n'
            '    - "[[p-kc7n0jhg99|Frank Odell]]"\n'
            '  date: 1901\n  status: accepted\n  confidence: high\n```\n'))
        self.changed_build()
        data = self._connect_data()
        at = self._source_at('s-zz22222222')
        self.assertIn(at, data['src'])
        named = data['records'][data['src'].index(at)]
        self.assertEqual(sorted(data['people'][i] for i in named), ['p-fa7541e871', 'p-kc7n0jhg99'])
        self.assert_matches_full()
        self.edit(letter, 'status: accepted', 'status: rejected')
        self.changed_build()
        self.assertNotIn(self._source_at('s-zz22222222'), self._connect_data()['src'])
        self.assert_matches_full()

    def test_a_tie_set_aside_leaves_the_connections_file(self) -> None:
        """Thomas Hartley and Charley Layng's lodge tie is in the file; a
        quick build after the claim is rejected takes it out."""
        def ties() -> list:
            data = self._connect_data()
            return [(data['people'][a], data['people'][b], rel) for a, b, rel in data['ties']]
        self.assertEqual(ties(), [('p-ajnng40q36', 'p-de957bcda1', 'associate')])
        text = (self.root / LODGE_ROSTER).read_text(encoding='utf-8')
        start = text.index('  id: c-bfsjthr6sy')
        claim = text[start:text.index('status: accepted', start) + len('status: accepted')]
        self.edit(LODGE_ROSTER, claim, claim.replace('status: accepted', 'status: rejected'))
        self.changed_build()
        self.assertEqual(ties(), [])
        self.assert_matches_full()

    def test_source_deleted(self) -> None:
        (self.root / LODGE_ROSTER).unlink()
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()
        self.assertFalse((self.out / 'sources' / 's-3m7k9n2p4q.html').exists())

    def test_deleting_the_only_marriage_record_keeps_their_family_page_unmarried(self) -> None:
        """Calvin and Harriet have a son together, so with their one marriage
        record gone their family page stays at the same address, with no
        marriage on it, as a full build makes it."""
        family = self.out / 'families' / 'p-8h9jkambne_p-fa7541e871.html'
        self.assertIn('Husband', family.read_text(encoding='utf-8'))
        (self.root / MARRIAGE_1898).unlink()
        self.changed_build()
        self.assert_matches_full()
        self.assertFalse((self.out / 'sources' / 's-fb2345678c.html').exists())
        page = family.read_text(encoding='utf-8')
        self.assertNotIn('Husband', page)
        self.assertIn('Warren Calvin Hartley', page)

    def test_a_marriage_set_back_to_suggested_rebuilds_the_family_page_with_nothing_waiting(self) -> None:
        """Calvin and Harriet's one marriage claim goes back to suggested: their
        family page stays, now with no marriage on it, and the quick build
        makes every page a full build would with nothing left waiting, so the
        folder is ready to share at once."""
        family = self.out / 'families' / 'p-8h9jkambne_p-fa7541e871.html'
        self.edit(MARRIAGE_1898, 'status: accepted', 'status: suggested')
        self.changed_build()
        self.assertEqual(self.pending(), [])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assert_matches_full()
        self.assertNotIn('Husband', family.read_text(encoding='utf-8'))
        self.edit(MARRIAGE_1898, 'status: suggested', 'status: accepted')
        self.changed_build()
        self.assertEqual(self.pending(), [])
        self.assert_matches_full('accepted again')
        self.assertIn('Husband', family.read_text(encoding='utf-8'))

    def test_two_parents_never_married_get_their_family_page_as_a_full_build_does(self) -> None:
        """Warren and Clara are named together only as Edith's parents, with
        no marriage on record: their family page goes when the record stops
        naming Clara, comes back when it names her again, and the pages that
        link it follow each time."""
        notes = 'sources/other/bradford-family-genealogy-notes_s-fc3456789d.md'
        family = self.out / 'families' / 'p-6f7g8h9jka_p-7g8h9jkamb.html'
        self.assertTrue(family.is_file())
        self.assertIn('families/p-6f7g8h9jka_p-7g8h9jkamb.html',
                      (self.out / 'persons' / 'p-7g8h9jkamb.html').read_text(encoding='utf-8'))
        self.edit(notes, '    - "[[p-7g8h9jkamb|Clara Mabel Frost]]"\n  status: accepted', '  status: accepted')
        self.edit(notes, 'parent: [p-6f7g8h9jka, p-7g8h9jkamb]', 'parent: [p-6f7g8h9jka]')
        self.changed_build()
        self.assert_matches_full('Clara no longer named')
        self.assertFalse(family.exists())
        self.edit(notes, '    - "[[p-6f7g8h9jka|Warren Calvin Hartley]]"\n  status: accepted',
                  '    - "[[p-6f7g8h9jka|Warren Calvin Hartley]]"\n'
                  '    - "[[p-7g8h9jkamb|Clara Mabel Frost]]"\n  status: accepted')
        self.edit(notes, 'parent: [p-6f7g8h9jka]', 'parent: [p-6f7g8h9jka, p-7g8h9jkamb]')
        self.changed_build()
        self.assert_matches_full('Clara named again')
        self.assertTrue(family.is_file())

    def test_two_parents_whose_only_child_is_held_back_lose_their_page(self) -> None:
        """Edith is Warren and Clara's only child together: held back by
        request, her page and their family page go at once and no page links
        either. Like any person held back, she goes into the pending-rebuild
        log as a privacy entry, and the pages it names wait for the full
        build (other people's chart data renumbers its Private cards); the
        full build brings both pages back once she is shown again."""
        edith = 'people/stubs/hartley__edith_louise_p-5e6f7g8h9j.md'
        family = self.out / 'families' / 'p-6f7g8h9jka_p-7g8h9jkamb.html'
        self.assertTrue(family.is_file())
        self.edit(edith, 'living: false', 'living: false\nrestricted: by-request')
        # A privacy change: logged for the full build, as for any person
        # held back; her parents' family page goes at once all the same.
        self.assert_privacy_waiting(self.changed_build(), 'p-5e6f7g8h9j',
                                    exact_for=['p-5e6f7g8h9j'])
        self.assertFalse(family.exists())
        for page in self.out.rglob('*.html'):
            self.assertNotIn('p-6f7g8h9jka_p-7g8h9jkamb', page.read_text(encoding='utf-8'), page)
        self.edit(edith, 'living: false\nrestricted: by-request', 'living: false')
        self.changed_build()
        self.full_build()
        self.assert_matches_full('Edith shown again')
        self.assertTrue(family.is_file())

    def test_a_marriage_recorded_later_keeps_the_family_page_where_it_was(self) -> None:
        """George and Edith's family page is at the same address before and
        after a marriage record for them, and only then says married."""
        family = self.out / 'families' / 'p-4d5e6f7g8h_p-5e6f7g8h9j.html'
        self.assertNotIn('Husband', family.read_text(encoding='utf-8'))
        self.write('sources/vital-record/bradford-hartley-marriage_s-fe7a7a7a7a.md',
                   '---\nid: s-fe7a7a7a7a\ntitle: Bradford and Hartley marriage record\n'
                   'source_type: vital-record\ncitation: "Marriage register."\n---\n\n'
                   '## Claims\n```yaml\n'
                   '- value: George Arthur Bradford married Edith Louise Hartley\n'
                   '  id: c-fe7a7a7a7a\n  type: marriage\n  date: 1952-06-07\n'
                   '  persons:\n    - "[[p-4d5e6f7g8h|George Arthur Bradford]]"\n'
                   '    - "[[p-5e6f7g8h9j|Edith Louise Hartley]]"\n'
                   '  status: accepted\n  reviewed: 2026-06-14\n  reviewed_by: human\n'
                   '  roles:\n    spouse: [p-4d5e6f7g8h, p-5e6f7g8h9j]\n```\n')
        self.changed_build()
        self.assert_matches_full()
        page = family.read_text(encoding='utf-8')
        self.assertIn('Husband', page)
        self.assertIn('m. 1952', page)
        self.assertEqual(len(list((self.out / 'families').glob('p-4d5e6f7g8h_*'))), 1)

    def test_source_file_renamed(self) -> None:
        old = self.root / MARRIAGE_1898
        old.rename(old.with_name('calvin-harriet-marriage_s-fb2345678c.md'))
        _touch_later(old.with_name('calvin-harriet-marriage_s-fb2345678c.md'))
        self.changed_build()
        self.assert_matches_full()

    def test_person_marked_living(self) -> None:
        """Deferred: noted as a privacy change, gated by the "not ready to
        share" file; the pages that named him are rebuilt at once, and a
        full build removes him from every page."""
        self.assert_somewhere('Calvin George Hartley')
        self.edit(CALVIN, 'living: false', 'living: true')
        self.assert_privacy_waiting(self.changed_build(), 'p-fa7541e871',
                                    exact_for=['p-fa7541e871'], withheld='Calvin George Hartley',
                                    words_of=(NOTES,))
        self.full_build()
        self.assert_calvin_unnamed()
    def test_person_by_request(self) -> None:
        self.assert_somewhere('Calvin George Hartley')
        self.edit(CALVIN, 'living: false', 'living: false\nrestricted: by-request')
        self.assert_privacy_waiting(self.changed_build(), 'p-fa7541e871',
                                    exact_for=['p-fa7541e871'], withheld='Calvin George Hartley')
        self.full_build()
        self.assert_nowhere('Calvin George Hartley')
    def test_claim_restricted(self) -> None:
        self.assert_somewhere('Calvin George Hartley married Harriet Frances Webb')
        self.edit(MARRIAGE_1898, '  status: accepted\n', '  status: accepted\n  restricted: true\n')
        self.assert_privacy_waiting(
            self.changed_build(), 'c-fb0000001a', exact_for=['s-fb2345678c'],
            withheld='Calvin George Hartley married Harriet Frances Webb')
        self.full_build()
        self.assert_nowhere('Calvin George Hartley married Harriet Frances Webb')
    def test_source_restricted(self) -> None:
        """A record newly withheld loses its page at once (no waiting); the
        pages that mention it wait for the full build."""
        self.edit(MARRIAGE_1898, 'source_class: original', 'source_class: original\nrestricted: true')
        self.assert_privacy_waiting(
            self.changed_build(), 's-fb2345678c', exact_for=['s-fb2345678c'],
            withheld='Marriage certificate - Calvin Hartley &amp; Harriet Webb')
        self.assertFalse((self.out / 'sources' / 's-fb2345678c.html').exists())
        self.full_build()
        self.assert_nowhere('Marriage certificate - Calvin Hartley &amp; Harriet Webb')
    def test_place_added(self) -> None:
        self.edit('places/places.yaml', '- id: l-7c1a9f4e22\n',
                  '- id: l-zz22222222\n  name: Easton\n  kind: town\n- id: l-7c1a9f4e22\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()
    def test_the_pages_of_the_places_above_follow_the_registry(self) -> None:
        """A state added, a town written into another state, and the state
        taken out again: the page of every place above lists what is inside
        it now, and the trail of every place below links what has a page."""
        first = '- id: l-7c1a9f4e22\n'
        usa, kansas = 'l-zz55555555', 'l-zz66666666'
        state = f'- id: {kansas}\n  name: Kansas\n  kind: state\n  hierarchy: Kansas, USA\n'
        self.edit('places/places.yaml', first, f'- id: {usa}\n  name: USA\n  kind: country\n' + first)
        self.assert_targeted(self.changed_build())
        self.assert_matches_full('country added')

        def inside(lid: str) -> str:
            page = (self.out / 'places' / f'{lid}.html').read_text(encoding='utf-8')
            found = re.search(r'<section[^>]*id="places-inside".*?</section>', page, re.S)
            return found.group(0) if found else ''
        self.assertNotIn(kansas, inside(usa))
        for msg, old, new, in_kansas in (
                ('state added', first, state + first, False),
                ('town written into the state', 'hierarchy: Easton, Washington County, New York, USA',
                 'hierarchy: Easton, Breton County, Kansas, USA', True)):
            with self.subTest(msg):
                self.edit('places/places.yaml', old, new)
                self.assert_targeted(self.changed_build())
                self.assert_matches_full(msg)
                self.assertIn(f'<a href="{kansas}.html">Kansas</a>', inside(usa))
                self.assertIn('Fairview', inside(kansas))
                self.assertEqual('Easton' in inside(kansas), in_kansas)
        self.edit('places/places.yaml', state, '')
        self.assert_targeted(self.changed_build())
        self.assert_matches_full('state gone')
        self.assertNotIn(kansas, inside(usa))
    def test_merge(self) -> None:
        self.edit('people/stubs/hartley__warren_calvin_p-6f7g8h9jka.md', 'tier: stub',
                  'tier: stub\nmerged_into: "[[p-fa7541e871]]"')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full_but_pending(exact_for=['p-6f7g8h9jka'])
        self.full_build()
    def test_setting_changed(self) -> None:
        """fha.yaml can change what the site shares: noted for every page,
        gated like a privacy change."""
        self.edit('fha.yaml', 'archive_name: The Hartley Family Archive',
                  'archive_name: The Hartley and Bradford Archive')
        self.assert_privacy_waiting(self.changed_build(), '*')
        self.full_build()
    def test_face_tag_added(self) -> None:
        self.edit(JAMES, '\ncreated:', '\nface_tags: [Jim]\ncreated:')
        self.assert_privacy_waiting(self.changed_build(), 'p-2b3c4d5e6f', exact_for=['p-2b3c4d5e6f'])
    def test_two_changed_builds_in_a_row(self) -> None:
        self.edit(MARRIAGE_1898, 'date: 1898-04-22', 'date: 1898-04-21')
        self.changed_build()
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()

    def test_story_still_all_draft_then_accepted(self) -> None:
        """A shared story an AI drafted waits off the site, unlinked, until
        he accepts it; `--changed` agrees with a full build both times."""
        draft = ('---\ntitle: Records we are looking for\nshare: true\npeople:\n'
                 '  - "[[p-de957bcda1|Thomas Edward Hartley]]"\n---\n\n'
                 '## Kansas State Vital Records Office\n\n'
                 '[[p-de957bcda1|Thomas Edward Hartley]]: death certificate.\n\n'
                 '<!-- AI-DRAFT 2026-12-07 claude-x - records-to-get -->\n')
        self.write('notes/narratives/records-we-are-looking-for.md', draft)
        self.changed_build()
        self.assertFalse((self.out / 'stories' / 'records-we-are-looking-for.html').exists())
        self.assert_nowhere('records-we-are-looking-for')
        self.assert_matches_full()
        self.write('notes/narratives/records-we-are-looking-for.md',
                   draft.replace('AI-DRAFT', 'AI-ACCEPTED'))
        self.changed_build()
        self.assertTrue((self.out / 'stories' / 'records-we-are-looking-for.html').exists())
        self.assert_matches_full()

    def test_transcript_changed_after_a_changed_build(self) -> None:
        """A transcript lives outside the records; a page left unbuilt by
        one `--changed` build must still notice its transcript changing
        before the next, and be rebuilt."""
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        self.assert_targeted(self.changed_build())
        self.edit('documents/newspaper/1883-hunters-return-fairview_s-ge9ac9h64p/1883-hunters-return-fairview_s-ge9ac9h64p.txt',
                  'Fairview', 'Fair View')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertIn('s:s-ge9ac9h64p', result['rebuilt'])
        self.assert_matches_full()

    def test_transcript_draft_marker_added_flipped_or_removed_after_a_changed_build(self) -> None:
        """A marker is never printed and adds no note; a damaged one takes the
        words off the page. Each quick build agrees with a full one."""
        rel = ('documents/newspaper/1883-hunters-return-fairview_s-ge9ac9h64p/'
               '1883-hunters-return-fairview_s-ge9ac9h64p.txt')
        words = (self.root / rel).read_text(encoding='utf-8')
        opening = '<!-- AI-DRAFT 2026-12-01 some-model - read from the scan -->'
        accepted = '<!-- AI-ACCEPTED 2026-12-01 some-model (accepted 2026-12-02) -->'
        for text, shown in (
                (f'{words}\n{opening}\n', True),
                (f'{opening}\n{words}\n<!-- /AI-DRAFT -->\n', True),
                (f'{accepted}\n{words}\n<!-- /AI-DRAFT -->\n', True),
                (f'{words}\nUnchecked AI-DRAFT reading.\n', False),
                (words, True)):
            self.write(rel, text)
            self.assert_targeted(self.changed_build())
            page = (self.out / 'sources' / 's-ge9ac9h64p.html').read_text(encoding='utf-8')
            self.assertEqual('id="transcription"' in page, shown, text[:60])
            self.assertNotIn('AI-DRAFT', page)
            self.assertNotIn('No one has checked', page)
            self.assert_matches_full()

    def test_site_folder_edited_by_hand_builds_everything(self) -> None:
        page = self.out / 'index.html'
        page.write_text(page.read_text(encoding='utf-8') + '<!-- mine -->', encoding='utf-8')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()


INTERVIEW = 'sources/interview/interview_s-zz33333333.md'
INTERVIEW_AUDIO = 'documents/interviews/jb/jb_s-zz33333333.m4a'
QUOTE = 'Cousin Amy Tillman kept the farm books secret.'
STRIPPED = b'STRIPPED COPY'


def _interview(speakers: list[str], *, quote: bool = True, recording_ok: bool = False) -> str:
    """An interview with James Bradford (p-2b3c4d5e6f): a recording, his
    quote naming a living cousin, and one claim."""
    q = (f'quotes:\n  - {{speaker: p-2b3c4d5e6f, text: "{QUOTE}", anchor: "00:01:00"}}\n'
         if quote else '')
    rights = 'rights:\n  recording_ok: true\n' if recording_ok else ''
    return ('---\nid: s-zz33333333\ntitle: Interview with James Bradford, 2010\n'
            'source_type: interview\nsource_class: authored\n'
            'citation: "James Bradford, interviewed 2010."\n'
            f'speakers: [{", ".join(speakers)}]\n' + q + rights +
            f'files:\n  - file: {INTERVIEW_AUDIO}\n'
            '---\n\n## Claims\n```yaml\n'
            '- value: Charley Layng worked at the mill\n  id: c-zz33333301\n  type: occupation\n'
            '  persons:\n    - "[[p-ajnng40q36|Charley Layng]]"\n  status: accepted\n'
            '  confidence: low\n```\n')


def _fake_remux(self, src: Path, dest: Path) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(STRIPPED)
    return True


class _InterviewCase(_ArchiveCase):
    """example-archive plus an interview whose speaker has a page. ffmpeg is
    faked, so a recording the site may share gets a player and a copy."""

    recording_ok = False

    def setUp(self) -> None:
        real_which = shutil.which
        patches = [
            unittest.mock.patch.object(site.shutil, 'which', lambda name, *a, **k: (
                '/fake/bin/ffmpeg' if name == 'ffmpeg' else real_which(name, *a, **k))),
            unittest.mock.patch.object(site._SiteBuilder, '_remux_audio', _fake_remux),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        super().setUp()

    def prepare_archive(self) -> None:
        self.write(INTERVIEW_AUDIO, 'not really audio')
        self.write(INTERVIEW, _interview(['p-2b3c4d5e6f'], recording_ok=self.recording_ok))


class TestChangedBuildPlaceNames(_ArchiveCase):
    """What a place is called decides whether two records of one fact agree,
    so a new alternate name, past county or larger place rebuilds the record
    pages and the person's page alike, even for a record that only writes
    the place in words."""

    OBITUARY = 'sources/newspaper/fairview-gazette-bradford-obituary-2015_s-fe5678901f.md'
    JAMES_PAGE, NOTICE_PAGE = 'persons/p-2b3c4d5e6f.html', 'sources/s-1111111111.html'
    ALTERNATE = '  hierarchy: Larkspur, Breton County, Kansas, USA\n'

    def _notice(self, sid: str, title: str, *claims: tuple) -> None:
        body = '\n'.join(
            f'- value: James Robert Bradford, {ctype} {date}\n  id: {cid}\n  type: {ctype}\n'
            f'  persons: ["[[p-2b3c4d5e6f|James Robert Bradford]]"]\n  date: {date}\n'
            f'  status: accepted\n  reviewed: 2026-06-14\n  confidence: medium\n  place_text: {place}\n'
            for cid, ctype, date, place in claims)
        self.write(f'sources/newspaper/notice_{sid}.md',
                   f'---\nid: {sid}\naliases: [{sid}]\ntitle: {title}\nsource_type: newspaper\n'
                   "source_date: '2015-11-08'\nsource_class: original\ncitation: A notice (fictional).\n"
                   'people:\n  - "[[p-2b3c4d5e6f|James Robert Bradford]]"\ncreated: 2026-06-14\n---\n\n'
                   f'## Claims\n```yaml\n{body}```\n')

    def prepare_archive(self) -> None:
        self.edit('places/places.yaml', '- id: l-hs0wwyd15z\n',
                  '- id: l-5w7p2y4s9f\n  name: Larkspur\n  kind: town\n' + self.ALTERNATE
                  + '- id: l-6w7p2y4s9f\n  name: Elm Hill Cemetery\n  kind: cemetery\n'
                  '  within: l-7c1a9f4e22\n- id: l-hs0wwyd15z\n')
        self.edit(self.OBITUARY, 'place_text: Topeka, Kansas', 'place_text: Larkspur, Kansas')
        self.edit(self.OBITUARY, '  place: l-7c1a9f4e22\n  type: burial\n', '  type: burial\n')
        self.edit(self.OBITUARY, 'place_text: Fairview Cemetery, Fairview, Kansas',
                  'place_text: Elm Hill Cemetery, Fairview, Kansas')
        self.edit(self.OBITUARY, 'confidence: medium', 'confidence: high')
        self._notice('s-1111111111', 'Second notice',
                     ('c-1111111111', 'death', '2015-11-03', 'Hartley Landing, Kansas'),
                     ('c-2222222222', 'burial', '2015-11-09', 'Old Burying Ground, Fairview, Kansas'))

    def _marks(self) -> list[str]:
        """The second notice's mark on the death, then on the burial."""
        page = (self.out / self.NOTICE_PAGE).read_text(encoding='utf-8')
        found = {}
        for row in re.findall(r'<tr id="r-.*?</tr>', page, re.S):
            kind = 'death' if 'Bradford, death' in row else 'burial'
            found[kind] = re.search(r'class="claim-mark([^"]*)"', row).group(1)
        return [found['death'], found['burial']]

    def _rebuilt_as_a_full_build(self, marks: list[str]) -> None:
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual(self._marks(), marks)
        self.assert_matches_full()
        # One place's new name is not a rebuild of the whole site.
        people = [k for k in result['rebuilt'] if k.startswith('p:')]
        self.assertLess(len(people), len(list((self.out / 'persons').glob('*.html'))) // 2, people)

    def test_an_alternate_name_given_to_a_town(self) -> None:
        self.assertEqual(self._marks(), [' mark-conflicts'] * 2)
        self.edit('places/places.yaml', self.ALTERNATE, self.ALTERNATE + '  alt_names: [Hartley Landing]\n')
        self._rebuilt_as_a_full_build([' mark-agrees', ' mark-conflicts'])

    def test_an_alternate_name_given_to_a_cemetery(self) -> None:
        self.edit('places/places.yaml', '  name: Elm Hill Cemetery\n',
                  '  name: Elm Hill Cemetery\n  alt_names: [Old Burying Ground]\n')
        self._rebuilt_as_a_full_build([' mark-conflicts', ' mark-agrees'])

    def test_a_past_county_added_to_a_town(self) -> None:
        self.edit(self.OBITUARY, 'place_text: Larkspur, Kansas',
                  'place_text: Larkspur, Kansas\n  place: l-5w7p2y4s9f')
        self.edit('sources/newspaper/notice_s-1111111111.md', 'Hartley Landing, Kansas',
                  'Larkspur, Old County, Kansas')
        self.changed_build()
        self.assertEqual(self._marks()[0], ' mark-conflicts')
        self.edit('places/places.yaml', self.ALTERNATE, self.ALTERNATE
                  + "  history:\n    - {period: ../1900, hierarchy: 'Larkspur, Old County, Kansas, USA'}\n")
        self._rebuilt_as_a_full_build([' mark-agrees', ' mark-conflicts'])

    def test_a_county_corrected(self) -> None:
        self.edit(self.OBITUARY, 'place_text: Larkspur, Kansas',
                  'place_text: Larkspur, Kansas\n  place: l-5w7p2y4s9f')
        self.edit('sources/newspaper/notice_s-1111111111.md', 'Hartley Landing, Kansas',
                  'Larkspur, Marsh County, Kansas')
        self.changed_build()
        self.edit('places/places.yaml', self.ALTERNATE, self.ALTERNATE.replace('Breton', 'Marsh'))
        self._rebuilt_as_a_full_build([' mark-agrees', ' mark-conflicts'])

    def test_a_name_that_moves_the_date_a_page_leads_with(self) -> None:
        """Two notices of 2015 name one town two ways and a third says 2014.
        Once they are one town 2015 leads, and the years beside James's name
        change on his family's pages too."""
        self.edit(self.OBITUARY, 'confidence: high', 'confidence: medium')
        self._notice('s-3333333333', 'Third notice', ('c-0000000001', 'death', '2014-11-03', 'Kansas'))
        self.changed_build()
        page = (self.out / self.JAMES_PAGE).read_text(encoding='utf-8')
        self.assertIn('2014</span>', page)
        self.edit('places/places.yaml', self.ALTERNATE, self.ALTERNATE + '  alt_names: [Hartley Landing]\n')
        result = self.changed_build()
        self.assert_targeted(result)
        page = (self.out / self.JAMES_PAGE).read_text(encoding='utf-8')
        self.assertNotIn('2014</span>', page)
        self.assertIn('p:p-4d5e6f7g8h', result['rebuilt'])   # his father
        self.assert_matches_full()


class TestChangedBuildPrivateAddress(_ArchiveCase):
    """A public graveyard on a private farm, both in the registry, with a
    record of Arthur Penrose there before and after the state was made. When
    the farm is given the name the graveyard's `hierarchy:` uses, the next
    quick build takes that name off the graveyard's page and off his, though
    nothing about the graveyard changed."""

    FARM = '- id: l-zz11111111\n  name: Farm\n'
    GRAVEYARD, ARTHUR_PAGE = 'places/l-zz22222222.html', 'persons/p-scy53nxt2z.html'
    HIERARCHY = 'Oak Graveyard, 9 Hidden Lane, Fairview, Breton County, Kansas, USA'
    HISTORY = 'Oak Graveyard, Fairview, Kansas Territory'
    BEFORE = [GRAVEYARD, ARTHUR_PAGE]     # the pages that print the address until then

    def prepare_archive(self) -> None:
        self.edit('places/places.yaml', '- id: l-7c1a9f4e22\n',
                  f'{self.FARM}  within: l-7c1a9f4e22\n  restricted: true\n'
                  '- id: l-zz22222222\n  name: Oak Graveyard\n  kind: cemetery\n'
                  f'  hierarchy: {self.HIERARCHY}\n'
                  f"  history:\n    - {{period: 1850/1890, hierarchy: '{self.HISTORY}'}}\n"
                  '- id: l-7c1a9f4e22\n')
        claims = ''.join(
            f'- value: Arthur Penrose lived by the graveyard\n  id: c-zz1111111{n}\n  type: residence\n'
            f'  persons: ["[[p-scy53nxt2z|Arthur Penrose]]"]\n  date: {year}\n  place: l-zz22222222\n'
            f'  status: accepted\n  reviewed: 2026-06-14\n  reviewed_by: human\n  confidence: high\n'
            for n, year in enumerate((1880, 1900)))
        self.write('sources/other/graveyard-book_s-zz11111111.md',
                   _source_text('s-zz11111111', 'Graveyard book', claims))

    def _start_key(self) -> tuple:
        return (*super()._start_key(), self.HIERARCHY)

    def _named(self) -> list[str]:
        return [page for page in (self.GRAVEYARD, self.ARTHUR_PAGE)
                if 'Hidden Lane' in (self.out / page).read_text(encoding='utf-8')]

    def _the_address_goes(self, old: str, new: str) -> None:
        self.assertEqual(self._named(), self.BEFORE)
        self.edit('places/places.yaml', old, new)
        self.assert_targeted(self.changed_build())
        self.assertEqual(self._named(), [])
        self.assert_matches_full()

    def test_the_farm_gets_another_name(self) -> None:
        self._the_address_goes(self.FARM, self.FARM + '  alt_names: [9 Hidden Lane]\n')

    def test_the_farm_is_renamed(self) -> None:
        self._the_address_goes(self.FARM, self.FARM.replace('Farm', '9 Hidden Lane'))


class TestChangedBuildPrivateAddressOnceUsed(TestChangedBuildPrivateAddress):
    """The same, where only the graveyard's old name passes through the farm."""

    HIERARCHY = 'Oak Graveyard, Fairview, Breton County, Kansas, USA'
    HISTORY = 'Oak Graveyard, 9 Hidden Lane, Fairview, Breton County, Kansas, USA'
    BEFORE = [TestChangedBuildPrivateAddress.GRAVEYARD]


class TestChangedBuildQuotes(_InterviewCase):
    """A speaker's quote is on their page; when it must go, it goes."""

    def test_quote_deleted(self) -> None:
        """The speaker's page is rebuilt at once (the interview reaches its
        speakers), so the quote is gone straight away."""
        self.assert_somewhere(QUOTE)
        self.write(INTERVIEW, _interview(['p-2b3c4d5e6f'], quote=False))
        result = self.changed_build()
        self.assertIn('p:p-2b3c4d5e6f', result['rebuilt'])
        self.assert_nowhere(QUOTE)
        self.assert_privacy_waiting(result, 's-zz33333333', exact_for=['s-zz33333333'], withheld=QUOTE)
        self.full_build()
        self.assert_matches_full()

    def test_living_speaker_added(self) -> None:
        self.assert_somewhere(QUOTE)
        self.write(INTERVIEW, _interview(['p-2b3c4d5e6f', 'p-c3erm9dtf3']))
        result = self.changed_build()
        self.assertIn('p:p-2b3c4d5e6f', result['rebuilt'])
        self.assert_nowhere(QUOTE)
        self.assert_privacy_waiting(result, 's-zz33333333', exact_for=['s-zz33333333'], withheld=QUOTE)
        self.full_build()
        self.assert_matches_full()


class TestChangedBuildRecordings(_InterviewCase):
    """A shared recording's player goes when a living speaker joins it."""

    recording_ok = True

    def test_living_speaker_added(self) -> None:
        self.assert_somewhere('<audio')
        self.write(INTERVIEW, _interview(['p-2b3c4d5e6f', 'p-c3erm9dtf3'], quote=False,
                                         recording_ok=True))
        result = self.changed_build()
        self.assert_privacy_waiting(result, 's-zz33333333', exact_for=['s-zz33333333'], withheld=QUOTE)
        self.assert_nowhere('<audio')
        self.assertFalse((self.out / 'media' / 's-zz33333333').exists())

    def test_a_speaker_marked_living(self) -> None:
        """Susan Cole is on no record but two interviews, and only as their
        speaker: by her name, and by the ID of a record merged into hers."""
        self.write('people/stubs/MERGED-INTO-p-s5a8g87at3__cole__susie_p-zz55555555.md',
                   '---\nid: p-zz55555555\nname: Susie Cole\nliving: false\ntier: stub\n'
                   'status: merged\nmerged_into: p-s5a8g87at3\n---\n')
        self.write(INTERVIEW, _interview(['Susan Cole'], quote=False, recording_ok=True))
        for rel, words in ((INTERVIEW, _interview(['p-zz55555555'], quote=False, recording_ok=True)),
                           (INTERVIEW_AUDIO, 'not really audio')):
            self.write(rel.replace('zz333333', 'zz444444'), words.replace('zz333333', 'zz444444'))
        self.changed_build()
        heard = lambda: sorted(p.name for p in (self.out / 'media').glob('s-zz*'))
        self.assertEqual(heard(), ['s-zz33333333', 's-zz44444433'])
        self.edit('people/connections/cole__susan_p-s5a8g87at3.md', 'living: false', 'living: true')
        self.changed_build()
        self.assert_nowhere('<audio')
        self.assertEqual(heard(), [])
        self.assert_matches_full()

    def test_ffmpeg_installed_after_the_last_build(self) -> None:
        """A build without ffmpeg leaves the recordings off and says to
        install it and run `fha site` again. That run is a quick build: it
        puts them on every page they belong on, and stops asking."""
        found = site.shutil.which
        with unittest.mock.patch.object(site.shutil, 'which', lambda name, *a, **k: (
                None if name == 'ffmpeg' else found(name, *a, **k))):
            self.assertIn('ffmpeg is not installed', ' '.join(self.full_build()['messages']))
        self.assert_nowhere('<audio')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual([m for m in result['messages'] if 'ffmpeg' in m], [])
        for page in ('sources/s-zz33333333.html', 'persons/p-2b3c4d5e6f.html'):
            self.assertIn(b'<audio', (self.out / page).read_bytes(), page)
        self.assert_matches_full()


class TestChangedBuildRecordingsStay(_InterviewCase):
    """James's page plays the interview he is heard on, and Charley's links
    to the minute his job is spoken of. The players are made with the
    interview's own page. An edit that builds their pages again and not the
    interview's must leave the recordings and the links where they were."""

    recording_ok = True
    photos = True

    def prepare_archive(self) -> None:
        super().prepare_archive()
        self.edit(INTERVIEW, '- value: Charley Layng worked at the mill\n',
                  '- value: mill hand\n  date: "1901"\n  anchor: "00:02:00"\n')

    def recording_shown(self) -> list[bool]:
        """Does James's page have its Recordings section, a player in it and
        the link beside his quote; and Charley's the link to the minute?"""
        james = (self.out / 'persons' / 'p-2b3c4d5e6f.html').read_text(encoding='utf-8')
        charley = (self.out / 'persons' / 'p-ajnng40q36.html').read_text(encoding='utf-8')
        return ['>Recordings</h2>' in james, '<audio id="rec-s-zz33333333-1"' in james,
                's-zz33333333.html#play-rec-1-60"' in james,
                's-zz33333333.html#play-rec-1-120"' in charley]

    def rebuilt_with_the_recording(self, *pids: str) -> None:
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual([p for p in pids if f'p:{p}' not in result['rebuilt']], [])
        self.assertNotIn('s:s-zz33333333', result['rebuilt'])
        self.assertEqual(self.recording_shown(), [True] * 4)
        self.assert_matches_full()

    def test_a_photo_of_the_speaker_gets_a_new_caption(self) -> None:
        """Twice: the second quick build reads what the first one kept. A
        caption is written into the picture's own file. The interview's page
        asks the photo catalog about James too, so it is built again."""
        for caption in ('The house on Elm Street', 'The house on Elm Street in snow'):
            self.captions = {'bradford-home-1954.jpg': caption}
            _touch_later(self.root / 'photos' / 'bradford-home-1954.jpg')
            result = self.changed_build()
            self.assert_targeted(result)
            self.assertIn('p:p-2b3c4d5e6f', result['rebuilt'])
            self.assertEqual(self.recording_shown(), [True] * 4)
            self.assert_matches_full()

    def test_a_logged_search_about_the_two_people_on_the_recording(self) -> None:
        """Their pages are built again, and no record's."""
        self.edit('notes/research-log.md', '- date: 2026-06-12\n', ''.join(
            f'- date: 2026-06-11\n  question: "[[{pid}]] at the mill"\n  repository: FamilySearch\n'
            f'  result: nil\n\n' for pid in ('p-2b3c4d5e6f', 'p-ajnng40q36')) + '- date: 2026-06-12\n')
        self.rebuilt_with_the_recording('p-2b3c4d5e6f', 'p-ajnng40q36')

    def test_a_line_in_the_research_log(self) -> None:
        """A search logged for neither of them leaves their pages, with the
        recording, as they are."""
        self.edit('notes/research-log.md', '  result: nil\n', '  result: nil, tried twice\n')
        self.rebuilt_with_the_recording()

    def test_the_recording_is_taken_away_and_put_back(self) -> None:
        """The pages that play it or link to a minute of it follow at once."""
        audio = self.root / INTERVIEW_AUDIO
        for there in (False, True):
            if there:
                self.write(INTERVIEW_AUDIO, 'not really audio')
            else:
                audio.unlink()
            result = self.changed_build()
            self.assert_targeted(result)
            self.assertEqual(self.recording_shown(), [there] * 4)
            self.assert_matches_full()


class TestChangedBuildRecordingsStayLinked(TestChangedBuildRecordingsStay):
    """The preview plays the archive's own file the same way."""

    linked = True


class TestChangedBuildBigRecord(_ArchiveCase):
    """The lodge roster names 70 members besides Thomas and Charley Layng.
    Each member's "who shares records" chart shows only the first 60 people,
    so renaming the last member reaches the pages whose chart named him or
    will, not all 70."""

    MEMBERS = 70
    ROSTER = 'sources/other/hartley-lodge-roster_s-3m7k9n2p4q.md'

    @staticmethod
    def member(n: int) -> tuple[str, str]:
        return f'p-zz{n:08d}', f'Lodger {n:02d} Fairweather'

    def prepare_archive(self) -> None:
        lines = []
        for n in range(1, self.MEMBERS + 1):
            pid, name = self.member(n)
            self.write(f'people/stubs/member__{n:02d}_{pid}.md', (
                f'---\nid: {pid}\naliases: [{pid}, {name}]\nname: {name}\nsex: M\n'
                f'living: false\ntier: stub\n---\n\n# {name}\n'))
            lines.append(f'  - "[[{pid}|{name}]]"\n')
        self.edit(self.ROSTER, '  - "[[p-ajnng40q36|Charley Layng]]"\n',
                  '  - "[[p-ajnng40q36|Charley Layng]]"\n' + ''.join(lines))

    def test_renaming_one_member_rebuilds_only_the_charts_that_name_him(self) -> None:
        pid, name = self.member(self.MEMBERS)
        self.edit(f'people/stubs/member__{self.MEMBERS:02d}_{pid}.md',
                  f'name: {name}', 'name: Lodger 71 Fairweather')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()
        people = [k for k in result['rebuilt'] if k.startswith('p:')]
        self.assertLess(len(people), 20, people)

    def test_renaming_a_member_every_chart_shows_reaches_them_all(self) -> None:
        pid, name = self.member(1)
        self.edit(f'people/stubs/member__01_{pid}.md', f'name: {name}', 'name: Lodger 00 Fairweather')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()
        for n in range(2, self.MEMBERS + 1):
            self.assertIn(f'p:{self.member(n)[0]}', result['rebuilt'])

    def member_file(self, n: int) -> str:
        return f'people/stubs/member__{n:02d}_{self.member(n)[0]}.md'

    def assert_no_dead_person_links(self) -> None:
        dead = set()
        for rel, data in site_files(self.out).items():
            if not rel.endswith('.html'):
                continue
            for pid in re.findall(rb'persons/(p-[0-9a-z]+)\.html', data):
                if not (self.out / 'persons' / f'{pid.decode()}.html').is_file():
                    dead.add((rel, pid.decode()))
        self.assertEqual(sorted(dead)[:5], [])

    def merge(self, gone: int, into: int, link: bool = False) -> None:
        """After a merge every page is what a full build writes (the "not
        ready to share" note aside, when the merge is held for the privacy
        check): no chart still links to the merged-away page."""
        target = self.member(into)[0]
        target = f'"[[{target}]]"' if link else target
        self.edit(self.member_file(gone), 'tier: stub\n',
                  f'tier: stub\nmerged_into: {target}\n')
        self.assert_targeted(self.changed_build())
        got = {k: v for k, v in site_files(self.out).items()
               if k != site_changes.NOT_READY_FILE}
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        self.assertEqual(site_differences(got, want), [])
        self.assert_no_dead_person_links()

    def test_merging_an_early_member_into_a_late_one(self) -> None:
        self.merge(3, 68)

    def test_merging_a_late_member_into_an_early_one(self) -> None:
        self.merge(68, 3)

    def test_merging_written_as_a_link(self) -> None:
        self.merge(3, 68, link=True)

    def test_a_member_whose_file_is_deleted_leaves_every_chart(self) -> None:
        (self.root / self.member_file(70)).unlink()
        self.changed_build()
        self.assert_matches_full()
        self.assert_no_dead_person_links()

    def test_a_member_marked_living_waits_for_the_full_build(self) -> None:
        pid, name = self.member(3)
        self.edit(self.member_file(3), 'living: false', 'living: true')
        self.assert_privacy_waiting(self.changed_build(), pid, exact_for=[pid], withheld=name)

    def test_a_restricted_member_waits_for_the_full_build(self) -> None:
        pid, name = self.member(68)
        self.edit(self.member_file(68), 'living: false', 'living: false\nrestricted: by-request')
        self.assert_privacy_waiting(self.changed_build(), pid, exact_for=[pid], withheld=name)


class TestChangedBuildKinship(_ArchiveCase):
    """A census household table says how each person in it is related to the
    home person; the other source pages say only the part a person plays."""

    def prepare_archive(self) -> None:
        text = """---
id: s-ce19200001
title: 1965 census, Bradford household
source_type: census
source_date: 1965
source_class: original
citation: A made-up census page.
people:
  - "[[p-2b3c4d5e6f|James Robert Bradford]]"
---

## Claims
```yaml
```

## Household
```yaml
columns: [Name, Relation]
rows:
  - person: "[[p-2b3c4d5e6f|James Robert Bradford]]"
    answers: ["Bradford, James", Son]
```
"""
        path = self.root / 'sources' / 'census' / '1965-census-bradford-household_s-ce19200001.md'
        path.write_text(text, encoding='utf-8', newline='\n')

    def test_family_tie_rejected(self) -> None:
        """The two people and their families are rebuilt, and nothing waits
        for a full build: no page outside the relationship page says how anyone is related to
        the home person, so the 1965 census's household table
        (`s-ce19200001`) has no wording to go stale."""
        self.edit('sources/other/hartley-family-notes_s-fa1234567b.md',
                  '    - "[[p-cd795c61e0|Margaret A. Cole]]"\n  status: accepted',
                  '    - "[[p-cd795c61e0|Margaret A. Cole]]"\n  status: rejected')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertTrue({f'p:{p}' for p in ('p-de957bcda1', 'p-2b3c4d5e6f')}
                        <= set(result['rebuilt']))
        self.assertFalse(any(reason == 'kin' for _e, reason in self.pending()))
        self.assertFalse(any('Relationship wording' in n for n in result['notes']), result['notes'])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assert_matches_full()


def _person_text(pid: str, name: str, more: str = '') -> str:
    return (f'---\nid: {pid}\nname: {name}\nsex: F\nliving: false\ntier: stub\n{more}---\n\n'
            f'# {name}\n')


def _source_text(sid: str, title: str, claims: str, more: str = '', notes: str = '') -> str:
    return (f'---\nid: {sid}\ntitle: {title}\nsource_type: letter\nsource_date: 1901\n'
            f'source_class: original\n{more}---\n\n{notes}\n\n## Claims\n```yaml\n{claims}```\n')


class TestChangedBuildOneAtATime(_ArchiveCase):
    """New people, records and stories go onto the site a few pages at a
    time: only the pages that show them are rebuilt, nothing waits for a
    full build, and the folder equals one."""

    AMOS = 'p-zz11111111'
    FAR = 'p:p-0a1b2c3d4e'       # Alex Bradford, generations away
    LETTER = 'sources/other/letter-about-amos_s-zz11111111.md'

    def tie(self, parent: str, child: str, status: str = 'accepted') -> str:
        return (f'- value: Amos was the parent in this letter\n  id: c-zz11111111\n'
                f'  type: relationship\n  subtype: biological\n  persons: [{parent}, {child}]\n'
                f'  roles:\n    parent: [{parent}]\n    child: [{child}]\n'
                f'  status: {status}\n  confidence: high\n')

    def add_amos(self) -> None:
        """A parent for Arthur Penrose, with a family name nobody has."""
        self.write(f'people/stubs/quimby__amos_{self.AMOS}.md', _person_text(self.AMOS, 'Amos Quimby'))
        self.write(self.LETTER, _source_text('s-zz11111111', 'A letter about Amos',
                                             self.tie(self.AMOS, 'p-scy53nxt2z')))

    def assert_a_few_pages(self, result: dict, *reached: str) -> None:
        self.assert_targeted(result)
        people = {k for k in result['rebuilt'] if k.startswith('p:')}
        self.assertLessEqual({f'p:{p}' for p in reached}, people)
        self.assertNotIn(self.FAR, people)
        self.assertFalse([e for e in self.pending() if e[1] != 'related'], self.pending())
        self.assert_matches_full()

    def test_a_new_person_with_a_family_tie(self) -> None:
        self.add_amos()
        result = self.changed_build()
        self.assert_a_few_pages(result, self.AMOS, 'p-scy53nxt2z')
        self.assertIn('surnames/quimby.html', site_files(self.out))

    def test_the_last_of_a_family_name_leaves_without_a_full_build(self) -> None:
        """His family name's page and the couple's go with him; the pages
        that linked them are rebuilt, and nobody else's."""
        self.add_amos()
        self.changed_build()
        (self.root / f'people/stubs/quimby__amos_{self.AMOS}.md').unlink()
        (self.root / self.LETTER).unlink()
        result = self.changed_build()
        self.assertNotIn('surnames/quimby.html', site_files(self.out))
        self.assert_a_few_pages(result, 'p-scy53nxt2z')

    def test_a_story_reaches_whom_it_names_then_lets_them_go(self) -> None:
        words = '---\ntitle: The bee man\nshare: true\n---\n\n[[{}]] kept bees all his life.\n'
        self.write('notes/narratives/the-bee-man.md', words.format('p-scy53nxt2z'))
        self.assert_a_few_pages(self.changed_build(), 'p-scy53nxt2z')
        self.write('notes/narratives/the-bee-man.md', words.format('p-2aq2cn4t5n'))
        self.assert_a_few_pages(self.changed_build(), 'p-scy53nxt2z', 'p-2aq2cn4t5n')
        (self.root / 'notes/narratives/the-bee-man.md').unlink()
        self.assert_a_few_pages(self.changed_build(), 'p-2aq2cn4t5n')

    def test_a_record_that_becomes_a_newspaper_clipping(self) -> None:
        self.write(self.LETTER, _source_text('s-zz11111111', 'A letter about Arthur', '',
                                             'people:\n  - "[[p-scy53nxt2z]]"\n'))
        self.assert_a_few_pages(self.changed_build(), 'p-scy53nxt2z')
        self.edit(self.LETTER, 'source_type: letter', 'source_type: newspaper')
        self.assert_a_few_pages(self.changed_build(), 'p-scy53nxt2z')

    def test_a_record_that_names_an_ancestry_tree(self) -> None:
        self.edit(ARTHUR, 'living: false\n',
                  'living: false\nexternal_ids:\n  ancestry: "192837465"\n')
        self.changed_build()
        self.write(self.LETTER, _source_text(
            's-zz11111111', 'A saved page', '',
            notes='https://www.ancestry.com/family-tree/person/tree/382013742/person/192837465/facts'))
        self.assert_a_few_pages(self.changed_build(), 'p-scy53nxt2z')
        self.assertIn(b'tree/382013742', site_files(self.out)['persons/p-scy53nxt2z.html'])


class TestChangedBuildOneAtATimeLinked(TestChangedBuildOneAtATime):
    linked = True


class TestChangedBuildKeptForTheDead(_ArchiveCase):
    """The Bradford notes and the 2015 obituary are kept for the dead while
    they name the living (SPEC 21): a quick build after editing them writes
    what a full build writes, and never links the living."""

    NOTES = 'sources/other/bradford-family-genealogy-notes_s-fc3456789d.md'
    LIVING = ('persons/p-3c4d5e6f7g', 'persons/p-0a1b2c3d4e')   # Carol, Alex

    def test_a_retitled_record_matches_a_full_build(self):
        self.edit(self.NOTES, 'title: Bradford family genealogy notes - handwritten, undated',
                  'title: Notes Carol Bradford kept')
        self.changed_build()
        self.assert_matches_full()
        for link in self.LIVING:
            self.assert_nowhere(link)

    def test_an_edit_beside_them_matches_a_full_build(self):
        self.edit(LODGE_ROSTER, 'status: accepted', 'status: rejected')
        self.changed_build()
        self.assert_matches_full()
        for link in self.LIVING:
            self.assert_nowhere(link)


class TestChangedBuildRelatedSources(_ArchiveCase):
    """A source page names the records before and after it in date order
    and some related ones. A quick build rebuilds the changed record's page
    and the pages that sat next to it, before and after the edit; pages that
    only might list it as related wait for a full build, and say so."""

    HUNTERS = 'sources/newspaper/1883-hunters-return-fairview_s-ge9ac9h64p.md'
    SID = 's-ge9ac9h64p'

    def steps(self) -> set[str]:
        """The records the changed one's own page links to, before and after."""
        page = (self.out / 'sources' / f'{self.SID}.html').read_text(encoding='utf-8')
        return set(re.findall(r'rel="(?:prev|next)" href="(s-[0-9a-z]+)\.html"', page))

    def test_a_moved_record_rebuilds_its_old_and_new_neighbours_only(self) -> None:
        old = self.steps()
        self.assertTrue(old)
        self.edit(self.HUNTERS, "source_date: '1883-12-20'", "source_date: '1960-01-01'")
        result = self.changed_build()
        new = self.steps()
        self.assertNotEqual(old, new)
        for sid in old | new | {self.SID}:
            self.assertIn(f's:{sid}', result['rebuilt'])
        self.assert_matches_full_but_pending_or_exact()

    def assert_matches_full_but_pending_or_exact(self) -> None:
        want = full_build_files(site, self.root, self.out)
        got = site_files(self.out)
        stale = {k for k in got if k.startswith('sources/') and got[k] != want[k]}
        waiting = {f'sources/{e}.html' for e, reason in self.pending() if reason == 'related'}
        self.assertLessEqual(stale, waiting, stale - waiting)

    def test_a_page_that_may_list_a_changed_record_is_noted_not_rebuilt(self) -> None:
        self.edit(self.HUNTERS, 'title: ', 'title: A new title, ')
        result = self.changed_build()
        self.assertIn(f's:{self.SID}', result['rebuilt'])
        self.assert_matches_full_but_pending_or_exact()
        site_changes_pending = [e for e, reason in self.pending() if reason == 'related']
        self.assertTrue(all(e.startswith('s-') for e in site_changes_pending))
        self.assertFalse(any(f's:{e}' in result['rebuilt'] for e in site_changes_pending))

    def test_editing_a_record_no_page_lists_does_not_stop_the_build(self) -> None:
        """A record that is in no page's Related sources (and no neighbour's
        Earlier or Later) is the common case: the quick build must still
        rebuild its page, not stop on the empty list."""
        pages = {p.stem: p.read_text(encoding='utf-8')
                 for p in (self.out / 'sources').glob('s-*.html')}
        related = {sid: ''.join(re.findall(
            r'<section id="related" class="section section-related source-related".*?</section>', text, re.S))
            for sid, text in pages.items()}
        unlisted = [sid for sid in sorted(pages)
                    if not any(f'{sid}.html' in text
                               for other, text in related.items() if other != sid)]
        self.assertTrue(unlisted, 'the example archive has a record nobody links')
        sid = unlisted[0]
        path = next(self.root.glob(f'sources/**/*_{sid}.md'))
        rel = path.relative_to(self.root).as_posix()
        self.edit(rel, 'title: ', 'title: A new title, ')
        result = self.changed_build()
        self.assertIn(f's:{sid}', result['rebuilt'])


class TestChangedBuildCopyLinkRemoved(_ArchiveCase):
    """Two undated cards that name nobody, the second marked a copy of the
    first (`copy_of:`). When the owner takes the link off, a quick build
    rebuilds the first card's page too, so it stops naming a copy it no
    longer has, though nothing else joins the two."""

    FIRST = 's-qq00000001'
    SECOND = 's-qq00000002'
    SECOND_REL = f'sources/vital-record/second-card_{SECOND}.md'

    def prepare_archive(self) -> None:
        for sid, rel, extra in (
                (self.FIRST, f'sources/vital-record/first-card_{self.FIRST}.md', ''),
                (self.SECOND, self.SECOND_REL, f'copy_of: {self.FIRST}\n')):
            self.write(rel, f'---\nid: {sid}\ntitle: Card {sid[-1]}\nsource_type: vital-record\n'
                            f'{extra}created: 2026-01-01\n---\n\n## Notes\n')

    def test_the_old_partner_stops_naming_the_copy(self) -> None:
        first = self.out / 'sources' / f'{self.FIRST}.html'
        self.assertIn('Another copy of this record', first.read_text(encoding='utf-8'))
        self.edit(self.SECOND_REL, f'copy_of: {self.FIRST}\n', '')
        result = self.changed_build()
        self.assertIn(f's:{self.FIRST}', result['rebuilt'])
        self.assertNotIn('Another copy of this record', first.read_text(encoding='utf-8'))


class TestChangedBuildGoneRelated(_ArchiveCase):
    """Two records of one household name each other under Related sources.
    When one goes, the other must not keep a link to it."""

    CLAIM = '''- value: Hartley household in {year}
  id: c-cc0000000{n}
  type: residence
  persons:
    - "[[p-de957bcda1|Thomas Edward Hartley]]"
  date: "{year}"
  status: accepted
  reviewed: 2026-06-14
  reviewed_by: human
  roles:
    head: p-de957bcda1
'''
    HEAD = '''---
id: s-cc0000000{n}
title: {year} census, Hartley
source_type: census
source_date: {year}
source_class: original
citation: A made-up page.
---

## Claims
```yaml
{claim}```
'''

    def prepare_archive(self) -> None:
        for n, year in ((1, 1930), (2, 1931)):
            text = self.HEAD.format(n=n, year=year, claim=self.CLAIM.format(year=year, n=n))
            path = self.root / 'sources' / 'census' / f'{year}-census-hartley_s-cc0000000{n}.md'
            path.write_text(text, encoding='utf-8', newline='\n')

    def page(self, sid: str) -> str:
        return (self.out / 'sources' / f'{sid}.html').read_text(encoding='utf-8')

    def test_a_deleted_record_leaves_no_link_on_the_page_that_listed_it(self) -> None:
        self.assertIn('s-cc00000001.html', self.page('s-cc00000002'))
        (self.root / 'sources' / 'census' / '1930-census-hartley_s-cc00000001.md').unlink()
        result = self.changed_build()
        self.assertNotIn('s:s-cc00000001', result['rebuilt'])
        self.assertIn('s:s-cc00000002', result['rebuilt'])
        self.assertFalse((self.out / 'sources' / 's-cc00000001.html').exists())
        self.assertNotIn('s-cc00000001.html', self.page('s-cc00000002'))

    def test_a_record_that_stays_but_changes_notes_the_page_that_lists_it(self) -> None:
        self.edit('sources/census/1930-census-hartley_s-cc00000001.md',
                  'title: 1930 census, Hartley', 'title: 1930 census, Hartley household')
        result = self.changed_build()
        self.assertIn('s:s-cc00000001', result['rebuilt'])
        want = full_build_files(site, self.root, self.out)
        got = site_files(self.out)
        # The page that lists it is either rebuilt now (it is the next record
        # in date order) or noted as waiting for a full build; never silent.
        waiting = {e for e, reason in self.pending() if reason == 'related'}
        if got['sources/s-cc00000002.html'] != want['sources/s-cc00000002.html']:
            self.assertIn('s-cc00000002', waiting)


class TestChangedBuildPictureBack(_ArchiveCase):
    """A picture missing at the last build that comes back is shown."""

    PORTRAIT = 'photos/thomas-hartley-portrait.jpg'

    def prepare_archive(self) -> None:
        self.held = Path(self._tmp.name) / 'held.jpg'
        shutil.move(str(self.root / self.PORTRAIT), str(self.held))

    def test_picture_put_back(self) -> None:
        shutil.move(str(self.held), str(self.root / self.PORTRAIT))
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertIn('p:p-de957bcda1', result['rebuilt'])
        self.assert_matches_full()


class TestChangedBuildPhotoByName(_ArchiveCase):
    """A photo a biography embeds by its bare file name, missing at first,
    found after one `--changed` build that did not rebuild that page."""

    def prepare_archive(self) -> None:
        self.edit(JAMES, '\n## Stories', '\n![[late-arrival.jpg]]\n\n## Stories')

    def test_photo_arrives_after_an_unrelated_changed_build(self) -> None:
        self.edit(HOME, 'A record of the Hartley family', 'Welcome.\n\nA record of the Hartley family')
        self.assertNotIn('p:p-2b3c4d5e6f', self.changed_build()['rebuilt'])
        late = self.root / 'photos' / '1960' / 'late-arrival.jpg'
        late.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(self.root / 'photos' / 'thomas-hartley-portrait.jpg', late)
        result = self.changed_build()
        self.assertIn('p:p-2b3c4d5e6f', result['rebuilt'])
        self.assert_matches_full()


LODGE = 'sources/other/hartley-lodge-roster_s-3m7k9n2p4q.md'


class TestChangedBuildWaitingPrivacy(_ArchiveCase):
    """A privacy change waiting for a full build is never forgotten."""

    def wait_for_privacy(self) -> Path:
        self.edit(CALVIN, 'living: false', 'living: true')
        self.assert_targeted(self.changed_build())
        self.assertIn(('p-fa7541e871', 'privacy'), self.pending())
        self.assertTrue((self.out / site_changes.NOT_READY_FILE).is_file())
        return _lib.pending_rebuild_path(self.root, site_changes.log_target(self.out))

    def assert_damaged_log_fails_closed(self) -> None:
        import lint
        findings, _notes = lint.pending_site_rebuilds(self.root)
        self.assertEqual([f.code for f in findings], ['W204'])
        self.assertIn('damaged', findings[0].message)
        self.assertTrue((self.out / site_changes.NOT_READY_FILE).is_file())
        self.edit(LODGE, 'status: accepted', 'status: rejected')
        result = self.changed_build()
        self.assert_full(result)
        self.assertEqual(self.pending(), [])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assertEqual(lint.pending_site_rebuilds(self.root), ([], []))
        self.assert_matches_full()
        self.assert_calvin_unnamed()

    def test_log_that_is_not_utf8(self) -> None:
        log = self.wait_for_privacy()
        with open(log, 'ab') as fh:
            fh.write(b'\xff\n')
        self.assert_damaged_log_fails_closed()

    def test_log_without_its_header(self) -> None:
        log = self.wait_for_privacy()
        lines = log.read_text(encoding='utf-8').splitlines(keepends=True)
        log.write_text(''.join(line for line in lines if not line.startswith('#')),
                       encoding='utf-8')
        self.assert_damaged_log_fails_closed()

    def test_log_cut_off(self) -> None:
        log = self.wait_for_privacy()
        log.write_bytes(log.read_bytes().rstrip(b'\n'))
        self.assert_damaged_log_fails_closed()

    def test_a_missed_page_is_caught(self) -> None:
        """The check itself: a planner that leaves out a page the edit reaches
        (Thomas, Calvin's father, whose tree shows him) must fail it."""
        original = site_changes.plan_changed_build

        def missing_thomas(*args, **kwargs):
            plan = original(*args, **kwargs)
            plan.rebuild.discard('p:p-de957bcda1')
            return plan
        self.edit(CALVIN, 'living: false', 'living: true')
        with unittest.mock.patch.object(site_changes, 'plan_changed_build', missing_thomas):
            result = self.changed_build()
        self.assertNotIn('p:p-de957bcda1', result['rebuilt'])
        with self.assertRaises(AssertionError):
            self.assert_matches_full_but_pending(exact_for=['p-fa7541e871'])


class TestPendingRebuildLog(unittest.TestCase):
    """The shared pending-rebuild log (`_lib.pending_rebuild_*`) and what
    `fha lint` says about it (W204)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_entries_are_kept_once_in_order(self) -> None:
        _lib.pending_rebuild_add(self.root, 'site-x', [('p-1', 'kin'), ('s-2', 'privacy')],
                                 header={'out': 'generated/site', 'mode': 'standalone'})
        n = _lib.pending_rebuild_add(self.root, 'site-x', [('p-1', 'kin'), ('l-3', 'kin')])
        self.assertEqual(n, 3)
        header, entries = _lib.pending_rebuild_read(_lib.pending_rebuild_path(self.root, 'site-x'))
        self.assertEqual(entries, [('p-1', 'kin'), ('s-2', 'privacy'), ('l-3', 'kin')])
        self.assertEqual(header['mode'], 'standalone')
        _lib.pending_rebuild_clear(self.root, 'site-x')
        self.assertFalse(_lib.pending_rebuild_path(self.root, 'site-x').exists())

    def _lint(self, entries, mode='standalone'):
        import lint
        _lib.pending_rebuild_clear(self.root, 'site-x')
        if entries:
            _lib.pending_rebuild_add(self.root, 'site-x', entries,
                                     header={'out': 'generated/site', 'mode': mode})
        return lint.pending_site_rebuilds(self.root)

    def test_lint_levels(self) -> None:
        def kin(n):
            return [(f'p-{i}', 'kin') for i in range(n)]
        findings, notes = self._lint([])
        self.assertEqual((findings, notes), ([], []))
        findings, notes = self._lint(kin(1))
        self.assertEqual(findings, [])
        self.assertIn('when convenient', notes[0])
        findings, notes = self._lint(kin(24))
        self.assertEqual(findings, [])
        findings, notes = self._lint(kin(25))
        self.assertEqual([f.code for f in findings], ['W204'])
        self.assertNotIn(' now', findings[0].message)
        findings, notes = self._lint(kin(200))
        self.assertIn('run `fha site --full` now', findings[0].message)
        findings, notes = self._lint([('p-1', 'privacy')])
        self.assertEqual([f.code for f in findings], ['W204'])
        self.assertIn('before sharing', findings[0].message)
        self.assertEqual(self._lint(kin(30), mode='linked'), ([], []))


class TestChangedBuildLinked(_ArchiveCase):
    """The linked preview keeps its own record and takes the same short cut."""

    linked = True

    def test_fact_edited(self) -> None:
        self.edit(MARRIAGE_1898, 'date: 1898-04-22', 'date: 1898-04-24')
        self.changed_build()
        self.assert_matches_full()

    def test_question_names_someone_far_away(self) -> None:
        """A question in Thomas's research file that now also names James
        (more than three family steps from Thomas) shows on James's page."""
        self.edit(THOMAS.replace('_p-de957bcda1.md', '_research_p-de957bcda1.md').replace(
                      'hartley__thomas_edward_', 'hartley__thomas_edward_'),
                  '- refs: [p-de957bcda1, p-cd795c61e0]',
                  '- refs: [p-de957bcda1, p-cd795c61e0, p-2b3c4d5e6f]')
        self.changed_build()
        self.assert_matches_full()

    def test_a_town_registered_for_words_alone_rebuilds_their_page(self) -> None:
        """James lived in "Topeka, Kansas", words with no registered place.
        A town registered with Topeka as an old name makes those words that
        town: the place box on his page names it after a quick build too,
        though no record of his changed."""
        self.edit('sources/other/bradford-family-genealogy-notes_s-fc3456789d.md',
                  '- value: Carol Anne Simmons and Alex',
                  '- value: James Robert Bradford lived in Topeka, Kansas (1990)\n'
                  '  id: c-fczz00005e\n  type: residence\n  persons:\n'
                  '    - "[[p-2b3c4d5e6f|James Robert Bradford]]"\n  date: 1990\n'
                  '  status: accepted\n  place_text: Topeka, Kansas\n\n'
                  '- value: Carol Anne Simmons and Alex')
        self.changed_build()
        self.edit('places/places.yaml', '- id: l-7c1a9f4e22\n',
                  '- id: l-zz33333333\n  name: Shawnee Town\n  kind: town\n'
                  '  hierarchy: Shawnee Town, Kansas, USA\n  alt_names: [Topeka]\n'
                  '- id: l-7c1a9f4e22\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertIn('p:p-2b3c4d5e6f', result['rebuilt'])
        page = (self.out / 'persons' / 'p-2b3c4d5e6f.html').read_text(encoding='utf-8')
        self.assertRegex(page, r'class="tl-place[^"]*"><span><span class="visually-hidden">In '
                               r'</span>(<a [^>]*>)?Shawnee Town')
        self.assert_matches_full()

    def _james_lives_in_topeka_words(self) -> None:
        self.edit('sources/other/bradford-family-genealogy-notes_s-fc3456789d.md',
                  '- value: Carol Anne Simmons and Alex',
                  '- value: James Robert Bradford lived in Topeka, Kansas (1990)\n'
                  '  id: c-fczz00005e\n  type: residence\n  persons:\n'
                  '    - "[[p-2b3c4d5e6f|James Robert Bradford]]"\n  date: 1990\n'
                  '  status: accepted\n  place_text: Topeka, Kansas\n\n'
                  '- value: Carol Anne Simmons and Alex')
        self.changed_build()

    def test_lived_in_follows_a_registered_town_and_only_that_page_is_rebuilt(self) -> None:
        """A town registered for the words James's record gives changes the
        towns his Key facts name ("Lived in"), the same as the place boxes
        beside his timeline, and a quick build rebuilds his page alone, not
        every person's."""
        self._james_lives_in_topeka_words()
        self.edit('places/places.yaml', '- id: l-7c1a9f4e22\n',
                  '- id: l-zz33333333\n  name: Shawnee Town\n  kind: town\n'
                  '  hierarchy: Shawnee Town, Kansas, USA\n  alt_names: [Topeka]\n'
                  '- id: l-7c1a9f4e22\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual([k for k in result['rebuilt'] if k.startswith('p:')], ['p:p-2b3c4d5e6f'])
        page = (self.out / 'persons' / 'p-2b3c4d5e6f.html').read_text(encoding='utf-8')
        lived = re.search(r'<dt id="fact-lived-in">.*?</dt>\s*<dd>(.*?)</dd>', page, re.S).group(1)
        self.assertRegex(lived, r'<a [^>]*>Shawnee Town</a>')   # linked: the town has a page
        self.assert_matches_full()

    def test_a_place_gaining_a_town_above_it_rebuilds_who_was_there_only(self) -> None:
        """A place that gains `within:` a town reads as that town, so the
        pages of the people whose records name it are rebuilt, and equal a
        full build; a place's coordinates, which change no reading, rebuild
        only the pages that name that place."""
        self.edit('places/places.yaml', '  coords: [39.8, -95.6]\n', '  coords: [39.9, -95.6]\n')
        result = self.changed_build()
        self.assert_targeted(result)
        # Only the people whose records name that place, not every person.
        everyone = len(list((self.out / 'persons').glob('*.html')))
        people = [k for k in result['rebuilt'] if k.startswith('p:')]
        self.assertLess(len(people), everyone // 2, (len(people), everyone))
        self.assert_matches_full()
        self.edit('places/places.yaml', '  name: Easton\n', '  name: Easton\n  within: l-7c1a9f4e22\n')
        result = self.changed_build()
        self.assert_targeted(result)
        people = [k for k in result['rebuilt'] if k.startswith('p:')]
        self.assertIn('p:p-de957bcda1', people)
        self.assertLess(len(people), 20, people)
        self.assert_matches_full()

    def test_a_stay_row_on_a_place_page_follows_each_record_behind_it(self) -> None:
        """A town's Timeline merges one household's records into a row, "living
        here, 1990 to 1995 (2 records)". Editing any one of the records
        rebuilds the town's page the way a full build writes it."""
        def residence(cid: str, year: str) -> str:
            return (f'- value: James Robert Bradford lived in Fairview ({year})\n'
                    f'  id: {cid}\n  type: residence\n  persons:\n'
                    '    - "[[p-2b3c4d5e6f|James Robert Bradford]]"\n'
                    f'  date: {year}\n  place: l-7c1a9f4e22\n  status: accepted\n\n')
        notes = 'sources/other/bradford-family-genealogy-notes_s-fc3456789d.md'
        self.edit(notes, '- value: Carol Anne Simmons and Alex',
                  residence('c-fczz00005e', '1990') + residence('c-fczz00005f', '1995')
                  + '- value: Carol Anne Simmons and Alex')
        self.changed_build()
        page = (self.out / 'places' / 'l-7c1a9f4e22.html').read_text(encoding='utf-8')
        self.assertIn('1990 to 1995', page)
        self.assert_matches_full()
        self.edit(notes, 'date: 1995\n  place: l-7c1a9f4e22', 'date: 2001\n  place: l-7c1a9f4e22')
        self.changed_build()
        page = (self.out / 'places' / 'l-7c1a9f4e22.html').read_text(encoding='utf-8')
        self.assertIn('1990 to 2001', page)
        self.assert_matches_full()

    def test_a_record_in_another_town_changes_the_stay_split_here(self) -> None:
        """James lived in Fairview in 1990 and 1995: one stay, "1990 to 1995".
        Two residences in Easton between them make it two stays, so the
        Fairview timeline changes though no Fairview record did, and a quick
        build writes it as a full build does. The list of who lived there
        joins his years without looking at other towns, so only the timeline
        is read."""
        def timeline(page: str) -> str:
            return page.split('id="timeline"', 1)[1].split('</section>', 1)[0]
        def residence(cid: str, year: str, place: str) -> str:
            return (f'- value: James Robert Bradford lived there ({year})\n'
                    f'  id: {cid}\n  type: residence\n  persons:\n'
                    '    - "[[p-2b3c4d5e6f|James Robert Bradford]]"\n'
                    f'  date: {year}\n  place: {place}\n  status: accepted\n\n')
        notes = 'sources/other/bradford-family-genealogy-notes_s-fc3456789d.md'
        fairview, easton = 'l-7c1a9f4e22', 'l-hs0wwyd15z'
        self.edit(notes, '- value: Carol Anne Simmons and Alex',
                  residence('c-fczz00005e', '1990', fairview) + residence('c-fczz00005f', '1995', fairview)
                  + '- value: Carol Anne Simmons and Alex')
        self.changed_build()
        page = (self.out / 'places' / f'{fairview}.html').read_text(encoding='utf-8')
        self.assertIn('1990 to 1995', timeline(page))
        self.edit(notes, '- value: Carol Anne Simmons and Alex',
                  residence('c-fczz00005g', '1991', easton) + residence('c-fczz00005h', '1993', easton)
                  + '- value: Carol Anne Simmons and Alex')
        self.changed_build()
        page = (self.out / 'places' / f'{fairview}.html').read_text(encoding='utf-8')
        self.assertNotIn('1990 to 1995', timeline(page))
        self.assert_matches_full()

    def test_mode_switch_builds_everything(self) -> None:
        result = _quiet(site.run_site, self.root, self.out, linked=False, changed=True)
        self.assertIsNone(result['rebuilt'])

    def test_privacy_change_never_marks_the_preview(self) -> None:
        """The linked preview is the owner's own: a waiting privacy change is
        logged, but no "not ready to share" file goes into it, and lint
        speaks only of the shared site."""
        import lint
        self.edit(CALVIN, 'living: false', 'living: true')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assertEqual(lint.pending_site_rebuilds(self.root), ([], []))


class TestChangedBuildLinkedPrivacy(_ArchiveCase):
    """The preview withholds nothing but says on its pages what the family
    site holds back. After a privacy edit a quick build of the preview
    rebuilds the pages whose words that changes, so it matches a full
    preview build with nothing left waiting (#783)."""

    linked = True

    def assert_preview_up_to_date(self, result: dict) -> None:
        self.assert_targeted(result)
        self.assertEqual(self.pending(), [])
        self.assertNotIn(site_changes.PREVIEW_WAITING, result['notes'])
        self.assertNotIn(site_changes.PRIVACY_WAITING, result['notes'])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assert_matches_full()

    def test_a_restricted_place_says_so_on_its_page_at_once(self) -> None:
        """Easton marked restricted: its preview page says it is not on the
        shared site after a quick build, as after a full one."""
        page = self.out / 'places' / f'{EASTON}.html'
        self.assertNotIn('Not on the shared site', page.read_text(encoding='utf-8'))
        self.edit('places/places.yaml', '  name: Easton\n', '  name: Easton\n  restricted: true\n')
        result = self.changed_build()
        self.assertIn(f'l:{EASTON}', result['rebuilt'])
        self.assertIn('Not on the shared site', page.read_text(encoding='utf-8'))
        self.assert_preview_up_to_date(result)

    def test_a_place_restricted_then_opened_again(self) -> None:
        self.edit('places/places.yaml', '  name: Easton\n', '  name: Easton\n  restricted: true\n')
        self.changed_build()
        self.edit('places/places.yaml', '  name: Easton\n  restricted: true\n', '  name: Easton\n')
        self.assert_preview_up_to_date(self.changed_build())

    def test_an_address_no_longer_restricted(self) -> None:
        self.edit('places/places.yaml', '  coords: [39.8123, -95.6045]\n  restricted: true\n',
                  '  coords: [39.8123, -95.6045]\n')
        self.assert_preview_up_to_date(self.changed_build())

    def test_a_town_restricted_with_addresses_inside(self) -> None:
        """Fairview restricted: the addresses inside it say whose restriction
        they take."""
        self.edit('places/places.yaml', '- id: l-7c1a9f4e22\n  name: Fairview\n',
                  '- id: l-7c1a9f4e22\n  name: Fairview\n  restricted: true\n')
        self.assert_preview_up_to_date(self.changed_build())

    def test_person_marked_living_then_not(self) -> None:
        self.edit(CALVIN, 'living: false', 'living: true')
        self.assert_preview_up_to_date(self.changed_build())
        self.edit(CALVIN, 'living: true', 'living: false')
        self.assert_preview_up_to_date(self.changed_build())

    def test_person_by_request(self) -> None:
        self.edit(CALVIN, 'living: false', 'living: false\nrestricted: by-request')
        self.assert_preview_up_to_date(self.changed_build())

    def test_claim_restricted(self) -> None:
        self.edit(MARRIAGE_1898, '  status: accepted\n', '  status: accepted\n  restricted: true\n')
        self.assert_preview_up_to_date(self.changed_build())

    def test_source_restricted(self) -> None:
        self.edit(MARRIAGE_1898, 'source_class: original', 'source_class: original\nrestricted: true')
        self.assert_preview_up_to_date(self.changed_build())

    def test_face_tag_added(self) -> None:
        self.edit(JAMES, '\ncreated:', '\nface_tags: [Jim]\ncreated:')
        self.assert_preview_up_to_date(self.changed_build())

    def test_a_setting_changed_is_said_plainly(self) -> None:
        """A change to fha.yaml can reach every page: it waits for a full
        preview build, and the quick build says so in the preview's own
        words, with the command that refreshes it, never the shared site's
        "before sharing" line."""
        self.edit('fha.yaml', 'archive_name: The Hartley Family Archive',
                  'archive_name: The Hartley and Bradford Archive')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertIn(('*', 'privacy'), self.pending())
        self.assertIn(site_changes.PREVIEW_WAITING, result['notes'])
        self.assertIn('fha site --linked --full', site_changes.PREVIEW_WAITING)
        self.assertNotIn(site_changes.PRIVACY_WAITING, result['notes'])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        # The next quick build says it again until the full build.
        again = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertIn(site_changes.PREVIEW_WAITING, again['notes'])
        self.full_build()
        self.assert_matches_full()

    def test_a_deleted_living_person_leaves_nothing_waiting(self) -> None:
        """Amy Tillman, living, deleted: her page goes at once, and nothing
        is left to say the preview is out of date."""
        (self.root / 'people/stubs/tillman__amy_p-c3erm9dtf3.md').unlink()
        self.assert_preview_up_to_date(self.changed_build())
        self.assertFalse((self.out / 'persons' / 'p-c3erm9dtf3.html').exists())

    def test_a_restricted_record_deleted_leaves_nothing_waiting(self) -> None:
        self.edit(LODGE_ROSTER, '\n---\n', '\nrestricted: true\n---\n')
        self.changed_build()
        (self.root / LODGE_ROSTER).unlink()
        self.assert_preview_up_to_date(self.changed_build())


EASTON = 'l-hs0wwyd15z'


class TestChangedBuildLinkedPrivacyWithPhotos(_ArchiveCase):
    """The same with the photo catalog, on the preview (#783)."""

    linked = True
    photos = True

    def test_a_person_in_a_photo_marked_living(self) -> None:
        self.edit(CALEB, 'living: false', 'living: true')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual(self.pending(), [])
        self.assert_matches_full()

    def test_a_quick_build_with_nothing_to_do_still_says_so(self) -> None:
        """After an fha.yaml change, a quick build that finds nothing to
        rebuild (it stops at once, `site_noop`) still says the preview waits;
        a full build clears it. With the photo catalog, as only a build with
        a current catalog can stop at once."""
        self.edit('fha.yaml', 'archive_name: The Hartley Family Archive',
                  'archive_name: The Hartley and Bradford Archive')
        self.changed_build()
        again = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertTrue(again.get('up_to_date'), again['notes'])
        self.assertIn(site_changes.PREVIEW_WAITING, again['notes'])
        self.full_build()
        again = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertTrue(again.get('up_to_date'), again['notes'])
        self.assertNotIn(site_changes.PREVIEW_WAITING, again['notes'])

    def test_marked_living_while_the_catalog_is_out_of_date(self) -> None:
        """Caleb marked living and `fha index` run, but not `fha photoindex`:
        the build leaves the photo section out, as a full build would, while
        pages it did not rebuild still show their photos. It says so in
        plain words with the command that refreshes them, and `fha
        photoindex` then one quick build put every page right."""
        self.edit(CALEB, 'living: false', 'living: true')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assert_targeted(result)
        self.assertTrue(any(reason == 'privacy' for _e, reason in self.pending()), self.pending())
        self.assertIn(site_changes.PREVIEW_WAITING, result['notes'])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assert_targeted(self.changed_build())
        self.assert_matches_full()


class TestChangedBuildMenu(_ArchiveCase):
    """The menu leaves out Records differ while nothing differs. When a fact
    starts to differ, a quick build writes the new link into the header and
    footer of the pages it did not rebuild (between the markers base.html
    leaves, `site_menu`), so the folder equals a full build without
    rebuilding every page. A page with no markers is never patched blind: the
    build makes every page."""

    CENSUS_BIRTH = ('- value: Thomas Hartley born about 1840 in New York\n'
                    '  id: c-1b9d4e7a30\n  type: birth\n  persons:\n'
                    '    - "[[p-de957bcda1|Thomas Edward Hartley]]"\n  date: 1840~\n')

    @staticmethod
    def _remove_link(link: Path) -> None:
        """Take away the test's folder link, never what it leads to: a
        symlink (Linux, macOS) is unlinked, a Windows junction removed."""
        if link.is_symlink():
            link.unlink()
        elif link.exists():
            link.rmdir()

    def make_it_differ(self) -> None:
        self.edit(CENSUS_1880, self.CENSUS_BIRTH, self.CENSUS_BIRTH.replace('1840~', '1830'))

    def test_a_fact_that_starts_to_differ_puts_the_link_on_every_page(self) -> None:
        before = site_files(self.out)
        self.assertFalse(any(b'records-differ.html' in d for r, d in before.items()
                             if r.endswith('.html')))
        self.make_it_differ()
        result = self.changed_build()
        self.assert_targeted(result)
        # Nothing is left for a full build, and no page keeps the old menu.
        self.assertEqual(self.pending(), [])
        self.assertFalse(any('still show the old menu' in n for n in result['notes']),
                         result['notes'])
        self.assertTrue(any('The menu changed, and the new menu was put on ' in n
                            for n in result['notes']), result['notes'])
        self.assert_matches_full()
        # Pages the build did not rebuild were patched, not rebuilt.
        after = site_files(self.out)
        rebuilt = set(result['rebuilt'])
        untouched = [rel for rel in after if rel.startswith('persons/')
                     and f'p:{rel[8:-5]}' not in rebuilt and rel in before]
        self.assertTrue(untouched)
        for rel in untouched:
            with self.subTest(rel):
                self.assertIn(b'records-differ.html', after[rel])
                self.assertEqual(
                    re.sub(rb'<!-- fha:footer.*?<!-- /fha:footer -->', b'', after[rel], flags=re.S),
                    re.sub(rb'<!-- fha:footer.*?<!-- /fha:footer -->', b'', before[rel], flags=re.S))

    def test_a_section_that_goes_is_patched_out_of_every_page(self) -> None:
        self.make_it_differ()
        self.changed_build()
        self.edit(CENSUS_1880, self.CENSUS_BIRTH.replace('1840~', '1830'), self.CENSUS_BIRTH)
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual(self.pending(), [])
        self.assert_matches_full()
        self.assertFalse(any(b'records-differ.html' in d for r, d in site_files(self.out).items()
                             if r.endswith('.html')))

    def test_the_owners_own_pages_and_linked_folders_are_left_alone(self) -> None:
        # An owner's page with no markers, a copy of a site page inside a
        # linked folder that leads outside the site, and one marked page the
        # owner keeps: none is patched, and none sends the build to a full one.
        from test_site_resume import make_junction
        outside = Path(self._tmp.name) / 'outside'
        outside.mkdir()
        copy = outside / 'old-people.html'
        copy.write_bytes((self.out / 'people.html').read_bytes())
        make_junction(self.out / 'old', outside)
        self.addCleanup(self._remove_link, self.out / 'old')
        mine = self.out / 'my-reunion.html'
        mine.write_text('<p>Reunion 2026</p>', encoding='utf-8')
        kept = copy.read_bytes()
        self.make_it_differ()
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        menu = {'photos': '1', 'records_differ': '1'}
        env = __import__('jinja2').Environment(
            loader=__import__('jinja2').FileSystemLoader(str(ROOT / 'tools' / 'templates')),
            autoescape=__import__('jinja2').select_autoescape(['html']))
        builder_owned = ['index.html', 'people.html', 'old', 'persons']
        patched, unmarked = site_menu.patch_site(self.out, env, menu, builder_owned)
        self.assertEqual(unmarked, [])
        self.assertGreater(patched, 0)
        self.assertEqual(copy.read_bytes(), kept)
        self.assertEqual(mine.read_text(encoding='utf-8'), '<p>Reunion 2026</p>')

    def test_a_page_without_markers_is_never_patched_blind(self) -> None:
        # A page made by older tools has no markers: nothing is written, and
        # the build makes every page instead.
        menu = {'photos': '1', 'records_differ': '1'}
        import jinja2
        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(ROOT / 'tools' / 'templates')),
            autoescape=jinja2.select_autoescape(['html']))
        pages = {rel: (self.out / rel).read_bytes() for rel in ('index.html', 'people.html')}
        old = pages['people.html'].decode('utf-8')
        (self.out / 'people.html').write_bytes(
            re.sub(r'<!-- /?fha:(menu|footer)[^>]*-->', '', old).encode('utf-8'))
        patched, unmarked = site_menu.patch_site(self.out, env, menu, ['index.html', 'people.html'])
        self.assertEqual((patched, unmarked), (0, ['people.html']))
        self.assertEqual((self.out / 'index.html').read_bytes(), pages['index.html'])
        # With its markers back the same call patches the pages.
        (self.out / 'people.html').write_bytes(pages['people.html'])
        patched, unmarked = site_menu.patch_site(self.out, env, menu, ['index.html', 'people.html'])
        self.assertEqual(unmarked, [])
        self.assertGreater(patched, 0)
        self.assertIn(b'records-differ.html', (self.out / 'people.html').read_bytes())


class TestChangedBuildMenuWithPhotos(TestChangedBuildMenu):
    """With photos: a photo page or gallery a quick build kept gets the new
    menu patched in too (a patched menu item no longer rebuilds them all)."""

    photos = True

    def test_kept_photo_pages_and_galleries_get_the_new_menu(self) -> None:
        self.make_it_differ()
        result = self.changed_build()
        self.assertEqual(self.pending(), [])
        shown = {rel: data for rel, data in site_files(self.out).items()
                 if rel.startswith(('photos/', 'galleries/')) and rel.endswith('.html')}
        self.assertTrue(shown, 'the example archive has photo pages here')
        self.assertTrue(all(b'records-differ.html' in d for d in shown.values()),
                        [r for r, d in shown.items() if b'records-differ.html' not in d])
        self.assert_matches_full()
        self.assertTrue(any('The menu changed, and the new menu was put on ' in n
                            for n in result['notes']), result['notes'])


class TestChangedBuildMenuWithPhotosLinked(TestChangedBuildMenuWithPhotos):
    linked = True


CALEB = 'people/stubs/hartley__caleb_comstock_p-075114a0f8.md'
CENSUS_1850 ='sources/census/1850-census-easton-hartley-household_s-7k2m9q4w1e.md'


class TestChangedBuildPhotoPages(_ArchiveCase):
    """With photos: a quick build writes a photo page or gallery again only
    when something it shows changed, and still matches a full build."""

    photos = True

    def built_photo_pages(self, edit) -> tuple[dict, list[str], list[str]]:
        """Run `edit`, then a quick build (`assert_rewrites_only_what_changes`):
        (the result, the photo groups whose pages were built, the galleries
        built)."""
        photos, galleries = [], []
        real_photo, real_gallery = site._SiteBuilder.build_photo_page, site._SiteBuilder.build_gallery_page

        def photo(builder, key):
            photos.append(key)
            return real_photo(builder, key)

        def gallery(builder, gid):
            galleries.append(gid)
            return real_gallery(builder, gid)
        quick = self.changed_build

        def counted() -> dict:
            with unittest.mock.patch.object(site._SiteBuilder, 'build_photo_page', photo), \
                    unittest.mock.patch.object(site._SiteBuilder, 'build_gallery_page', gallery):
                return quick()
        self.changed_build = counted
        try:
            result = self.assert_rewrites_only_what_changes(edit)
        finally:
            del self.changed_build
        return result, sorted(photos), sorted(galleries)

    @reads_the_start_only
    def test_the_start_has_photo_pages_and_galleries(self) -> None:
        names = site_files(self.out)
        self.assertGreaterEqual(sum(1 for rel in names if rel.startswith('photos/')), 6)
        self.assertGreaterEqual(sum(1 for rel in names if rel.startswith('galleries/')), 5)

    def test_nothing_changed_writes_no_photo_page(self) -> None:
        """The catalog scanned again with nothing new in it changes the
        file's time only: no photo page or gallery is written, nothing waits
        for a full build, and the folder is not marked "not ready"."""
        _result, photos, galleries = self.built_photo_pages(lambda: None)
        self.assertEqual((photos, galleries), ([], []))
        self.assertEqual(self.pending(), [])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())

    def test_a_biography_edit_writes_no_photo_page(self) -> None:
        _result, photos, galleries = self.built_photo_pages(lambda: self.edit(
            THOMAS, 'He spent most of his adult life', 'He spent nearly all of his adult life'))
        self.assertEqual((photos, galleries), ([], []))

    def test_a_person_in_a_photo_renamed(self) -> None:
        """Caleb's new name is on his photo's page and in the galleries that
        hold it; a photo he is not in is left as it was."""
        _result, photos, galleries = self.built_photo_pages(lambda: self.edit(
            CALEB, 'name: Caleb Comstock Hartley', 'name: Caleb C. Hartley'))
        self.assertIn('STEM:photos:caleb-chastina-hartley', photos)
        self.assertNotIn('STEM:photos:frances-hartley-winter', photos)
        self.assertIn('all', galleries)

    def test_new_years_for_a_person_in_a_photo(self) -> None:
        """A death recorded for Caleb changes the years beside his name on
        his photo's page."""
        death = ('- value: Caleb C. Hartley died in 1870\n  id: c-zz44444401\n  type: death\n'
                 '  persons:\n    - "[[p-075114a0f8|Caleb Comstock Hartley]]"\n  date: 1870\n'
                 '  status: accepted\n  confidence: medium\n\n')
        _result, photos, _galleries = self.built_photo_pages(
            lambda: self.edit(CENSUS_1850, '```yaml\n', '```yaml\n' + death))
        self.assertIn('STEM:photos:caleb-chastina-hartley', photos)
        self.assertNotIn('STEM:photos:frances-hartley-winter', photos)

    def test_a_photo_put_into_a_biography(self) -> None:
        """Frances's winter photo now shows in Thomas's life story: its page
        says so ("Where this photo appears"), and so do the galleries."""
        _result, photos, _galleries = self.built_photo_pages(lambda: self.edit(
            THOMAS, '## Stories', '![[frances-hartley-winter.jpg|Frances in the snow]]\n\n## Stories'))
        self.assertIn('STEM:photos:frances-hartley-winter', photos)
        self.assertNotIn('STEM:photos:clara-frost-portrait', photos)

    def test_a_photo_page_kept_through_two_quick_builds(self) -> None:
        """A page read back by one quick build is still right after the next."""
        self.built_photo_pages(lambda: self.edit(
            THOMAS, 'He spent most of his adult life', 'He spent nearly all of his adult life'))
        self.built_photo_pages(lambda: self.edit(
            CALEB, 'name: Caleb Comstock Hartley', 'name: Caleb C. Hartley'))

    def test_a_photo_that_gets_its_page_when_somebody_is_added(self) -> None:
        """The garden picture is in James's life story, and names somebody
        with no record yet, so it has no page. Their record is what gives it
        one: James's picture opens it then, with no full build."""
        self.extra_keywords = {'calvin-hartley-garden.jpg': [
            'PUBLISH: Family Site', 'RELATED: p-zz00000001']}
        self.edit(JAMES, '## Stories\n', '![[calvin-hartley-garden.jpg|The garden]]\n\n## Stories\n')
        self.changed_build()
        self.full_build()
        self.write('people/stubs/bradford__nora_p-zz00000001.md',
                   '---\nid: p-zz00000001\nname: Nora Bradford\nliving: false\ntier: stub\n---\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertIn('p:p-2b3c4d5e6f', result['rebuilt'])
        self.assert_matches_full()
        self.assertEqual([e for e in self.pending() if e[1] == 'links'], [])

    def test_a_place_in_a_photo_renamed(self) -> None:
        """Fairview renamed: the photo pop-ups on Caleb's and Chastina's pages
        name the new place, as a full build does (the test compares)."""
        _result, photos, _galleries = self.built_photo_pages(lambda: self.edit(
            'places/places.yaml', '- id: l-7c1a9f4e22\n  name: Fairview\n',
            '- id: l-7c1a9f4e22\n  name: Fair View\n'))
        self.assertIn('STEM:photos:caleb-chastina-hartley', photos)

    def test_a_rescan_while_the_build_starts_is_seen_by_the_next(self) -> None:
        """The photos are scanned again, with a new caption, just after a quick
        build has planned: the next quick build sees the change, so the
        caption never stays old with nothing waiting."""
        caption = {'frances-hartley-winter.jpg': 'Frances in the deep snow'}
        real = site_changes.plan_changed_build

        def plan_then_rescan(*args, **kwargs):
            # The build has the catalog open, so the rescan writes into it, as
            # `fha photoindex` does.
            import sqlite3
            found = real(*args, **kwargs)
            path = self.root / '.cache' / 'photos.sqlite'
            conn = sqlite3.connect(str(path))
            conn.execute('UPDATE photos SET caption = ? WHERE path = ?',
                         ('Frances in the deep snow', 'photos/frances-hartley-winter.jpg'))
            conn.commit()
            conn.close()
            when = time.time() + 20_000
            os.utime(path, (when, when))
            return found
        # A quick build that runs (nothing changed, so it would otherwise stop
        # at once, `site_noop`, and never plan); the next one checks itself.
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        write_photo_catalog(self.root)
        with unittest.mock.patch.object(site_changes, 'plan_changed_build', plan_then_rescan):
            result = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True,
                            early_exit=False)
        self.assertEqual(result['status'], 'ok', result['messages'])
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertFalse(result.get('up_to_date'), 'the catalog changed while the last build ran')
        self.assertEqual(result['status'], 'ok', result['messages'])
        shown = any(b'Frances in the deep snow' in data
                    for rel, data in site_files(self.out).items() if rel.startswith('photos/'))
        self.assertTrue(shown or ('*', 'privacy') in self.pending(), self.pending())
        self.captions = caption
        self.full_build()
        self.assertTrue(any(b'Frances in the deep snow' in data
                            for rel, data in site_files(self.out).items()
                            if rel.startswith('photos/')))
        self.assert_matches_full()

    def assert_scan_leaves_nothing_waiting(self) -> dict:
        """A quick build after a new photo scan builds some pages, not all of
        them, equals a full build, and the folder can be shared as it is."""
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual(self.pending(), [])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assert_matches_full()
        return result

    def test_a_photo_marked_for_the_family_and_unmarked(self) -> None:
        """He marks the garden picture for the family site, then thinks better
        of it: each time one quick build does it, and nothing waits."""
        garden = 'photos/calvin-hartley-garden.jpg'
        start = site_files(self.out)
        self.extra_keywords = {'calvin-hartley-garden.jpg': [
            'PUBLISH: Family Site', 'RELATED: p-2b3c4d5e6f']}
        _touch_later(self.root / garden)
        result = self.assert_scan_leaves_nothing_waiting()
        self.assertIn('p:p-2b3c4d5e6f', result['rebuilt'])
        self.assertTrue(set(site_files(self.out)) - set(start))
        self.extra_keywords = None
        _touch_later(self.root / garden)
        result = self.assert_scan_leaves_nothing_waiting()
        self.assertIn('p:p-2b3c4d5e6f', result['rebuilt'])

    def test_a_living_person_named_in_a_photo(self) -> None:
        """A living cousin's face is named in a picture the family site shows:
        the picture is off every page in the same build."""
        self.write('people/stubs/bradford__nora_p-zz00000001.md',
                   '---\nid: p-zz00000001\nname: Nora Bradford\nliving: true\ntier: stub\n---\n')
        self.changed_build()
        self.full_build()
        self.extra_keywords = {'caleb-chastina-hartley.jpg': ['p-zz00000001']}
        _touch_later(self.root / 'photos' / 'caleb-chastina-hartley.jpg')
        self.assert_scan_leaves_nothing_waiting()

    def test_a_held_scan_comes_back_when_the_wrong_name_is_taken_off(self) -> None:
        """A record's scan was marked for a living cousin by mistake, so it
        was kept off the record's page and off the small pictures beside the
        record on Arthur's page and the town's. The mark taken off, all of
        them show it again. Nothing else in the catalog ties the photo to
        any of them."""
        shutil.copy(self.root / 'photos' / 'bradford-home-1954.jpg', self.root / 'photos' / 'farm.jpg')
        self.write('sources/photos/farm_s-zz55555555.md',
                   '---\nid: s-zz55555555\ntitle: The farm, 1954\nsource_type: photo\n'
                   'source_class: original\ncitation: A photo (fictional).\n'
                   'people:\n  - "[[p-scy53nxt2z|Arthur Penrose]]"\nfiles:\n  - file: photos/farm.jpg\n---\n\n'
                   '## Claims\n```yaml\n- value: Arthur Penrose lived in Fairview\n  id: c-zz55555501\n'
                   '  type: residence\n  persons: ["[[p-scy53nxt2z|Arthur Penrose]]"]\n  date: 1954\n'
                   '  place: l-7c1a9f4e22\n  status: accepted\n  reviewed: 2026-06-14\n'
                   '  confidence: high\n```\n')
        self.extra_files = {'photos/farm.jpg': ['RELATED: p-c3erm9dtf3']}
        self.changed_build()
        self.full_build()
        self.extra_files = {'photos/farm.jpg': []}
        _touch_later(self.root / 'photos' / 'farm.jpg')
        result = self.changed_build()
        self.assert_targeted(result)
        for page in ('s:s-zz55555555', 'p:p-scy53nxt2z', 'l:l-7c1a9f4e22'):
            self.assertIn(page, result['rebuilt'])
        self.assert_matches_full()

    def test_a_scan_that_cannot_be_compared_waits_with_every_page(self) -> None:
        """The last build's record does not say what the scan said of each
        photo (an older one): every photo page and gallery is written again,
        and the folder waits for the full build."""
        self.extra_keywords = {'calvin-hartley-garden.jpg': ['PUBLISH: Family Site']}
        with unittest.mock.patch.object(site_shared, 'photo_facts', return_value=None):
            result = self.changed_build()
        self.assert_targeted(result)
        self.assertIn(('*', 'privacy'), self.pending())
        self.assertTrue((self.out / site_changes.NOT_READY_FILE).is_file())
        self.full_build()
        self.assert_matches_full()

    def test_a_person_in_a_photo_marked_living(self) -> None:
        """Caleb marked living: his photo is taken off at once or waits, as for
        every page; every photo page and gallery is written again."""
        self.edit(CALEB, 'living: false', 'living: true')
        result = self.changed_build()
        self.assert_privacy_waiting(result, 'p-075114a0f8', exact_for=['p-075114a0f8'])

        def photo_files_naming_him() -> list[str]:
            return [rel for rel, data in site_files(self.out).items()
                    if rel.startswith(('photos/', 'galleries/', 'data/gallery-'))
                    and b'Caleb Comstock Hartley' in data]
        # Already off every photo page and gallery, before the full build.
        self.assertEqual(photo_files_naming_him(), [])
        self.full_build()
        self.assertEqual(photo_files_naming_him(), [])


class TestSharedPagesCards(unittest.TestCase):
    """What a photo page or gallery shows of a record that cannot be worked
    out counts as changed every time, so the page never stays as it was."""

    def test_a_card_that_cannot_be_worked_out_writes_the_page_again(self) -> None:
        import types
        plan = types.SimpleNamespace(
            resume=False, all_shared=False, outside_changed=set(),
            shared={'global': 'g', 'cards': {'p-0000000001': '?'}},
            units={'ph:a': {'local': 'L', 'refs': ['p-0000000001']}})
        shared = site_shared.SharedPages(object(), plan)
        with unittest.mock.patch.object(site_shared, 'card', side_effect=RuntimeError):
            self.assertTrue(shared.needed('ph:a', 'L'))


class TestChangedBuildPhotoPagesLinked(TestChangedBuildPhotoPages):
    """The same on the owner's preview, which has a page for every photo."""

    linked = True

    # Skipped before setUp, which would copy a whole start for nothing.
    @unittest.skip('the preview shows every photo, marked or not')
    def test_a_scan_that_cannot_be_compared_waits_with_every_page(self) -> None:
        pass

    @unittest.skip('the preview shows living people')
    def test_a_person_in_a_photo_marked_living(self) -> None:
        pass


class TestChangedBuildStalePhotoCatalog(_ArchiveCase):
    """One edit and `fha index` leave the photo catalog out of date. The
    quick build after that keeps the family's photo pages as the last build
    made them, with no second pass over every page, and says so once; the
    next quick build after `fha photoindex` brings them up to date."""

    photos = True

    def photo_section(self) -> dict[str, bytes]:
        return {rel: data for rel, data in site_files(self.out).items()
                if rel.startswith(('photos/', 'galleries/', 'data/gallery-'))
                or rel == 'photos.html'}

    def stale_quick_build(self, edit=None) -> dict:
        """An edit (a biography line by default) caught up by `fha index`,
        with no `fha photoindex` after, then a quick build."""
        if edit is None:
            self.edit(THOMAS, 'He spent most of his adult life',
                      'He spent nearly all of his adult life')
        else:
            edit()
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        catalog = self.root / '.cache' / 'photos.sqlite'
        when = time.time() - 10_000
        os.utime(catalog, (when, when))
        self.assertEqual(_lib.photoindex_status(self.root, _lib.load_fha_yaml(self.root))[0],
                         'stale')
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return result

    def held(self, result: dict) -> bool:
        return any('left as the last build made them' in m for m in result['messages'])

    def test_photo_pages_kept_with_no_second_pass(self) -> None:
        before = self.photo_section()
        self.assertTrue(any(rel.startswith('photos/') for rel in before))
        result = self.stale_quick_build()
        self.assert_targeted(result)
        self.assertNotIn('a page many pages link to went', str(result.get('notes')))
        self.assertEqual(self.photo_section(), before)
        said = [m for m in result['messages'] if 'left as the last build made them' in m]
        self.assertEqual(len(said), 1, result['messages'])
        self.assertIn('`fha photoindex`', said[0])
        self.assertFalse([m for m in result['messages'] if 'without its photo section' in m])
        # The menu keeps Photos, on the pages rebuilt too.
        self.assertIn(b'photos.html', site_files(self.out)['index.html'])
        # Every picture a kept photo page shows is still there.
        for rel, data in before.items():
            if rel.endswith('.html'):
                page_dir = (self.out / rel).parent
                for src in re.findall(rb'src="([^"#?:]+)"', data):
                    self.assertTrue((page_dir / src.decode('utf-8')).is_file(), (rel, src))

    def test_photoindex_then_quick_build_brings_them_up_to_date(self) -> None:
        self.stale_quick_build()
        built = []
        real = site._SiteBuilder.build_photo_page

        def photo(builder, key):
            built.append(key)
            return real(builder, key)
        with unittest.mock.patch.object(site._SiteBuilder, 'build_photo_page', photo):
            result = self.changed_build()
        self.assert_targeted(result)
        self.assertTrue(built, 'every photo page is written again from the catalog')
        self.assertFalse(self.held(result))
        self.assert_matches_full()

    def test_two_stale_quick_builds_then_photoindex(self) -> None:
        self.stale_quick_build()
        before = self.photo_section()
        result = self.stale_quick_build(lambda: self.edit(
            THOMAS, 'He spent nearly all of his adult life', 'He spent almost all of his adult life'))
        self.assert_targeted(result)
        self.assertTrue(self.held(result))
        self.assertEqual(self.photo_section(), before)
        self.assert_targeted(self.changed_build())
        self.assert_matches_full()

    def test_a_privacy_change_is_never_held(self) -> None:
        """Caleb marked living while the catalog is out of date: his photo
        does not stay on the shared site from the last build."""
        result = self.stale_quick_build(lambda: self.edit(CALEB, 'living: false', 'living: true'))
        self.assertFalse(self.held(result))
        self.assertEqual([rel for rel, data in self.photo_section().items()
                          if b'Caleb Comstock Hartley' in data], [])

    def test_a_changed_photo_file_is_never_held(self) -> None:
        """A photo file changed since the last build (a mark taken off it, a
        face named on it, the file replaced) may change what the shared site
        may show of it, which only a scan can tell: its page is not kept."""
        def touch_photo():
            path = self.root / 'photos' / 'frances-hartley-winter.jpg'
            with open(path, 'ab') as fh:
                fh.write(b'\0')
            _touch_later(path)
        result = self.stale_quick_build(touch_photo)
        self.assertFalse(self.held(result))

    def test_a_person_renamed_is_never_held(self) -> None:
        """A person's names decide which faces name a living person: a renamed
        person keeps no photo page from the last build."""
        result = self.stale_quick_build(lambda: self.edit(
            CALEB, 'name: Caleb Comstock Hartley', 'name: Caleb C. Hartley'))
        self.assertFalse(self.held(result))

    def test_a_name_variant_added_is_never_held(self) -> None:
        result = self.stale_quick_build(lambda: self.edit(
            THOMAS, 'name_variants: [T. E. Hartley]', 'name_variants: [T. E. Hartley, Ted Hartley]'))
        self.assertFalse(self.held(result))

    def test_a_person_removed_is_never_held(self) -> None:
        """Clara's record deleted: her gallery does not stay, linking a page
        that is gone."""
        self.assertIn('galleries/p-7g8h9jkamb.html', self.photo_section())
        result = self.stale_quick_build(
            lambda: (self.root / 'people/stubs/frost__clara_mabel_p-7g8h9jkamb.md').unlink())
        self.assertFalse(self.held(result))
        self.assertNotIn('galleries/p-7g8h9jkamb.html', self.photo_section())
        self.assertFalse((self.out / 'persons' / 'p-7g8h9jkamb.html').exists())


    def test_an_event_restricted_is_never_held(self) -> None:
        """The wedding, with a photo of its own, marked restricted: its
        gallery and its title on the photo pages do not stay from the last
        build."""
        write_photo_catalog(self.root, extra_keywords={
            'hartley-family-gathering.jpg': ['RELATED: e-5h4rq3mh5j']})
        self.full_build()
        gallery = 'galleries/e-5h4rq3mh5j.html'
        self.assertIn(gallery, self.photo_section())
        result = self.stale_quick_build(lambda: self.edit(
            'events/hartley-cole-wedding_e-5h4rq3mh5j.md', 'kind: wedding\n',
            'kind: wedding\nrestricted: true\n'))
        self.assertFalse(self.held(result))
        self.assertNotIn(gallery, self.photo_section())
        self.assertEqual([rel for rel, data in self.photo_section().items()
                          if b'Hartley-Cole wedding' in data], [])


    def test_a_place_removed_is_never_held(self) -> None:
        """Fairview taken out of the place registry: its gallery does not
        stay, linking a place page that is gone."""
        gallery = 'galleries/l-7c1a9f4e22.html'
        self.assertIn(gallery, self.photo_section())

        def remove_fairview():
            path = self.root / 'places' / 'places.yaml'
            text = path.read_text(encoding='utf-8')
            start = text.index('- id: l-7c1a9f4e22\n')
            end = text.index('- id: ', start + 1)
            path.write_text(text[:start] + text[end:], encoding='utf-8', newline='\n')
            _touch_later(path)
        result = self.stale_quick_build(remove_fairview)
        self.assertFalse(self.held(result))
        self.assertNotIn(gallery, self.photo_section())

    def test_a_place_renamed_is_never_held(self) -> None:
        """Fairview renamed: its gallery and the photo pages do not keep the
        old name."""
        result = self.stale_quick_build(lambda: self.edit(
            'places/places.yaml', '- id: l-7c1a9f4e22\n  name: Fairview\n',
            '- id: l-7c1a9f4e22\n  name: Fair View\n'))
        self.assertFalse(self.held(result))

    def test_a_source_retitled_is_never_held(self) -> None:
        """Thomas's portrait record retitled: the photo page that names its
        record does not stay with the old title."""
        text = (self.root / PORTRAIT).read_text(encoding='utf-8')
        title = re.search(r'^title: (.+)$', text, re.M).group(1)
        result = self.stale_quick_build(lambda: self.edit(
            PORTRAIT, f'title: {title}\n', f'title: {title} (retitled)\n'))
        self.assertFalse(self.held(result))

    def test_a_story_edited_is_never_held(self) -> None:
        """A family story changed: the photo pages that say where a photo
        appears do not stay as they were."""
        story = 'notes/narratives/how-the-hartleys-came-to-fairview.md'
        result = self.stale_quick_build(lambda: self.write(
            story, (self.root / story).read_text(encoding='utf-8') + '\nOne more line.\n'))
        self.assertFalse(self.held(result))


class TestPhotosLeftOutSaidAtTheStart(_ArchiveCase):
    """A full build on an out-of-date photo catalog says, before it writes a
    page, that it leaves out the photos and that `fha photoindex` first would
    keep them, so the owner need not wait out a long build to find out. It
    still builds, and still warns at the end."""

    photos = True

    def make_catalog_stale(self) -> None:
        self.edit(THOMAS, 'He spent most of his adult life', 'He spent nearly all of his adult life')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        catalog = self.root / '.cache' / 'photos.sqlite'
        when = time.time() - 10_000
        os.utime(catalog, (when, when))

    def build(self, **kwargs) -> tuple[dict, list[str], unittest.mock.MagicMock]:
        """A build that records, in order, what it announced and when it
        started writing pages."""
        said: list[str] = []
        real_run = site._SiteBuilder.run

        def run(builder, plan=None):
            said.append('<pages>')
            return real_run(builder, plan)
        status = unittest.mock.MagicMock()
        with unittest.mock.patch.object(site._SiteBuilder, 'run', run):
            result = _quiet(site.run_site, self.root, self.out, linked=self.linked,
                            announce=said.append, status=status, **kwargs)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return result, said, status

    def assert_said_first(self, said: list[str], status) -> None:
        told = [s for s in said if 'leaves out the photos' in s]
        self.assertEqual(len(told), 1, said)
        self.assertIn('`fha photoindex`', told[0])
        self.assertLess(said.index(told[0]), said.index('<pages>'), said)
        kinds = [c.args[0] for c in status.attention.call_args_list]
        self.assertIn(site.site_status.PHOTOS_LEFT_OUT, kinds)

    def test_a_full_build_says_so_before_any_page(self) -> None:
        self.make_catalog_stale()
        result, said, status = self.build()
        self.assert_said_first(said, status)
        # It still builds, and the warning at the end stays.
        self.assertTrue([m for m in result['messages'] if 'without its photo section' in m])
        self.assertFalse((self.out / 'photos.html').exists())

    def test_a_first_build_says_so_before_any_page(self) -> None:
        self.make_catalog_stale()
        shutil.rmtree(self.out)
        site_changes.forget_build(self.root, self.out)
        _result, said, status = self.build()
        self.assert_said_first(said, status)

    def test_a_quick_build_that_keeps_the_photos_says_nothing_at_the_start(self) -> None:
        self.make_catalog_stale()
        _result, said, status = self.build(changed=True)
        self.assertEqual([s for s in said if 'leaves out the photos' in s], [])
        self.assertNotIn(site.site_status.PHOTOS_LEFT_OUT,
                         [c.args[0] for c in status.attention.call_args_list])

    def test_a_current_catalog_says_nothing(self) -> None:
        _result, said, _status = self.build()
        self.assertEqual([s for s in said if 'leaves out the photos' in s], [])


class TestPhotosLeftOutAttention(unittest.TestCase):
    """The drawn view shows the build's own sentence for the photos, and a
    disk running out still comes first."""

    def reporter(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return site.site_status.StatusReporter(Path(tmp.name), view='none', ticker=False)

    def test_the_sentence_given_is_shown(self) -> None:
        rep = self.reporter()
        rep.attention(site.site_status.PHOTOS_LEFT_OUT, 'Run fha photoindex first.')
        self.assertEqual(rep.snapshot()['attention'],
                         {'kind': 'photos', 'text': 'Run fha photoindex first.'})

    def test_a_full_disk_comes_first(self) -> None:
        rep = self.reporter()
        rep.attention(site.site_status.PHOTOS_LEFT_OUT, 'Run fha photoindex first.')
        rep._check_disk = lambda now: setattr(rep, '_low_disk', True)
        self.assertEqual(rep.snapshot()['attention']['kind'], 'disk')

    def test_a_later_kind_does_not_keep_the_photo_sentence(self) -> None:
        rep = self.reporter()
        rep.attention(site.site_status.PHOTOS_LEFT_OUT, 'Run fha photoindex first.')
        rep.attention('helpers')
        self.assertIn('picture helpers', rep.snapshot()['attention']['text'])


class TestChangedBuildPhotoCatchUp(_ArchiveCase):
    """A build that left the photo section out (the catalog was out of date,
    as one edit and `fha index` make it), then `fha photoindex` and a plain
    quick build: the quick build puts the photos back on exactly the pages
    that need them, and the folder comes out equal to a full build, ready to
    share, with nothing waiting for one."""

    photos = True

    def stale_full_build(self, *, first: bool = False, edit=None) -> dict:
        """An edit caught up by `fha index`, no `fha photoindex`, then a full
        build (`first`: of a folder with no build record), which leaves the
        photo section out."""
        if edit is None:
            self.edit(THOMAS, 'He spent most of his adult life',
                      'He spent nearly all of his adult life')
        else:
            edit()
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        catalog = self.root / '.cache' / 'photos.sqlite'
        when = time.time() - 10_000
        os.utime(catalog, (when, when))
        if first:
            shutil.rmtree(self.out)
            site_changes.forget_build(self.root, self.out)
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assertTrue([m for m in result['messages'] if 'without its photo section' in m])
        self.assertFalse((self.out / 'photos.html').exists())
        return result

    def stale_quick_build(self, edit) -> dict:
        edit()
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        catalog = self.root / '.cache' / 'photos.sqlite'
        when = time.time() - 10_000
        os.utime(catalog, (when, when))
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return result

    def photoindex_then_quick_build(self, **catalog) -> dict:
        write_photo_catalog(self.root, **catalog)
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return result

    def assert_caught_up(self, result: dict) -> None:
        """Targeted, equal to a full build, no not-ready file, empty pending
        log, and the build said how many pages it put the photos back on."""
        self.assert_targeted(result)
        self.assertEqual(self.pending(), [])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        said = [n for n in result['notes'] if n.startswith('Put the photos back on ')]
        self.assertEqual(len(said), 1, result['notes'])
        self.assert_matches_full()

    def records(self) -> int:
        return sum(1 for rel in site_files(self.out)
                   if rel.startswith(('persons/', 'sources/', 'places/', 'events/'))
                   and rel.endswith('.html'))

    def test_a_full_build_then_photoindex(self) -> None:
        self.stale_full_build()
        result = self.photoindex_then_quick_build()
        self.assert_caught_up(result)
        # Only the pages the catalog reaches, not every record page.
        self.assertLess(len(result['rebuilt']), self.records())
        self.assertIn(b'photos.html', site_files(self.out)['index.html'])

    def test_a_first_build_then_photoindex(self) -> None:
        self.stale_full_build(first=True)
        self.assert_caught_up(self.photoindex_then_quick_build())

    def test_a_living_face_tag_added_before_photoindex(self) -> None:
        """A face on Thomas's studio portrait is tagged as Amy, who is living,
        and then the photos are catalogued: the scan leaves the record's
        page, which showed it on its own; the pages where the owner placed it
        as Thomas's portrait keep it, with the warning a full build gives
        (a picture placed by hand stays, SPEC §2). The preview, which shows
        living people, comes out as its full build makes it."""
        self.stale_full_build()
        if self.linked:
            self.assert_caught_up(self.photoindex_then_quick_build(
                extra_people={'thomas-hartley-portrait.jpg': [('p-c3erm9dtf3', 'face-tag')]}))
            return
        scan = b'51e9d809c939693f'   # the portrait's web copy

        def showing() -> list[str]:
            return sorted(rel for rel, data in site_files(self.out).items()
                          if rel.endswith('.html') and scan in data)
        shown = showing()
        self.assertIn('sources/s-a4pr5tpsmt.html', shown)
        # Thomas's own page, and a relative's whose family tree shows him.
        self.assertIn('persons/p-de957bcda1.html', shown)
        self.assertIn('persons/p-cd795c61e0.html', shown)
        result = self.photoindex_then_quick_build(
            extra_people={'thomas-hartley-portrait.jpg': [('p-c3erm9dtf3', 'face-tag')]})
        self.assert_targeted(result)
        now = showing()
        self.assertNotIn('sources/s-a4pr5tpsmt.html', now)
        self.assertIn('persons/p-de957bcda1.html', now)
        self.assertTrue([m for m in result['messages']
                         if 'thomas-hartley-portrait' in m and 'because you placed it there' in m],
                        result['messages'])
        said = [n for n in result['notes'] if n.startswith('Put the photos back on ')]
        self.assertEqual(len(said), 1, result['notes'])
        # The tag also changes the record's own privacy decision (it now
        # names a living person): that waits for a full build, as any privacy
        # change does, and the folder says it is not ready to share.
        self.assertEqual(self.pending(), [('s-a4pr5tpsmt', 'privacy')])
        self.assertTrue((self.out / site_changes.NOT_READY_FILE).exists())
        self.assert_matches_full()

    def test_a_face_cut_from_a_photo(self) -> None:
        """Chastina's only portrait is her face cut from the photo of her and
        Caleb, tagged after the last build: once the photos are catalogued it
        is on her page and on the rows of the records that name her. The
        preview cuts no faces, and comes out as its full build makes it."""
        self.stale_full_build()

        def showing() -> list[str]:
            return sorted(rel for rel, data in site_files(self.out).items()
                          if rel.endswith('.html') and rel.startswith(('persons/', 'sources/'))
                          and re.search(rb'faces/', data))
        self.assertEqual(showing(), [])
        result = self.photoindex_then_quick_build(extra_people={
            'caleb-chastina-hartley.jpg': [('p-d00c678c1a', 'face-tag')]})
        self.assert_caught_up(result)
        if self.linked:
            return
        now = showing()
        self.assertIn('persons/p-d00c678c1a.html', now)
        self.assertTrue([r for r in now if r.startswith('sources/')], now)

    def test_a_biography_embed_gains_its_photo_page_link(self) -> None:
        self.stale_full_build(edit=lambda: self.edit(
            THOMAS, '## Stories', '![[frances-hartley-winter.jpg|Frances in the snow]]\n\n## Stories'))
        page = 'persons/p-de957bcda1.html'
        self.assertNotIn(b'../photos/', site_files(self.out)[page])
        self.assert_caught_up(self.photoindex_then_quick_build())
        self.assertIn(b'../photos/', site_files(self.out)[page])

    def test_the_old_tags_warning_stops_after_the_catch_up(self) -> None:
        def unchecked(result: dict) -> list[str]:
            return [m for m in result['messages']
                    if 'so the photos published in this site were' in m]
        # The preview checks no picture against the tags, so never says it.
        first = self.stale_full_build()
        self.assertEqual(bool(unchecked(first)), not self.linked)
        # Still said while the catalog is out of date.
        again = self.stale_quick_build(lambda: self.edit(
            THOMAS, 'He spent nearly all of his adult life', 'He spent almost all of his adult life'))
        self.assertEqual(bool(unchecked(again)), not self.linked, again['messages'])
        result = self.photoindex_then_quick_build()
        self.assertEqual(unchecked(result), [])
        self.assert_caught_up(result)

    # A scan of the Castle family Bible's register: a record's picture,
    # nobody's portrait, on pages the photos otherwise leave alone.
    SCAN = 'documents/other/castle-family-bible-register_s-7xzcj5506r.jpg'
    SCAN_PAGE = 'sources/s-7xzcj5506r.html'
    BIBLE = 'sources/other/castle-family-bible-register_s-7xzcj5506r.md'
    AMY = 'p-c3erm9dtf3'   # living

    def attach_scan(self) -> None:
        shutil.copyfile(self.root / 'documents/census/1850-census-easton-hartley-household_s-7k2m9q4w1e'
                        / '1850-census-easton-hartley-household_s-7k2m9q4w1e.jpg', self.root / self.SCAN)
        self.edit(self.BIBLE, 'files:\n', f'files:\n  - file: {self.SCAN}\n')

    def scan_shown(self) -> list[str]:
        """The pages showing the scan: the family site shows a web copy of
        it, the preview the file itself."""
        mark = (self.SCAN.rsplit('/', 1)[-1].encode() if self.linked
                else b'../media/s-7xzcj5506r/')
        return sorted(rel for rel, data in site_files(self.out).items()
                      if rel.endswith('.html') and mark in data)

    def held_by_the_old_catalog(self, now: dict) -> None:
        """The old catalog marks the scan `RELATED:` to Amy, who is living,
        so the stale build holds it back; the new catalog (`now`, the files
        it lists) no longer does."""
        self.attach_scan()
        write_photo_catalog(self.root, extra_files={self.SCAN: [f'RELATED: {self.AMY}']})
        self.stale_full_build(edit=lambda: None)
        self.assertEqual(self.SCAN_PAGE in self.scan_shown(), self.linked)
        self.assert_caught_up(self.photoindex_then_quick_build(extra_files=now))
        self.assertIn(self.SCAN_PAGE, self.scan_shown())

    def test_a_picture_the_old_catalog_held_back_comes_back(self) -> None:
        self.held_by_the_old_catalog({self.SCAN: []})

    def test_a_picture_the_new_catalog_no_longer_lists_comes_back(self) -> None:
        self.held_by_the_old_catalog({})

    def test_a_mark_for_a_living_person_takes_a_published_scan_off(self) -> None:
        """The stale build published the scan; the new catalog marks it
        `RELATED:` to Amy, who is living. The scan leaves every page that
        showed it, and since no record's own decision changed, nothing waits
        for a full build. The preview shows it still, as its full build does."""
        self.stale_full_build(edit=self.attach_scan)
        self.assertIn(self.SCAN_PAGE, self.scan_shown())
        self.assert_caught_up(self.photoindex_then_quick_build(
            extra_files={self.SCAN: [f'RELATED: {self.AMY}']}))
        if not self.linked:
            self.assertEqual(self.scan_shown(), [])

    def test_a_picture_placed_by_an_old_path_found_by_its_name(self) -> None:
        """The family gathering photo moved to `photos/1937/`; Arthur's page
        places it by its old path. Without the catalog nothing finds it; the
        catalog finds it by its name, so the catch-up puts it on his page."""
        old = self.root / 'photos' / 'hartley-family-gathering.jpg'
        (self.root / 'photos' / '1937').mkdir()
        page = 'persons/p-scy53nxt2z.html'

        def move() -> None:
            old.rename(self.root / 'photos' / '1937' / old.name)
            self.edit(ARTHUR, '## Stories\n*(none yet)*',
                      '## Stories\n![[photos/hartley-family-gathering.jpg|The family together]]')
        self.stale_full_build(edit=move)
        before = site_files(self.out)[page]
        result = self.photoindex_then_quick_build(folders={'hartley-family-gathering.jpg': '1937'})
        self.assert_caught_up(result)
        self.assertIn('p:p-scy53nxt2z', result['rebuilt'])
        self.assertNotEqual(site_files(self.out)[page], before)

    def test_the_catalog_is_read_once_for_every_page(self) -> None:
        """Finding the pages to catch up reads the catalog once, never once
        a page: no photo is looked up by name for each page, even for a page
        that looked for one by file name and found none (Arthur's portrait
        is a file that is not there)."""
        self.stale_full_build(edit=lambda: self.edit(
            ARTHUR, 'living: false\n', 'living: false\nprofile_photo: arthur-penrose-1910.jpg\n'))
        looked_up = []
        real = site_changes.photos_back

        def counted(builder, units):
            with unittest.mock.patch.object(
                    site._SiteBuilder, '_resolve_photo_ref',
                    lambda self, ref: looked_up.append(ref)):
                return real(builder, units)
        with unittest.mock.patch.object(site_changes, 'photos_back', counted):
            result = self.photoindex_then_quick_build()
        self.assert_caught_up(result)
        self.assertEqual(looked_up, [])

    def test_alternated_with_the_kept_photo_section(self) -> None:
        # The start has its photo section: a quick build keeps it.
        held = self.stale_quick_build(lambda: self.edit(
            THOMAS, 'He spent most of his adult life', 'He spent nearly all of his adult life'))
        self.assertTrue([m for m in held['messages'] if 'left as the last build made them' in m])
        result = self.photoindex_then_quick_build()
        self.assert_targeted(result)
        self.assert_matches_full()
        # Then a full build without photos, caught up.
        self.stale_full_build(edit=lambda: self.edit(
            THOMAS, 'He spent nearly all of his adult life', 'He spent almost all of his adult life'))
        self.assert_caught_up(self.photoindex_then_quick_build())
        # Then kept again, and brought up to date again.
        held = self.stale_quick_build(lambda: self.edit(
            THOMAS, 'He spent almost all of his adult life', 'He spent all of his adult life'))
        self.assertTrue([m for m in held['messages'] if 'left as the last build made them' in m])
        result = self.photoindex_then_quick_build()
        self.assert_targeted(result)
        self.assertEqual(self.pending(), [])
        self.assert_matches_full()

    def test_a_page_without_menu_markers_still_builds_everything(self) -> None:
        self.stale_full_build()
        with unittest.mock.patch.object(site_menu, 'patch_site', return_value=(0, ['people.html'])):
            result = self.photoindex_then_quick_build()
        self.assert_full(result)
        self.assertEqual(self.pending(), [])
        self.assert_matches_full()

    def test_an_older_journal_is_read_as_before(self) -> None:
        """A build record from before the catch-up (no note of which pages
        were built without the catalog): the galleries and photo pages that
        came say whose pages to build again, so nothing waits."""
        self.stale_full_build()
        journal = site_changes.manifest_path(self.root, self.out)
        lines = []
        for text in journal.read_text(encoding='utf-8').splitlines():
            line = json.loads(text)
            if line.get('t') == 'unit':
                line['rec'].pop('no_catalog', None)
            lines.append(json.dumps(line, ensure_ascii=False))
        journal.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        site_noop.forget(self.root, self.out)
        result = self.photoindex_then_quick_build()
        self.assert_targeted(result)
        self.assertFalse([n for n in result['notes'] if n.startswith('Put the photos back on')])
        self.assertEqual([e for e in self.pending() if e[1] == 'links'], [])
        self.assert_matches_full()

    def test_a_catalog_that_cannot_be_read_is_read_as_before(self) -> None:
        self.stale_full_build()
        catalog = self.root / '.cache' / 'photos.sqlite'
        catalog.write_bytes(b'not a photo catalog')
        when = time.time() + 10_000
        os.utime(catalog, (when, when))
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assertFalse([n for n in result['notes'] if n.startswith('Put the photos back on')])
        self.assertFalse((self.out / 'photos.html').exists())


class TestChangedBuildPhotoCatchUpLinked(TestChangedBuildPhotoCatchUp):
    """The same on the owner's preview."""

    linked = True


class TestHeldPhotoMenu(unittest.TestCase):
    """A held photo section shows Photos in the menu only when the last
    build's menu had it: a site whose photo pages had no Photos page never
    gains a link to one."""

    def shown(self, held: bool, in_menu: bool, galleries: dict) -> bool:
        builder = site._SiteBuilder.__new__(site._SiteBuilder)
        builder._photos_held = held
        builder._held_photos_in_menu = in_menu
        builder._galleries = lambda: galleries
        return builder._photo_section_shown()

    def test_held_without_photos_in_the_last_menu(self) -> None:
        self.assertFalse(self.shown(True, False, {}))

    def test_held_with_photos_in_the_last_menu(self) -> None:
        self.assertTrue(self.shown(True, True, {}))

    def test_not_held(self) -> None:
        self.assertFalse(self.shown(False, False, {}))
        self.assertTrue(self.shown(False, False, {'all': {}}))


class TestChangedBuildStalePhotoCatalogLinked(TestChangedBuildStalePhotoCatalog):
    linked = True

    # Skipped before setUp, which would copy a whole start for nothing.
    @unittest.skip('the preview shows living people')
    def test_a_privacy_change_is_never_held(self) -> None:
        pass

    @unittest.skip('the preview shows restricted events')
    def test_an_event_restricted_is_never_held(self) -> None:
        pass


_STATUS = re.compile(r'^(  status: )(accepted|suggested|rejected)$', re.M)
_DATE = re.compile(r'^(  date: )(\d{4})', re.M)


class TestChangedBuildRandomEdits(_ArchiveCase):
    """Several ordinary edits at once (claims reviewed, dates and values
    changed, prose touched), from fixed seeds."""

    def _random_edit(self, rng: random.Random) -> str:
        sources = sorted(p for p in (self.root / 'sources').rglob('*.md'))
        path = rng.choice(sources)
        text = path.read_text(encoding='utf-8')
        kind = rng.choice(['status', 'date', 'prose'])
        if kind == 'status' and _STATUS.search(text):
            matches = list(_STATUS.finditer(text))
            m = rng.choice(matches)
            new = rng.choice([s for s in ('accepted', 'suggested', 'rejected') if s != m.group(2)])
            text = text[:m.start(2)] + new + text[m.end(2):]
        elif kind == 'date' and _DATE.search(text):
            m = rng.choice(list(_DATE.finditer(text)))
            year = int(m.group(2)) + rng.choice([-2, -1, 1, 2])
            text = text[:m.start(2)] + str(year) + text[m.end(2):]
        else:
            text = text.rstrip('\n') + f'\n\nChecked again ({rng.randint(1, 999)}).\n'
        path.write_text(text, encoding='utf-8', newline='\n')
        _touch_later(path)
        return f'{kind} {path.name}'

    def test_seeds(self) -> None:
        for seed in range(4):
            rng = random.Random(seed)
            done = [self._random_edit(rng) for _ in range(rng.randint(2, 4))]
            self.changed_build()
            want = full_build_files(site, self.root, self.out)
            lines = site_differences(site_files(self.out), want)
            self.assertEqual(lines, [], f'seed {seed}: {done}')


class TestChangedBuildRandomEditsWithPhotos(TestChangedBuildRandomEdits):
    """The same edits with the photo pages and galleries in the site."""

    photos = True


if __name__ == '__main__':
    unittest.main()
