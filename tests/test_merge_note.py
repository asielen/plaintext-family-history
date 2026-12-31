"""
test_merge_note.py - what a merge of two people moved, kept on the old record.

`fha confirm merge` repoints one person's claims, lists and ties to another.
Afterwards those records name only the survivor, so if the merge proves wrong
nothing in them says which claims were the other man's. The old record says it
now, in `merge_moved:` (SPEC §9). Covered here:

- the note alone is enough: `take_apart` below reads the note the way SPEC
  describes it, with no help from the tool that wrote it, and rebuilds every
  file the merge changed, byte for byte, from what is on disk afterwards. The
  fixture names people by ID and by name, in lists of every form, with
  comments, both men on one claim, entries folded together and names moved,
  in both link modes and both kinds of line ending;
- a person can read it: which claims were his, which named both men;
- the note is only a note: it is not a citation, a link to rewrite, a prose
  mention, a leftover of someone set aside later, or something the formatter
  rearranges;
- lint says nothing about a merge made before the note existed, and warns
  about a note a hand edit damaged (W140).

Synthetic archives and temp copies of example-archive only.

Run: py -3.14 -m pytest tests/test_merge_note.py -q
"""

from __future__ import annotations

import contextlib
import io
import itertools
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import confirm  # noqa: E402
import index  # noqa: E402
import lint  # noqa: E402
import normalize_links  # noqa: E402
import set_aside  # noqa: E402
from _lib import is_generated_file, load_fha_yaml, merge_note_problem  # noqa: E402

EXAMPLE = ROOT / 'example-archive'

THOMAS = 'p-aaaaaaaaaa'
THOS = 'p-bbbbbbbbbb'
NANCY = 'p-cccccccccc'
JOHN = 'p-dddddddddd'
STEMS = {
    THOMAS: 'hartley__thomas_edward_p-aaaaaaaaaa',
    THOS: 'hartley__thos_p-bbbbbbbbbb',
    NANCY: 'webb__nancy_p-cccccccccc',
    JOHN: 'reed__john_p-dddddddddd',
}
NOTES, CENSUS = 'family-notes_s-gggggggggg', '1880-census-lakeside_s-eeeeeeeeee'
CLAIM_HOMES = {'c-ff00000001': NOTES, 'c-ff00000002': CENSUS, 'c-ff00000004': NOTES}

FILES = {
    f'people/040 Thomas/{STEMS[THOMAS]}.md': '''---
id: p-aaaaaaaaaa
aliases: [p-aaaaaaaaaa, Thomas Edward Hartley, T. E. Hartley]
name: Thomas Edward Hartley
name_variants: [T. E. Hartley]
living: false
external_ids:
  wikitree: Hartley-1   # his page there
relationships:
  - to: "<<p-cccccccccc|Nancy Webb>>"
    type: spouse
    claims: ["<<c-ff00000001>>"]
created: 2026-01-01
tier: curated
---

# Thomas Edward Hartley

He farmed next to <<p-dddddddddd|John Reed>>.
''',
    f'people/stubs/{STEMS[THOS]}.md': '''---
id: p-bbbbbbbbbb
aliases:
  - p-bbbbbbbbbb
  - Thos. Hartley
  - Tommy
name: Thos. Hartley
name_at_birth: Thomas O'Hartley
name_variants:
  - "T.E.H."
  - {value: Tommy Hartley, restricted: true}
living: unknown
external_ids:
  wikitree: Hartley-2
  ancestry: "1234"
external_reviewed:
  wikitree: 2026-03-01
relationships:
  - to: "<<p-cccccccccc|Nancy Webb>>"
    type: spouse
    claims: ["<<c-ff00000002>>"]

  # John lived on the next farm
  - to: "<<p-dddddddddd|John Reed>>"
    type: friend
    claims: ["<<c-ff00000004>>"]
created: 2026-01-02
tier: stub

---

# Thos. Hartley

## Biography

<<p-bbbbbbbbbb|Thos.>> kept a shop before he farmed.
''',
    f'people/connections/{STEMS[NANCY]}.md': '''---
id: p-cccccccccc
aliases: [p-cccccccccc, Nancy Webb]
name: Nancy Webb
living: false
relationships:
  - to: "<<p-aaaaaaaaaa|Thomas Edward Hartley>>"
    type: spouse
    claims: ["<<c-ff00000001>>"]
  - to: "<<p-bbbbbbbbbb|Thos. Hartley>>"   # from the 1880 census
    type: spouse
    claims: ["<<c-ff00000002>>"]
created: 2026-01-01
tier: stub
---

# Nancy Webb

Nancy married <<p-bbbbbbbbbb|Thos. Hartley>>, or was it <<p-aaaaaaaaaa|Thomas>>?
''',
    f'people/connections/{STEMS[JOHN]}.md': '''---
id: p-dddddddddd
aliases: [p-dddddddddd, John Reed]
name: John Reed
living: false
relationships:
  - to: "<<p-bbbbbbbbbb|Thos. Hartley>>"
    type: friend
    claims: ["<<c-ff00000004>>"]
created: 2026-01-01
tier: stub
---

# John Reed

John lent a wagon to <<p-bbbbbbbbbb|Thos. Hartley>> in 1881.
''',
    'sources/census/1880-census-lakeside_s-eeeeeeeeee.md': '''---
id: s-eeeeeeeeee
aliases: [s-eeeeeeeeee]
title: 1880 census, Lakeside
source_type: census
people:
  - "<<p-cccccccccc|Nancy Webb>>"
  - "<<p-bbbbbbbbbb|Thos. Hartley>>"
  - "<<p-aaaaaaaaaa|Thomas Edward Hartley>>"
created: 2026-01-02
---

## Claims
```yaml
- value: Thos. Hartley was a farmer
  id: c-ff00000003
  type: occupation
  persons:
    - "[[p-bbbbbbbbbb|Thos. Hartley]]"
  status: accepted
  reviewed: 2026-01-03
  notes: the page also lists p-aaaaaaaaaa, two lines down

- value: A household of four in Lakeside
  id: c-ff00000005
  type: census
  persons:
    - "[[p-bbbbbbbbbb|Thos. Hartley]]"      # the head
    - "[[p-cccccccccc|Nancy Webb]]"
    - "[[p-aaaaaaaaaa|Thomas Edward Hartley]]"
  roles:
    head: p-bbbbbbbbbb
    household_member: [p-cccccccccc, p-aaaaaaaaaa]
  status: suggested

- value: Thos. Hartley and Nancy Webb are married
  id: c-ff00000002
  type: relationship
  subtype: marriage
  persons: ["[[p-bbbbbbbbbb|Thos. Hartley]]", "[[p-cccccccccc|Nancy Webb]]"]
  roles:
    spouse: [p-bbbbbbbbbb, p-cccccccccc]
  status: accepted
  reviewed: 2026-01-03
```

## Notes

The clerk wrote <<p-bbbbbbbbbb|Thos.>> twice.
''',
    'sources/other/family-notes_s-gggggggggg.md': '''---
id: s-gggggggggg
aliases: [s-gggggggggg]
title: Family notes
source_type: other
people: ["<<p-bbbbbbbbbb|Thos. Hartley>>"]
created: 2026-01-02
---

## Claims
```yaml
- value: Thomas and Nancy were married
  id: c-ff00000001
  type: relationship
  subtype: marriage
  persons: [p-aaaaaaaaaa, p-cccccccccc]
  status: accepted
  reviewed: 2026-01-03

- value: Tommy and John were friends
  id: c-ff00000004
  type: relationship
  subtype: friend
  persons: ["[[Tommy]]", p-dddddddddd]
  status: accepted
  reviewed: 2026-01-03

- value: One man or two, by the store ledger
  id: c-ff00000006
  type: note
  persons: [Thomas Edward Hartley, p-bbbbbbbbbb]
  status: disputed

- value: An ID in the old capitals, and no spaces
  id: C-FF00000007
  type: occupation
  persons: [P-BBBBBBBBBB,p-dddddddddd]   # not p-aaaaaaaaaa
  status: rejected

- persons: [p-bbbbbbbbbb]
  id: c-ff00000008
  value: Witness to a deed
  type: event
  roles:
    witness:
      - p-bbbbbbbbbb
      - p-dddddddddd
  status: superseded
```
''',
    'events/hartley-webb-wedding_e-hhhhhhhhhh.md': '''---
id: e-hhhhhhhhhh
title: Hartley and Webb wedding
kind: wedding
date: 1871
subjects: ["<<p-bbbbbbbbbb|Thos. Hartley>>", "<<p-cccccccccc|Nancy Webb>>"]
people:
  - "<<p-dddddddddd|John Reed>>"
  - "<<p-bbbbbbbbbb|Thos. Hartley>>"
created: 2026-01-02
---

## Story

<<p-bbbbbbbbbb|Thos.>> wore his father's coat.
''',
    'notes/narratives/the-lakeside-farm.md': '''---
title: The Lakeside farm
people:
  - "<<p-bbbbbbbbbb|Thos. Hartley>>"
created: 2026-01-02
---

# The Lakeside farm

<<p-bbbbbbbbbb|Thos. Hartley>> bought it in 1875.
''',
}


def build(root: Path, *, obsidian: bool = False, crlf: bool = False,
          margin: bool = False) -> Path:
    """The fixture archive. `<<p-…|Name>>` and `<<c-…>>` are links, written in
    the archive's own form. With `margin`, the dashes of the header's lists
    stand at the margin."""
    def link(m: re.Match) -> str:
        rid, name = m.groups()
        if name is None:
            return f'[[{CLAIM_HOMES[rid]}#Claims|{rid}]]' if obsidian else f'[[{rid}]]'
        return f'[[{STEMS[rid] if obsidian else rid}|{name}]]'

    root.mkdir(parents=True)
    (root / 'fha.yaml').write_text(
        'archive: merge-note-test\n' + ('links: obsidian\n' if obsidian else ''), encoding='utf-8')
    for rel, text in FILES.items():
        text = re.sub(r'<<([^|<>]+)(?:\|([^<>]+))?>>', link, text)
        if margin:
            _, head, body = text.split('---\n', 2)
            text = '---\n'.join(('', re.sub(r'(?m)^  (?=- |  \S|#)', '', head), body))
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((text.replace('\n', '\r\n') if crlf else text).encode('utf-8'))
    return root


def tree(root: Path) -> dict[str, bytes]:
    """Every file's bytes, without the caches and the generated views, which
    `fha index` and `fha views refresh` write again."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob('*'))
            if p.is_file() and '.cache' not in p.parts and not is_generated_file(p)}


def merge(root: Path, old: str = THOS, into: str = THOMAS, **kwargs):
    return confirm.run_confirm_merge(
        root, person_merged=old, into=into, reason='same man: the ledgers agree', **kwargs)


def older_note():
    """While this is on, a merge writes the note as it was before `lines:`."""
    real = confirm._merge_note_entry
    return mock.patch.object(confirm, '_merge_note_entry',
                             lambda *args, **_kw: real(*args, by_line=False))


def old_record(root: Path, old: str = THOS) -> Path:
    return next((root / 'people').rglob(f'MERGED-INTO-*_{old}.md'))


def header(path: Path) -> dict:
    text = path.read_text(encoding='utf-8')
    return yaml.safe_load(text.split('---\n', 2)[1])


# ── Reading the note, as SPEC §9 describes it ───────────────────────────────────

def _leaf_lines(node: yaml.Node) -> set[int]:
    """The lines that hold a value of `node`, counted from its own text."""
    if isinstance(node, yaml.ScalarNode):
        return set(range(node.start_mark.line, node.end_mark.line + 1))
    if isinstance(node, yaml.SequenceNode):
        return set().union(*map(_leaf_lines, node.value), set())
    return set().union(*(_leaf_lines(value) for _key, value in node.value), set())


def _values(node: yaml.Node) -> dict[str, yaml.Node]:
    return {key.value: value for key, value in node.value}


def _people_lines(lines: list[str], place: str) -> set[int]:
    """The lines naming people in one claim (its `persons:` and `roles:`) or in
    one header field, read from the YAML itself."""
    close = lines.index('---', 1)
    if not place.startswith('c-'):
        field = _values(yaml.compose('\n'.join(lines[1:close])))[place]
        return {1 + n for n in _leaf_lines(field)}
    start = lines.index('```yaml') + 1
    claims = yaml.compose('\n'.join(lines[start:lines.index('```', start)]))
    mine = next(_values(item) for item in claims.value
                if _values(item)['id'].value.lower() == place)
    return {start + n for key in ('persons', 'roles') if key in mine
            for n in _leaf_lines(mine[key])}


def unlisted_lines(record: Path, root: Path, before: dict[str, bytes]) -> list[str]:
    """What `lines` has wrong, by reading the files and not the tool: an entry
    whose words are not at its number, or a line that names the survivor in one
    of the claims and lists the merge moved, was not there before the merge,
    and is not listed."""
    meta = header(record)
    survivor_id, wrong = meta['merged_into'], []
    for entry in meta['merge_moved'][:-1]:
        then = before[entry['file']].decode().replace('\r\n', '\n').split('\n')
        now = (root / entry['file']).read_text(encoding='utf-8').split('\n')
        listed = {(x['in'], x['line']) for x in entry.get('lines', [])}
        wrong += [f'{entry["file"]}: {x}' for x in entry.get('lines', [])
                  if now[x['line'] - 1] != x['now'] or survivor_id not in x['now']]
        for place in entry.get('claims', []) + entry.get('fields', []):
            old = [then[i] for i in _people_lines(then, place)]
            wrong += [f'{entry["file"]}: line {i + 1} is not listed' for i in _people_lines(now, place)
                      if survivor_id in now[i] and now[i] not in old and (place, i + 1) not in listed]
    return wrong


def take_apart(record: Path, root: Path) -> dict[str, bytes]:
    """Each file the merge changed, as it was before it, from the files on disk
    and the old record's note: the path it had, and its bytes."""
    meta = header(record)
    old_id, survivor_id = meta['id'].lower(), meta['merged_into']
    own_path = meta['merge_moved'][-1]['file']
    # His record, not his research notes: they have the longer name.
    survivor_file = min((p for p in (root / 'people').rglob(f'*_{survivor_id}.md')
                         if not p.name.startswith('MERGED-INTO-')), key=lambda p: len(p.name))

    def swap(line: str) -> str:
        line = line.replace(survivor_file.stem, Path(own_path).stem)
        return re.sub(rf'(?<![0-9a-z-]){survivor_id}(?![0-9a-z])', old_id, line)

    out: dict[str, bytes] = {}
    for entry in meta['merge_moved']:
        raw = (record if entry['file'] == own_path else root / entry['file']).read_bytes().decode()
        lines = raw.replace('\r\n', '\n').split('\n')
        if entry['file'] == own_path:
            for field in ('status', 'merged_into', 'merge_reason', 'merged_date', 'merge_moved'):
                at = next(i for i, line in enumerate(lines) if line.startswith(f'{field}:'))
                del lines[at]
                while not lines[at].strip() or lines[at].startswith(' '):
                    del lines[at]
        swaps = set()
        for link in reversed(entry.get('links', [])):
            line = lines[link['line'] - 1]
            assert line.count(link['now']) == 1, (link, line)
            lines[link['line'] - 1] = line.replace(link['now'], link['was'])
        for place in entry.get('claims', []) + entry.get('fields', []):
            if place not in entry.get('named_both', []):
                swaps |= _people_lines(lines, place)
        lines = [swap(line) if i in swaps else line for i, line in enumerate(lines)]
        for change in reversed(entry.get('changed', [])):
            was = change['was'].split('\n') if 'was' in change else []
            now = change['now'].split('\n') if 'now' in change else []
            lines[change['line'] - 1:change['line'] - 1 + len(now)] = was
        text = '\n'.join(lines)
        out[entry['file']] = (text.replace('\n', '\r\n') if '\r\n' in raw else text).encode()
    return out


class _TempArchive(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix='fha-merge-note-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def assert_note_rebuilds(self, root: Path, before: dict[str, bytes], old: str) -> dict:
        """The files on disk plus the note give back exactly the files that
        were there before; returns the note's entries by file."""
        record = old_record(root, old)
        self.assertEqual(unlisted_lines(record, root, before), [])
        after = tree(root)
        rebuilt = take_apart(record, root)
        del after[record.relative_to(root).as_posix()]
        self.assertEqual({**after, **rebuilt}, before)
        entries = {e['file']: e for e in header(record)['merge_moved']}
        changed = {rel for rel, data in before.items() if after.get(rel) != data}
        self.assertEqual(set(entries), changed)      # every file it changed, and no other
        self.assertIsNone(merge_note_problem(header(record)['merge_moved']))
        return entries


class NoteRebuildsTheArchive(_TempArchive):
    """The state before the merge comes back from the note alone."""

    def test_every_form_in_both_link_modes_and_line_endings(self) -> None:
        for obsidian, crlf, margin in itertools.product((False, True), repeat=3):
            with self.subTest(obsidian=obsidian, crlf=crlf, margin=margin):
                root = build(self.tmp / f'{obsidian}-{crlf}-{margin}', obsidian=obsidian,
                             crlf=crlf, margin=margin)
                before = tree(root)
                result = merge(root)
                self.assertEqual(result['status'], 'ok', [m.text for m in result.messages])
                self.assert_note_rebuilds(root, before, THOS)

    def test_example_archive_people_in_both_link_modes(self) -> None:
        # Real records: a wife's record merged into her husband's (absurd, and
        # the hardest case: every household claim names both), and a daughter
        # merged into her sister.
        pairs = (('p-cd795c61e0', 'p-de957bcda1'), ('p-83e768cacb', 'p-c4b26bb4bc'))
        for obsidian in (False, True):
            root = self.tmp / f'example-{obsidian}'
            shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns(
                '.cache', 'generated', 'documents', 'photos'))
            if obsidian:
                config = root / 'fha.yaml'
                config.write_text(config.read_text(encoding='utf-8') + '\nlinks: obsidian\n',
                                  encoding='utf-8')
                normalize_links.run_normalize_links(root, load_fha_yaml(root), write=True)
            for old, into in pairs:
                with self.subTest(obsidian=obsidian, old=old):
                    before = tree(root)
                    result = merge(root, old, into)
                    self.assertEqual(result['status'], 'ok', [m.text for m in result.messages])
                    entries = self.assert_note_rebuilds(root, before, old)
                    self.assertGreater(len(entries), 3)

    def test_a_merge_after_a_merge_leaves_each_note_enough(self) -> None:
        # Thos. into Thomas, then Thomas into John: taken apart last first.
        root = build(self.tmp / 'chain')
        first = tree(root)
        merge(root)
        second = tree(root)
        merge(root, THOMAS, JOHN)
        self.assert_note_rebuilds(root, second, THOMAS)
        rebuilt = take_apart(old_record(root, THOMAS), root)
        old_record(root, THOMAS).unlink()
        for rel, data in rebuilt.items():
            (root / rel).write_bytes(data)
        self.assertEqual(tree(root), second)
        self.assert_note_rebuilds(root, first, THOS)


class NoteReadsLikeANote(_TempArchive):
    """A person opening the old record can see what was his."""

    def setUp(self) -> None:
        super().setUp()
        self.root = build(self.tmp / 'arc')
        merge(self.root)
        self.note = {e['file']: e for e in header(old_record(self.root))['merge_moved']}

    def test_the_claims_that_were_his_and_those_that_named_both(self) -> None:
        census = self.note['sources/census/1880-census-lakeside_s-eeeeeeeeee.md']
        self.assertEqual(census['claims'], ['c-ff00000003', 'c-ff00000005', 'c-ff00000002'])
        self.assertEqual(census['fields'], ['people'])
        self.assertEqual(census['named_both'], ['people', 'c-ff00000005'])
        # A claim that named only him needs no more than its ID. One that named
        # both keeps its lines: the ID alone cannot say who was the head.
        self.assertEqual({c['in'] for c in census['changed']}, {'people', 'c-ff00000005'})
        self.assertIn({'in': 'c-ff00000005', 'line': 30, 'was': '    head: p-bbbbbbbbbb',
                       'now': '    head: p-aaaaaaaaaa'}, census['changed'])

    def test_both_named_counts_a_man_written_by_name(self) -> None:
        notes = self.note['sources/other/family-notes_s-gggggggggg.md']
        self.assertEqual(notes['claims'],
                         ['c-ff00000004', 'c-ff00000006', 'c-ff00000007', 'c-ff00000008'])
        # 06 lists "Thomas Edward Hartley" by name; 07 has his ID in a comment.
        self.assertEqual(notes['named_both'], ['c-ff00000006', 'c-ff00000007'])
        # A name and an old spelling of an ID cannot be worked out again.
        self.assertEqual(
            [(c['in'], c['was']) for c in notes['changed']],
            [('c-ff00000004', '  persons: ["[[Tommy]]", p-dddddddddd]'),
             ('c-ff00000006', '  persons: [Thomas Edward Hartley, p-bbbbbbbbbb]'),
             ('c-ff00000007', '  persons: [P-BBBBBBBBBB,p-dddddddddd]   # not p-aaaaaaaaaa')])

    def test_ties_events_and_the_two_records_themselves(self) -> None:
        self.assertEqual(self.note[f'people/connections/{STEMS[JOHN]}.md'],
                         {'file': f'people/connections/{STEMS[JOHN]}.md',
                          'fields': ['relationships'],
                          'lines': [{'in': 'relationships', 'line': 7,
                                     'now': '  - to: "[[p-aaaaaaaaaa|Thos. Hartley]]"'}]})
        nancy = self.note[f'people/connections/{STEMS[NANCY]}.md']
        self.assertEqual(nancy['named_both'], ['relationships'])
        self.assertIn('from the 1880 census', yaml.safe_dump(nancy['changed']))
        self.assertEqual(self.note['events/hartley-webb-wedding_e-hhhhhhhhhh.md']['fields'],
                         ['subjects', 'people'])
        # The two records come last, the old one under the name it had.
        self.assertEqual(list(self.note)[-2:], [f'people/040 Thomas/{STEMS[THOMAS]}.md',
                                                f'people/stubs/{STEMS[THOS]}.md'])
        # A story and the family notes still name him by the old ID, which
        # leads to the survivor: the merge left them, so the note does too.
        self.assertNotIn('notes/narratives/the-lakeside-farm.md', self.note)

    def test_the_note_is_laid_out_for_a_reader(self) -> None:
        text = old_record(self.root).read_text(encoding='utf-8')
        note = text.split('merged_date:', 1)[1].split('\n', 1)[1]
        self.assertTrue(note.startswith(
            'merge_moved:  # what this merge changed, file by file, so it can be taken apart\n'
            '  - file: sources/census/1880-census-lakeside_s-eeeeeeeeee.md\n'
            '    claims: [c-ff00000003, c-ff00000005, c-ff00000002]\n'
            '    fields: [people]\n'
            '    named_both: [people, c-ff00000005]\n'
            '    lines:\n'
            '      - in: people\n'
            '        line: 8\n'
            '        now: \'  - "[[p-aaaaaaaaaa|Thos. Hartley]]"\'\n'), note[:600])
        # Lines that go together read as they did in the record.
        self.assertIn('            - to: "[[p-dddddddddd|John Reed]]"\n'
                      '              type: friend\n', note)

    def test_a_link_in_a_story_is_kept_and_not_the_paragraph(self) -> None:
        root = build(self.tmp / 'obsidian', obsidian=True)
        merge(root)
        note = {e['file']: e for e in header(old_record(root))['merge_moved']}
        story = note['notes/narratives/the-lakeside-farm.md']
        self.assertEqual(story, {'file': 'notes/narratives/the-lakeside-farm.md',
                                 'fields': ['people'],
                                 'lines': [{'in': 'people', 'line': 4, 'now':
                                            f'  - "[[{STEMS[THOMAS]}|Thos. Hartley]]"'}],
                                 'links': [{'line': 10,
                                            'was': f'[[{STEMS[THOS]}|Thos. Hartley]]',
                                            'now': f'[[{STEMS[THOMAS]}|Thos. Hartley]]'}]})
        # Nancy's line names both men. The link that was his is listed, the other is not.
        nancy = note[f'people/connections/{STEMS[NANCY]}.md']
        self.assertEqual([link['was'] for link in nancy['links']], [f'[[{STEMS[THOS]}|Thos. Hartley]]'])

    def test_every_kind_of_record_has_its_lines_and_links(self) -> None:
        root = build(self.tmp / 'obsidian', obsidian=True)
        merge(root)
        note = {e['file']: e for e in header(old_record(root))['merge_moved']}
        kinds = {file.split('/')[0]: set() for file in note}
        for file, entry in note.items():
            kinds[file.split('/')[0]] |= {x['in'][:2] for x in entry.get('lines', [])}
            kinds[file.split('/')[0]] |= {'link' for _x in entry.get('links', [])}
        self.assertEqual(kinds, {'sources': {'c-', 'pe', 'link'}, 'people': {'re', 'link'},
                                 'events': {'su', 'pe', 'link'}, 'notes': {'pe', 'link'}})

    def test_a_link_that_reads_like_another_goes_with_its_line(self) -> None:
        # Both men are "Thomas" in Nancy's story, so only the sentence says which was which.
        root = build(self.tmp / 'obsidian', obsidian=True)
        path = root / f'people/connections/{STEMS[NANCY]}.md'
        text = path.read_text(encoding='utf-8').replace('|Thos. Hartley]], or', '|Thomas]], or')
        path.write_text(text, encoding='utf-8', newline='\n')
        before = tree(root)
        merge(root)
        nancy = self.assert_note_rebuilds(root, before, THOS)[f'people/connections/{STEMS[NANCY]}.md']
        self.assertNotIn('links', nancy)
        self.assertTrue(nancy['changed'][-1]['was'].startswith('Nancy married [[hartley__thos_'))

    def test_two_ties_that_read_alike_are_told_apart(self) -> None:
        # A father and a son of one name: `- to:` alone does not say which tie was whose.
        root = build(self.tmp / 'arc2')
        path = root / f'people/connections/{STEMS[NANCY]}.md'
        text = path.read_text(encoding='utf-8')
        path.write_text(text.replace(
            '|Thos. Hartley]]"   # from the 1880 census\n    type: spouse',
            '|Thomas Edward Hartley]]"\n    type: child'), encoding='utf-8', newline='\n')
        before = tree(root)
        merge(root)
        nancy = self.assert_note_rebuilds(root, before, THOS)[f'people/connections/{STEMS[NANCY]}.md']
        self.assertEqual(nancy['changed'], [{
            'in': 'relationships', 'line': 10,
            'was': '  - to: "[[p-bbbbbbbbbb|Thomas Edward Hartley]]"\n    type: child',
            'now': '  - to: "[[p-aaaaaaaaaa|Thomas Edward Hartley]]"\n    type: child'}])


class NoteIsOnlyANote(_TempArchive):
    """The note quotes other records; nothing reads the quotes as the old
    record's own links, claims or citations."""

    def test_preview_says_it_and_writes_nothing(self) -> None:
        root = build(self.tmp / 'arc')
        before = tree(root)
        result = merge(root, dry_run=True)
        said = [m.text for m in result.messages]
        self.assertEqual([t for t in said if 'merge_moved' in t],
                         ['[dry-run] Would note every change above on the old record '
                          '(merge_moved:), so the merge can be taken apart if it proves wrong.'])
        self.assertEqual(tree(root), before)

    def test_index_counts_no_citation_from_it(self) -> None:
        root = build(self.tmp / 'arc')
        merge(root)
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(root, load_fha_yaml(root))
        with contextlib.closing(sqlite3.connect(root / '.cache' / 'index.sqlite')) as conn:
            cited = conn.execute(
                "SELECT token, line FROM citations WHERE path LIKE '%MERGED-INTO-%'").fetchall()
        # Only his own ID: in `aliases:`, and in his biography at the line
        # it has in the file.
        self.assertEqual({token for token, _line in cited}, {THOS})
        lines = old_record(root).read_text(encoding='utf-8').split('\n')
        self.assertTrue(lines[cited[-1][1] - 1].startswith('[[p-bbbbbbbbbb|Thos.]] kept'))

    def test_a_second_merge_counts_no_prose_mention_from_it(self) -> None:
        root = build(self.tmp / 'arc')
        merge(root)
        # Nancy is named all through Thos.'s note, and nowhere in prose.
        result = merge(root, NANCY, JOHN)
        self.assertEqual(result['prose_refs_remaining'], 0)

    def test_a_later_link_rewrite_leaves_it_as_written(self) -> None:
        root = build(self.tmp / 'arc', obsidian=True)
        merge(root)
        note = header(old_record(root))['merge_moved']
        self.assertIn(STEMS[NANCY], yaml.safe_dump(note))
        merge(root, NANCY, JOHN)
        self.assertEqual(header(old_record(root))['merge_moved'], note)
        self.assertEqual([f.message for f in _findings(root) if f.code == 'W161'], [])

    def test_setting_aside_someone_it_names_leaves_it_as_written(self) -> None:
        for obsidian in (False, True):
            with self.subTest(obsidian=obsidian):
                root = build(self.tmp / f'arc-{obsidian}', obsidian=obsidian)
                merge(root)
                with contextlib.redirect_stdout(io.StringIO()):
                    index.build_index(root, load_fha_yaml(root))
                record = old_record(root)
                before = record.read_bytes()
                self.assertIn(JOHN, yaml.safe_dump(header(record)['merge_moved']))
                quiet = [f.code for f in _findings(root) if Path(f.path) == record]
                result = set_aside.run_set_aside(
                    root, load_fha_yaml(root), [JOHN], reason='of another family', apply=True)
                self.assertTrue(result.ok, [m.text for m in result.messages])
                self.assertEqual(record.read_bytes(), before)
                self.assertEqual([f.code for f in _findings(root) if Path(f.path) == record],
                                 quiet)

    def test_the_formatter_leaves_it_as_written(self) -> None:
        root = build(self.tmp / 'arc')
        merge(root)
        record = old_record(root)
        text = record.read_text(encoding='utf-8')
        fixes: list[str] = []
        lines = text.split('\n')
        close = lines.index('---', 1)
        out = lint._fmt_frontmatter(lines[1:close], 'person', fixes)
        at = next(i for i, line in enumerate(out) if line.startswith('merge_moved:'))
        start = next(i for i, line in enumerate(lines) if line.startswith('merge_moved:'))
        self.assertEqual(out[at:], lines[start:close])


class LintKnowsTheNote(_TempArchive):

    def test_a_merge_with_its_note_and_one_from_before_are_both_quiet(self) -> None:
        root = build(self.tmp / 'arc')
        merge(root)
        record = old_record(root)
        with_note = [f.code for f in _findings(root) if Path(f.path) == record]
        text = record.read_text(encoding='utf-8')
        head, tail = text.split('merge_moved:', 1)
        record.write_text(head + '---' + tail.split('\n---', 1)[1], encoding='utf-8')
        self.assertNotIn('merge_moved', header(record))
        without = [f.code for f in _findings(root) if Path(f.path) == record]
        self.assertEqual(with_note, without)
        self.assertNotIn('W140', without)

    def test_a_damaged_list_of_lines_is_reported(self) -> None:
        root = build(self.tmp / 'arc')
        merge(root)
        record = old_record(root)
        text = record.read_text(encoding='utf-8')
        record.write_text(text.replace('      - in: people\n        line: 8\n',
                                       '      - in: people\n', 1), encoding='utf-8')
        found = [f for f in _findings(root) if f.code == 'W140']
        self.assertEqual([Path(f.path) for f in found], [record])
        self.assertIn('without its claim, its number or its words', found[0].message)

    def test_a_note_from_an_older_merge_is_quiet(self) -> None:
        root = build(self.tmp / 'arc', obsidian=True)
        with older_note():
            merge(root)
        self.assertNotIn('lines:', old_record(root).read_text(encoding='utf-8'))
        self.assertEqual([f.message for f in _findings(root) if f.code == 'W140'], [])

    def test_a_damaged_note_is_reported_while_git_still_has_it(self) -> None:
        root = build(self.tmp / 'arc')
        merge(root)
        record = old_record(root)
        text = record.read_text(encoding='utf-8')
        record.write_text(text.replace(
            '  - file: sources/census/1880-census-lakeside_s-eeeeeeeeee.md\n    claims:',
            '  - claims:'), encoding='utf-8')
        found = [f for f in _findings(root) if f.code == 'W140']
        self.assertEqual([Path(f.path) for f in found], [record])
        self.assertIn('entry 1 does not say which file it is about', found[0].message)
        self.assertIn('merge_moved:', found[0].message)

    def test_what_counts_as_damage(self) -> None:
        good = {'file': 'sources/a.md', 'claims': ['c-ff00000001'],
                'changed': [{'line': 3, 'was': 'x'}]}
        self.assertIsNone(merge_note_problem([good]))
        self.assertIsNone(merge_note_problem([{'file': 'people/stubs/a.md'}]))
        self.assertIsNone(merge_note_problem([{**good, 'links': [3]}]))        # an older note
        self.assertIsNone(merge_note_problem([{
            **good, 'lines': [{'in': 'c-ff00000001', 'line': 3, 'now': 'x'}],
            'links': [{'line': 4, 'was': '[[a]]', 'now': '[[b]]'}]}]))
        for note, says in (
                ([], 'lists no files'),
                ('sources/a.md', 'lists no files'),
                ([{**good, 'claims': 'c-ff00000001'}], 'claims: that does not read as a list'),
                ([{**good, 'links': ['ten']}], 'links: that does not read as a list'),
                ([{**good, 'lines': 'none'}], 'lines: that does not read as a list'),
                ([{**good, 'lines': [3]}], 'lines: that does not read as a list'),
                ([{**good, 'lines': [{'in': 'c-ff00000001', 'line': 3}]}],
                 'without its claim, its number or its words'),
                ([{**good, 'lines': [{'in': 'c-ff00000001', 'line': '3', 'now': 'x'}]}],
                 'without its claim, its number or its words'),
                ([{**good, 'lines': [{'line': 3, 'now': 'x'}]}],
                 'without its claim, its number or its words'),
                ([{**good, 'lines': [{'in': 'people', 'line': 3, 'now': 'x'}]}],
                 'for people, which is not in its claims: or fields:'),
                ([{**good, 'links': [{'line': 3, 'now': '[[x]]'}]}],
                 'a link without its line or its words'),
                ([{**good, 'links': [3, {'line': 4, 'was': 'a', 'now': 'b'}]}],
                 'links: that does not read as a list'),
                ([{**good, 'changed': [{'was': 'x'}]}], 'without its number or its words'),
                ([{**good, 'changed': [{'line': 3}]}], 'without its number or its words')):
            with self.subTest(note=note):
                self.assertIn(says, merge_note_problem(note) or '')


def _findings(root: Path) -> list:
    with contextlib.redirect_stdout(io.StringIO()):
        return lint._run_lint_core(root, load_fha_yaml(root))[0]


if __name__ == '__main__':
    unittest.main()
