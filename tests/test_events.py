"""
test_events.py - reading event records (SPEC §15a, plan 20 step 3).

An owner who gathers Thomas Hartley's wedding into one record should find it
with `fha find`, see who was there, and hear from `fha lint` when the file is
missing what it needs or would print a living cousin's name on a shared site.
These tests cover the one shared reader (`_lib.read_event`), the index tables
it feeds, `fha find` and `--related` for an e-id, `fha id mint e`, and lint
W175-W181. Each builds a tiny archive in a temporary folder.
"""

from __future__ import annotations

import io
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import find  # noqa: E402
import index as index_mod  # noqa: E402
import lint  # noqa: E402
from _lib import (  # noqa: E402
    EVENT_UNREADABLE, ID_RE, INDEX_SCHEMA_VERSION, SUBJECTS_BAD, SUBJECTS_BLANK,
    SUBJECTS_LIST, SUBJECTS_NONE, TOKEN_RE, id_type_of, load_fha_yaml, mint_ids,
    read_event, read_events, record_path_manifest, resolve_event_links,
)

ADA, BEN, CARA, DAN, EVE = ('p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc',
                            'p-dddddddddd', 'p-eeeeeeeeee')
FAIRVIEW, KANSAS, EASTON = 'l-1111111111', 'l-2222222222', 'l-3333333333'
NOTICE, KEPT, RETIRED = 's-1111111111', 's-2222222222', 's-9999999999'
MARRIAGE = 'c-1111111111'
WEDDING = 'e-1111111111'

_PLACES = f"""\
- id: {FAIRVIEW}
  name: Fairview
  within: {KANSAS}
- id: {KANSAS}
  name: Kansas
- id: {EASTON}
  name: Easton
"""

_NOTICE = f"""\
---
id: {NOTICE}
aliases: [{NOTICE}]
title: Marriage notice
source_type: newspaper
---

## Claims
```yaml
- id: {MARRIAGE}
  type: marriage
  value: Ada Hartley married Ben Hartley
  persons: [{ADA}, {BEN}, {CARA}]
  roles: {{spouse: [{ADA}, {BEN}], witness: [{CARA}]}}
  date: 1871-02
  place: {FAIRVIEW}
  status: accepted
  reviewed: 2026-01-01
  information: primary
  evidence: direct
```
"""

_KEPT = f"""\
---
id: {KEPT}
aliases: [{KEPT}, {RETIRED}]
title: Family bible
source_type: note
---
"""


def _event_text(**over) -> str:
    """The wedding, with any frontmatter line replaced (None drops it)."""
    fields = {
        'id': WEDDING,
        'aliases': f'\n  - {WEDDING}',
        'title': 'Hartley wedding',
        'kind': 'wedding',
        'date': '1871-02',
        'place': f'"[[{KANSAS}|Kansas]]"',
        'subjects': f'\n  - "[[{ADA}|Ada Hartley]]"\n  - "[[{DAN}|Dan Old]]"',
        'people': f'\n  - "[[{ADA}|Ada Hartley]]"',
        'sources': f'\n  - "[[{RETIRED}|Old bible record]]"',
        'claims': f'\n  - "[[{MARRIAGE}]]"',
        'created': '2026-11-29',
    }
    story = over.pop('story', f'Ada married Ben in Fairview [[{NOTICE}]].')
    fields.update(over)
    lines = ['---'] + [f'{k}: {v}' for k, v in fields.items() if v is not None] + ['---', '']
    return ('\n'.join(lines) + '\n> **This event\'s record - yours to write.**\n\n'
            f'## Story\n{story}\n\n## Notes\nA working note.\n')


class _EventArchive(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._conns: list[sqlite3.Connection] = []
        self.root = Path(self._tmp.name)
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
        (self.root / 'people').mkdir()
        (self.root / 'places').mkdir()
        (self.root / 'places' / 'places.yaml').write_text(_PLACES, encoding='utf-8')
        (self.root / 'sources' / 'notes').mkdir(parents=True)
        (self.root / 'events').mkdir()
        self._person(ADA, 'Ada Hartley')
        self._person(BEN, 'Ben Hartley')
        self._person(CARA, 'Cara Hartley', living='unknown')
        self._person(DAN, 'Dan Old', extra=f'status: merged\nmerged_into: {BEN}\n')
        self._person(EVE, 'Eve Quiet', extra='restricted: by-request\n')
        (self.root / 'sources' / 'notes' / f'notice_{NOTICE}.md').write_text(_NOTICE, encoding='utf-8')
        (self.root / 'sources' / 'notes' / f'bible_{KEPT}.md').write_text(_KEPT, encoding='utf-8')
        self.event_path = self.root / 'events' / f'hartley-wedding_{WEDDING}.md'
        self.write_event()

    def tearDown(self) -> None:
        for conn in self._conns:
            conn.close()
        self._tmp.cleanup()

    def _person(self, pid: str, name: str, *, living: str = 'false', extra: str = '') -> None:
        first, last = name.lower().split()
        (self.root / 'people' / f'{last}__{first}_{pid}.md').write_text(
            f'---\nid: {pid}\nname: {name}\nliving: {living}\ntier: stub\n{extra}---\n\n'
            f'# {name}\n', encoding='utf-8')

    def write_event(self, text: str | None = None, path: Path | None = None) -> Path:
        path = path or self.event_path
        path.write_text(text if text is not None else _event_text(), encoding='utf-8')
        return path

    def codes(self, code: str) -> list:
        findings, _reg = lint._run_lint_core(self.root, load_fha_yaml(self.root))
        return [f for f in findings if f.code == code]

    def build(self) -> sqlite3.Connection:
        result = index_mod.build_index(self.root, load_fha_yaml(self.root))
        self.result = result
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        self._conns.append(conn)
        return conn


class EventIdTests(unittest.TestCase):
    """`e` joins the ID prefixes everywhere an ID is read (SPEC §10)."""

    def test_e_ids_parse_as_ids_and_links(self) -> None:
        self.assertEqual(id_type_of('e-5h4rq3mh5j'), 'E')
        self.assertTrue(ID_RE.fullmatch('E-5H4RQ3MH5J'))
        self.assertEqual(TOKEN_RE.search('see [[e-5h4rq3mh5j|the wedding]]').group(1),
                         'e-5h4rq3mh5j')

    def test_mint_event_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ids = mint_ids('e', 3, tmp)
        self.assertEqual(len(set(ids)), 3)
        self.assertTrue(all(id_type_of(i) == 'E' and i == i.lower() for i in ids))

    def test_id_cli_mints_e(self) -> None:
        import id as id_mod
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = id_mod._standalone_main(['--root', tmp, 'mint', 'e'])
        self.assertEqual(rc, 0)
        self.assertEqual(id_type_of(buf.getvalue().strip()), 'E')


class ReadEventTests(_EventArchive):
    def test_reads_fields_and_sections(self) -> None:
        ev = read_event(self.event_path)
        self.assertTrue(ev.readable)
        self.assertEqual((ev.id, ev.title, ev.kind, ev.date), (WEDDING, 'Hartley wedding',
                                                              'wedding', '1871-02'))
        self.assertEqual(ev.subjects_form, SUBJECTS_LIST)
        self.assertEqual(ev.subjects, [ADA, DAN])
        self.assertEqual(ev.claims, [MARRIAGE])
        self.assertEqual(ev.place, KANSAS)
        self.assertIn('yours to write', ev.purpose)
        self.assertEqual(ev.story, f'Ada married Ben in Fairview [[{NOTICE}]].')
        self.assertEqual(ev.notes, 'A working note.')

    def test_subjects_forms(self) -> None:
        cases = {'none': SUBJECTS_NONE, 'None': SUBJECTS_NONE, '': SUBJECTS_BLANK,
                 '[]': SUBJECTS_BLANK, 'everyone': SUBJECTS_BAD}
        for raw, form in cases.items():
            with self.subTest(raw=raw):
                self.write_event(_event_text(subjects=raw))
                self.assertEqual(read_event(self.event_path).subjects_form, form)
        self.write_event(_event_text(subjects=None))
        self.assertEqual(read_event(self.event_path).subjects_form, SUBJECTS_BLANK)

    def test_damaged_files_read_as_unreadable_not_a_crash(self) -> None:
        bad_yaml = '---\nid: e-1111111111\ntitle: [unclosed\n---\n\n## Story\nx\n'
        no_front = '# Just a heading\n\nNo frontmatter here.\n'
        for label, text in (('yaml', bad_yaml), ('nofront', no_front)):
            with self.subTest(label):
                self.write_event(text)
                ev = read_event(self.event_path)
                self.assertEqual(ev.state, EVENT_UNREADABLE)
                self.assertTrue(ev.reason)
        self.event_path.write_bytes('---\nid: e-1111111111\ntitle: Caf\xe9\n---\n'.encode('cp1252'))
        seen = []
        ev = read_event(self.event_path, on_decode_error=seen.append)
        self.assertEqual(ev.state, EVENT_UNREADABLE)
        self.assertEqual(seen, [self.event_path])

    def test_links_resolve_through_merges(self) -> None:
        ev = read_event(self.event_path)
        known = {ADA, BEN, CARA, DAN, EVE, NOTICE, KEPT, MARRIAGE, FAIRVIEW, KANSAS}
        links = resolve_event_links(ev, known, alias_map={RETIRED: KEPT},
                                    survivors={DAN: BEN})
        self.assertEqual(links.subjects, [ADA, BEN])      # Dan was merged into Ben
        self.assertEqual(links.sources, [KEPT])           # the retired id lives on in aliases:
        self.assertEqual(links.place, KANSAS)
        self.assertEqual(links.unresolved, [])

    def test_unknown_link_is_reported_unresolved(self) -> None:
        self.write_event(_event_text(people=f'\n  - "[[p-zzzzzzzzzz|Nobody]]"'))
        links = resolve_event_links(read_event(self.event_path), {ADA, DAN})
        self.assertIn(('people', 'p-zzzzzzzzzz'), links.unresolved)


class IndexEventTests(_EventArchive):
    def test_schema_version_bumped(self) -> None:
        # Events arrived in v17; any later bump keeps them.
        self.assertGreaterEqual(INDEX_SCHEMA_VERSION, 17)

    def test_event_rows_with_derived_people_and_sources(self) -> None:
        conn = self.build()
        row = conn.execute('SELECT * FROM events WHERE id = ?', (WEDDING,)).fetchone()
        self.assertEqual((row['title'], row['kind'], row['subjects'], row['place_id']),
                         ('Hartley wedding', 'wedding', 'list', KANSAS))
        self.assertEqual((row['date_min'], row['date_max']), ('1871-02-01', '1871-02-28'))
        people = {(r['person_id'], r['role'], r['derived']) for r in conn.execute(
            'SELECT person_id, role, derived FROM event_people WHERE event_id = ?', (WEDDING,))}
        self.assertEqual(people, {(ADA, 'subject', 0), (BEN, 'subject', 0),
                                  (CARA, 'attendee', 1)})
        sources = {(r['source_id'], r['derived']) for r in conn.execute(
            'SELECT source_id, derived FROM event_sources WHERE event_id = ?', (WEDDING,))}
        self.assertEqual(sources, {(KEPT, 0), (NOTICE, 1)})
        self.assertEqual([r[0] for r in conn.execute('SELECT claim_id FROM event_claims')],
                         [MARRIAGE])

    def test_index_never_writes_the_event_file(self) -> None:
        before = self.event_path.read_bytes()
        self.build()
        self.assertEqual(self.event_path.read_bytes(), before)

    def test_story_joins_text_search(self) -> None:
        conn = self.build()
        hits = conn.execute("SELECT path FROM notes_fts WHERE notes_fts MATCH 'Fairview'").fetchall()
        self.assertTrue(any('hartley-wedding' in r[0] for r in hits))

    def test_title_joins_text_search(self) -> None:
        # An owner who types the event's own title finds it, as he finds a
        # source by its title, even when the story never repeats it.
        self.write_event(_event_text(title='Midwinter gathering'))
        conn = self.build()
        hits = conn.execute(
            "SELECT path FROM notes_fts WHERE notes_fts MATCH '\"Midwinter gathering\"'").fetchall()
        self.assertTrue(any('hartley-wedding' in r[0] for r in hits))
        json_hits = find.search_json(self.root, load_fha_yaml(self.root), 'Midwinter gathering')
        self.assertTrue(any('hartley-wedding' in h['id'] for h in json_hits))

    def test_hyphenated_title_is_found(self) -> None:
        # "Hartley-Cole wedding" holds a hyphen, which full-text search
        # rejects as syntax; the owner still finds it, with and without
        # the index.
        self.write_event(_event_text(title="Hartley-Cole wedding", story="Jim's day."))
        cfg = load_fha_yaml(self.root)
        index_mod.build_index(self.root, cfg)   # no connection held open
        for q in ('Hartley-Cole wedding', "Jim's day"):
            with self.subTest(q):
                hits = find.search_json(self.root, cfg, q)
                self.assertTrue(any('hartley-wedding' in h['id'] for h in hits))
        (self.root / '.cache' / 'index.sqlite').unlink()
        buf = io.StringIO()
        with redirect_stdout(buf):
            find._find_text('Hartley-Cole wedding', self.root, cfg, None)
        self.assertIn('hartley-wedding', buf.getvalue())

    def test_unreadable_event_is_reported_and_left_out(self) -> None:
        self.write_event('---\nid: e-1111111111\ntitle: [unclosed\n---\n')
        conn = self.build()
        self.assertEqual(conn.execute('SELECT COUNT(*) FROM events').fetchone()[0], 0)
        self.assertEqual(self.result.exit_code, 1)
        self.assertIn('events/hartley-wedding_e-1111111111.md',
                      self.result.data['unreadable_records'])

    def test_events_folder_stales_the_index(self) -> None:
        self.assertIn(f'events/hartley-wedding_{WEDDING}.md', record_path_manifest(self.root))

    def test_upsert_matches_full_build(self) -> None:
        self.build()
        notice = self.root / 'sources' / 'notes' / f'notice_{NOTICE}.md'
        notice.write_text(_NOTICE.replace(f', {CARA}]', ']').replace(
            f', witness: [{CARA}]', ''), encoding='utf-8')
        self.assertEqual(index_mod.upsert_source(self.root, load_fha_yaml(self.root), NOTICE),
                         'indexed')
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        upserted = sorted(conn.execute('SELECT * FROM event_people').fetchall())
        conn.close()
        full = sorted(tuple(r) for r in self.build().execute('SELECT * FROM event_people'))
        self.assertEqual(upserted, full)
        self.assertNotIn(CARA, {r[1] for r in upserted})


class FindEventTests(_EventArchive):
    def _out(self, func, *args) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = func(*args)
        return rc, buf.getvalue()

    def test_find_event(self) -> None:
        self.build()
        rc, out = self._out(find.find_by_id, WEDDING, self.root, load_fha_yaml(self.root))
        self.assertEqual(rc, 0)
        self.assertIn('[Hartley wedding]', out)
        self.assertIn(f'Ada Hartley [{ADA}], Ben Hartley [{BEN}]', out)
        self.assertIn(f'Cara Hartley [{CARA}]  (named on a member claim)', out)
        self.assertIn(f'{NOTICE}  Marriage notice  (holds a member claim)', out)
        self.assertIn(MARRIAGE, out)

    def test_find_event_shows_a_subject_that_names_nobody(self) -> None:
        # One of three subjects resolves to no person: the owner must see that
        # name, since it keeps the whole event off a shared site.
        self.write_event(_event_text(
            subjects=f'\n  - "[[{ADA}|Ada Hartley]]"\n  - "[[Mary Nobody]]"'))
        self.build()
        rc, out = self._out(find.find_by_id, WEDDING, self.root, load_fha_yaml(self.root))
        self.assertEqual(rc, 0)
        self.assertIn(f'Ada Hartley [{ADA}]', out)
        self.assertIn('Mary Nobody', out)

    def test_find_related_event_lists_events_sharing_people(self) -> None:
        self.write_event(_event_text(id='e-2222222222', title='Ada birthday', kind='birthday',
                                     subjects=f'\n  - "[[{ADA}]]"', claims=None, aliases=None),
                         path=self.root / 'events' / 'ada-birthday_e-2222222222.md')
        self.build()
        rc, out = self._out(find._related_dispatch, WEDDING, None, self.root,
                            load_fha_yaml(self.root))
        self.assertEqual(rc, 0)
        self.assertIn("e-1111111111's neighborhood", out)
        self.assertIn('e-2222222222  Ada birthday', out)

    def test_json_bare_event_id(self) -> None:
        self.build()
        hits = find.search_json(self.root, load_fha_yaml(self.root), WEDDING)
        self.assertEqual([(h['id'], h['type']) for h in hits], [(WEDDING, 'event')])


class LintEventTests(_EventArchive):
    def test_clean_event_has_no_event_warnings(self) -> None:
        for code in ('W175', 'W176', 'W177', 'W178', 'W179', 'W180', 'W181'):
            with self.subTest(code):
                self.assertEqual(self.codes(code), [])

    def test_w175_missing_fields_and_blank_subjects(self) -> None:
        self.write_event(_event_text(kind=None, subjects=None))
        [finding] = self.codes('W175')
        self.assertIn('`kind:`', finding.message)
        self.assertIn('subjects:', finding.message)

    def test_w175_unreadable_file(self) -> None:
        self.write_event('---\nid: e-1111111111\ntitle: [unclosed\n---\n')
        [finding] = self.codes('W175')
        self.assertIn('cannot be read', finding.message)

    def test_w175_one_code_on_two_files(self) -> None:
        self.write_event(path=self.root / 'events' / f'copy_{WEDDING}.md')
        self.assertTrue(any('event files' in f.message for f in self.codes('W175')))

    def test_w176_unresolved_link(self) -> None:
        self.write_event(_event_text(subjects=f'\n  - "[[p-zzzzzzzzzz|Nobody]]"'))
        [finding] = self.codes('W176')
        self.assertIn('p-zzzzzzzzzz', finding.message)
        self.assertIn('counts as living', finding.message)

    def test_w176_place_written_as_a_registered_name(self) -> None:
        # `place: "[[Fairview]]"` names a registered place: `fha find` shows
        # it, so lint must not call it a link to nothing.
        self.write_event(_event_text(place='"[[Fairview]]"'))
        self.assertEqual(self.codes('W176'), [])

    def test_w177_claim_on_two_events(self) -> None:
        self.write_event(_event_text(id='e-2222222222', aliases=None),
                         path=self.root / 'events' / 'again_e-2222222222.md')
        [finding] = self.codes('W177')
        self.assertIn(MARRIAGE, finding.message)

    def test_w178_date_and_place_against_claims(self) -> None:
        self.write_event(_event_text(date='1875', place=f'"[[{EASTON}]]"'))
        messages = ' '.join(f.message for f in self.codes('W178'))
        self.assertIn('dated 1875', messages)
        self.assertIn(EASTON, messages)

    def test_w178_claim_place_written_as_a_name(self) -> None:
        notice = self.root / 'sources' / 'notes' / f'notice_{NOTICE}.md'
        notice.write_text(_NOTICE.replace(f'place: {FAIRVIEW}', 'place: "[[Fairview]]"'),
                          encoding='utf-8')
        self.write_event(_event_text(place=f'"[[{EASTON}]]"'))
        self.assertTrue(any(EASTON in f.message for f in self.codes('W178')))

    def test_w178_precision_aware(self) -> None:
        # A month inside a year range, and a place that contains the claim's place.
        self.write_event(_event_text(date='1870/1872', place=f'"[[{KANSAS}]]"'))
        self.assertEqual(self.codes('W178'), [])

    def test_w179_none_on_a_wedding(self) -> None:
        self.write_event(_event_text(subjects='none'))
        self.assertEqual(len(self.codes('W179')), 1)
        self.write_event(_event_text(subjects='none', kind='reunion'))
        self.assertEqual(self.codes('W179'), [])

    def test_w180_living_name_typed_unlinked(self) -> None:
        self.write_event(_event_text(
            people=f'\n  - "[[{ADA}]]"\n  - "[[{CARA}]]"',
            story=f'Cara Hartley read the vows [[{NOTICE}]].'))
        [finding] = self.codes('W180')
        self.assertIn('Cara Hartley (living)', finding.message)
        # Linked, or inside a private fence, the name is not typed out.
        self.write_event(_event_text(
            people=f'\n  - "[[{CARA}]]"',
            story=f'[[{CARA}|Cara Hartley]] read the vows. '
                  '<!-- private -->Cara Hartley wept.<!-- /private -->'))
        self.assertEqual(self.codes('W180'), [])

    def test_w181_story_links_by_request_person(self) -> None:
        self.write_event(_event_text(story=f'[[{EVE}|Eve]] sang [[{NOTICE}]].'))
        [finding] = self.codes('W181')
        self.assertIn('Eve Quiet', finding.message)
        self.assertIn('[Restricted Person]', finding.message)

    def test_w181_story_links_by_request_person_by_name(self) -> None:
        # A name link is a link (SPEC §18): `[[Eve Quiet]]` is shown as
        # [Restricted Person] like `[[p-…|Eve]]`, so lint warns the same.
        self.write_event(_event_text(story=f'[[Eve Quiet]] sang [[{NOTICE}]].'))
        [finding] = self.codes('W181')
        self.assertIn('Eve Quiet', finding.message)

    def test_story_name_link_resolves_to_story_people(self) -> None:
        self.write_event(_event_text(story='[[Eve Quiet]] sang; [[Some topic]] aside.'))
        links = resolve_event_links(read_event(self.event_path), {ADA, BEN, DAN, EVE},
                                    alias_map={'eve quiet': EVE})
        self.assertEqual(links.story_people, [EVE])
        # A name link to no record may be an Obsidian note, not a person.
        self.assertNotIn(('story', 'Some topic'), links.unresolved)

    def test_link_to_an_event_from_prose_is_not_an_orphan(self) -> None:
        bio = self.root / 'people' / f'hartley__ada_{ADA}.md'
        bio.write_text(bio.read_text(encoding='utf-8') + f'\nShe married [[{WEDDING}]].\n',
                       encoding='utf-8')
        self.assertEqual([f for f in self.codes('E004') if WEDDING in f.message], [])


class ExampleArchiveEventsTests(unittest.TestCase):
    """The four example events (two of them a reunion series) read cleanly and
    raise no event warning."""

    def test_example_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'archive'
            shutil.copytree(ROOT / 'example-archive', root,
                            ignore=shutil.ignore_patterns('generated', '.cache'))
            events = read_events(root)
            self.assertEqual(len(events), 4)
            self.assertTrue(all(e.readable for e in events))
            findings, _reg = lint._run_lint_core(root, load_fha_yaml(root))
            self.assertEqual([f for f in findings if f.code in (
                'W175', 'W176', 'W177', 'W178', 'W179', 'W180', 'W181')], [])


if __name__ == '__main__':
    unittest.main()
