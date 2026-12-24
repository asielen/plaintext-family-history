"""
test_site_quick_reach.py - a quick build reaches every page that shows
something standing in another record: its title, its name, its count of
facts, its place, a link by name.

The same changes are made three times, to the workbench's preview, to the
linked preview of `fha site --linked --changed` and to the family site of
`fha site --changed`, and each time the pages are held against a full build,
byte for byte (on the family site, but for the pages its log says wait).

The archive is example-archive with a small town nobody's parents have a
fact in: Milltown, where Ethel was born and a fair was held. The fair lists
a record about Edwin Pryor that says nothing of the town, and Caesar was
there.

Run:
    py -3.14 -m pytest tests/test_site_quick_reach.py -q
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import person as person_mod  # noqa: E402
from site_equivalence import full_build_files, site_files  # noqa: E402
from test_serve_quick import CAESAR, FAIRVIEW, SUSAN, THOMAS, _QuickCase, _quiet  # noqa: E402
from test_site_changed import _ArchiveCase, site, site_changes  # noqa: E402

EDWIN, NORA, ETHEL = 'p-pk4bz9swq7', 'p-wrpdnf9nhn', 'p-c4b26bb4bc'
PAUL = 'p-m000000003'         # no tie and no record joins him to anyone
MILLTOWN, MILL, EASTON = 'l-m000000001', 'l-m000000002', 'l-hs0wwyd15z'
FAIR, PROGRAMME, BIBLE, ACCOUNT = 'e-m000000001', 's-m000000001', 's-m000000002', 's-m000000003'
PLACES = 'places/places.yaml'


def _record(sid: str, title: str, about: str, claims: str) -> str:
    return (f'---\nid: {sid}\ntitle: {title}\nsource_type: other\nsource_date: 1890\n'
            f'people: [{about}]\ncreated: 2026-06-12\n---\n\n## Claims\n```yaml\n{claims}```\n')


def _fact(cid: str, kind: str, pid: str, value: str, more: str = '',
          status: str = 'accepted') -> str:
    return (f'- value: "{value}"\n  id: {cid}\n  type: {kind}\n  persons: [{pid}]\n  date: 1875\n'
            f'{more}  status: {status}\n  reviewed: 2026-06-12\n  confidence: high\n\n')


def _person_file(root: Path, pid: str) -> Path:
    return next(p for p in sorted((root / 'people').rglob(f'*_{pid}.md'))
                if f'\nid: {pid}\n' in p.read_text(encoding='utf-8'))


def _stub(pid: str, name: str) -> str:
    return (f'---\nid: {pid}\nname: {name}\nsex: M\nliving: false\ntier: stub\n---\n\n'
            f'# {name}\n')


def _add_milltown(root: Path) -> None:
    def write(rel: str, text: str) -> None:
        (root / rel).write_text(text, encoding='utf-8', newline='\n')
    places = (root / PLACES).read_text(encoding='utf-8')
    write(PLACES, places.rstrip('\n') + (
        f'\n- id: {MILLTOWN}\n  name: Milltown\n  kind: town\n'
        f'- id: {MILL}\n  name: Old Mill\n  kind: farm\n  within: {MILLTOWN}\n'
        f'  notes: "It was built by [[{EDWIN}]]."\n'))
    write(f'events/milltown-fair_{FAIR}.md', (
        f'---\nid: {FAIR}\ntitle: Milltown fair\nkind: reunion\ndate: 1890\nplace: {MILLTOWN}\n'
        f'subjects: none\npeople: [{CAESAR}]\nsources: [{PROGRAMME}]\ncreated: 2026-06-12\n---\n\n'
        '## Story\nA fair.\n'))
    write(f'sources/other/fair-programme_{PROGRAMME}.md', _record(
        PROGRAMME, 'Fair programme', EDWIN,
        _fact('c-m000000001', 'occupation', EDWIN, 'miller', status='suggested')))
    write(f'sources/other/account_{ACCOUNT}.md', _record(
        ACCOUNT, 'Account book', '',
        _fact('c-m000000004', 'occupation', '"[[Nora Pryor]]"', 'baker', f'  place: {FAIRVIEW}\n')))
    write(f'sources/other/family-bible_{BIBLE}.md', _record(
        BIBLE, 'Family Bible', ETHEL,
        _fact('c-m000000002', 'birth', ETHEL, 'born', f'  place: {MILLTOWN}\n')
        + _fact('c-m000000003', 'occupation', SUSAN, f'clerk for [[{EDWIN}]]')))
    write(f'people/stubs/frost__paul_{PAUL}.md', _stub(PAUL, 'Paul Frost') + (
        '\n## Biography\nHe knew [[Edwin Pryor]] and came from [[Easton]].\n\n'
        'He wrote it down [[c-m000000002]].\n'))


class _Changes:
    """The changes, whichever site they are made for. `now` builds quickly,
    compares with a full build and returns the pages."""

    def test_a_record_an_event_lists(self) -> None:
        record = f'sources/other/fair-programme_{PROGRAMME}.md'
        self.put(record, lambda t: t.replace('status: suggested', 'status: accepted'))
        self.now('a fact accepted on a record the fair lists')
        self.put(record, lambda t: t.replace('Fair programme', 'Handbill'))
        pages = self.now('that record retitled')
        for rel in (f'places/{MILLTOWN}.html', f'persons/{CAESAR}.html'):
            self.assertIn(b'Handbill', pages[rel])

    def test_a_place_renamed_then_removed(self) -> None:
        self.put(PLACES, lambda t: t.replace('name: Milltown', 'name: Harbury'))
        pages = self.now('renamed')
        self.assertIn(b'Harbury', pages[f'persons/{THOMAS}.html'])      # Ethel's birth
        self.assertIn(b'Harbury', pages[f'persons/{CAESAR}.html'])      # the fair
        self.put(PLACES, lambda t: t[:t.index(f'- id: {MILLTOWN}')])
        pages = self.now('removed')
        self.assertNotIn(MILLTOWN.encode(), pages[f'persons/{THOMAS}.html'])

    def test_a_name_that_a_second_record_takes_and_gives_up(self) -> None:
        def links(pages: dict, rid: str) -> bool:
            return f'{rid}.html">'.encode() in re.search(
                rb'He knew .*?</p>', pages[f'persons/{PAUL}.html'], re.S)[0]
        twin = 'people/stubs/pryor__edwin_p-m000000001.md'
        self.put(twin, lambda _t: _stub('p-m000000001', 'Edwin Pryor'))
        self.put(PLACES, lambda t: t.replace('name: Milltown', 'name: Easton'))
        pages = self.now('two of each')
        self.assertFalse(links(pages, EDWIN) or links(pages, EASTON))
        self.put(twin, lambda t: t.replace('Edwin Pryor', 'Edwin Frost'))
        self.put(PLACES, lambda t: t.replace(
            f'{MILLTOWN}\n  name: Easton', f'{MILLTOWN}\n  name: Milltown'))
        pages = self.now('one of each again')
        self.assertTrue(links(pages, EDWIN) and links(pages, EASTON))

    def test_a_fact_about_a_name_two_people_have(self) -> None:
        # Whose fact it is, nobody can say now, and its own file has not changed.
        self.put('people/stubs/pryor__nora_p-m000000002.md',
                 lambda _t: _stub('p-m000000002', 'Nora Pryor'))
        pages = self.now('two Noras')
        for rel in (f'sources/{ACCOUNT}.html', f'places/{FAIRVIEW}.html'):
            self.assertNotIn(f'{NORA}.html'.encode(), pages[rel], rel)

    def test_a_person_named_in_a_fact_and_in_a_place_note(self) -> None:
        _quiet(person_mod.run_rename, self.root, EDWIN, 'Edwin Frost')
        pages = self.now('renamed')
        for rel in (f'persons/{SUSAN}.html', f'places/{MILL}.html'):
            if rel in pages:      # the family site has no page for the mill
                self.assertIn(b'Edwin Frost', pages[rel], rel)

    def test_a_guest_renamed(self) -> None:
        _quiet(person_mod.run_rename, self.root, CAESAR, 'Dwight')
        self.assertIn(b'Dwight', self.now('renamed')[f'places/{MILLTOWN}.html'])

    def test_a_person_whose_record_someone_else_cites(self) -> None:
        _quiet(person_mod.run_rename, self.root, ETHEL, 'Hilda Webb')
        self.assertIn(b'About Hilda Webb', self.now('renamed')[f'persons/{PAUL}.html'])

    def test_an_empty_place_moved_out_of_its_town(self) -> None:
        # Nobody has a fact at the mill: only the town's own page lists it.
        self.put(PLACES, lambda t: t.replace(f'  within: {MILLTOWN}\n', ''))
        self.assertNotIn(MILL.encode(), self.now('moved out')[f'places/{MILLTOWN}.html'])

    def test_a_fact_cited_by_its_code(self) -> None:
        self.put(f'sources/other/family-bible_{BIBLE}.md',
                 lambda t: t.replace('title: Family Bible', 'title: Old Testament'))
        self.assertIn(b'Old Testament', self.now('retitled')[f'persons/{PAUL}.html'])

    def path_of(self, pid: str) -> str:
        return _person_file(self.root, pid).relative_to(self.root).as_posix()

    def put(self, rel: str, change) -> None:
        raise NotImplementedError

    def now(self, msg: str) -> dict[str, bytes]:
        raise NotImplementedError


class PreviewTests(_Changes, _QuickCase):

    def make_archive(self) -> None:
        super().make_archive()
        _add_milltown(self.root)

    def put(self, rel: str, change) -> None:
        if not (self.root / rel).exists():
            (self.root / rel).write_text('', encoding='utf-8')
        self.edit(rel, change)

    def now(self, msg: str) -> dict[str, bytes]:
        return self.changed(msg)

    def test_a_merged_person_linked_by_the_old_code(self) -> None:
        self.put(self.path_of(PAUL), lambda t: t.replace(
            '## Biography\n', f'## Biography\nHe hired [[{EDWIN}]].\n\n', 1))
        self.put(self.path_of(EDWIN), lambda t: t.replace(
            '\nliving:', f'\nmerged_into: {SUSAN}\nliving:', 1))
        self.now('merged')
        _quiet(person_mod.run_rename, self.root, SUSAN, 'Susan Frost')
        self.assertIn(b'Susan Frost', self.now('renamed')[f'persons/{PAUL}.html'])

    def test_a_renamed_place_draws_no_page_that_cannot_name_it(self) -> None:
        self.put(PLACES, lambda t: t.replace('name: Milltown', 'name: Harbury'))
        self.now('renamed')
        everyone = len(self.rows('SELECT id FROM persons'))
        self.assertLess(sum(rid.startswith('p-') for rid in self.drawn), everyone / 2)


class LinkedPreviewTests(_Changes, _ArchiveCase):
    linked = True

    def prepare_archive(self) -> None:
        _add_milltown(self.root)

    def put(self, rel: str, change) -> None:
        path = self.root / rel
        self.write(rel, change(path.read_text(encoding='utf-8') if path.exists() else ''))

    def now(self, msg: str) -> dict[str, bytes]:
        self.assert_targeted(self.changed_build())
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        got = site_files(self.out)
        waiting = {f'sources/{rid}.html' for rid, reason in self.pending() if reason == 'related'}
        got.pop(site_changes.NOT_READY_FILE, None)
        self.assertEqual([rel for rel in sorted(set(got) | set(want))
                          if got.get(rel) != want.get(rel) and rel not in waiting], [], msg)
        return want


class FamilySiteTests(LinkedPreviewTests):
    linked = False


if __name__ == '__main__':
    unittest.main()
