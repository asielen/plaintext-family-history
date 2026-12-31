"""
`fha claim new --from-file`: the new people and facts of many records at once.

The file is a quicker way to give the same orders as `fha person new` and
`fha claim new`, so the first test writes random people and facts both ways, on
two copies of one archive with the same random ids, and compares every file and
every row of the index. The rest is what only a file has: a record goes in
whole or waits, a stopped run is finished by the same command and nothing is
written twice, and the archive is gone through once.
"""

from __future__ import annotations

import collections
import contextlib
import io
import itertools
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import claim  # noqa: E402
import claim_file  # noqa: E402
import find  # noqa: E402
import index  # noqa: E402
import person  # noqa: E402
import yaml  # noqa: E402
from index_equivalence import index_differences, index_table_rows  # noqa: E402
from made_up_archive import files_opened, make_archive, person_id, source_id  # noqa: E402

THOMAS, FRANCES, AMY = 'p-de957bcda1', 'p-83e768cacb', 'p-c3erm9dtf3'
CENSUS, NOTICE, BIBLE, NOTES = 's-4f5f215e60', 's-ea61339378', 's-7xzcj5506r', 's-fa1234567b'
FAIRVIEW = 'l-7c1a9f4e22'

MARRIAGE = f"""\
- source: {NOTICE}
  new_people:
    bride: {{name: Nell Penrose, sex: F, birth: about 1850}}
  facts:
    - type: marriage
      value: Silas Frost married Nell Penrose in Fairview
      date: February 1871
      place: {FAIRVIEW}
      role: {{spouse: [{THOMAS}, bride]}}
      anchor: line 3
    - type: residence
      value: Nell Penrose lived in Fairview
      persons: [bride]
"""
CENSUS_RECORD = f"""\
- source: {CENSUS}
  facts:
    - type: occupation
      value: Thomas Hartley kept bees
      persons: [{THOMAS}]
"""


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.root = self.copy('archive')

    def copy(self, name: str) -> Path:
        root = self.tmp / name
        shutil.copytree(REPO / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        index.build_index(root, _lib.load_fha_yaml(root))
        return root

    def drafts(self, text: str, name: str = 'drafts.yaml') -> Path:
        path = self.tmp / name
        path.write_text(text, encoding='utf-8', newline='')
        return path

    def run_file(self, path: Path, *more: str, root: Path | None = None) -> tuple[int, str]:
        return self.fha('--from-file', str(path), *more, root=root)

    def fha(self, *args: str, root: Path | None = None) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                rc = claim._standalone_main(['new', *args, '--root', str(root or self.root)])
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue()

    def files(self, root: Path | None = None) -> dict[str, bytes]:
        root = root or self.root
        return {p.relative_to(root).as_posix(): p.read_bytes()
                for p in root.rglob('*') if p.is_file() and '.cache' not in p.parts}

    def source(self, sid: str, root: Path | None = None) -> Path:
        return _lib.find_source_record_path(root or self.root, sid)

    def values(self, sid: str) -> list[str]:
        return [str(c['value']) for c in _lib.claims_in_text(_lib.read_text_exact(self.source(sid)))]


def fixed_ids(seed: int):
    """The same ids in the same order for two runs."""
    dice = random.Random(seed)
    return mock.patch.object(_lib, '_mint_candidate', lambda prefix: prefix.lower() + '-' + ''.join(
        dice.choice(_lib.CROCKFORD_ALPHA) for _ in range(10)))


# ── The same as one by one ───────────────────────────────────────────────────

class SameAsTheSingleCommandsTests(_Case):
    SOURCES = (CENSUS, NOTICE, BIBLE, NOTES, 's-3m7k9n2p4q', 's-nm377ye4ty', 's-fe5678901f')
    PEOPLE = (THOMAS, FRANCES, AMY, 'p-5e6f7g8h9j', 'p-6f7g8h9jka', 'p-0a1b2c3d4e')
    TEXTS = ('Kept a shop: dry goods', 'Said "never again"', "O'Reed's farm # 3", 'Zoë 🐝 née Webb',
             '1871', 'no', '- a dash first', 'She lived in Fairview')

    def random_records(self, dice: random.Random) -> list[dict]:
        records, number = [], 0
        for sid in dice.sample(self.SOURCES, dice.randint(2, 5)):
            people, facts = {}, []
            for label in ('bride', 'father', 'baby')[:dice.randint(0, 3)]:
                number += 1
                people[label] = {'name': f'{dice.choice(["Nell", "Orrin", "Zoë"])} Lindqvist{number}'}
                for key, values in (
                        ('sex', ('M', 'f', 'unknown')), ('gender', ('woman',)), ('birth', ('about 1850', '1851-02')),
                        ('birth_place', ('Fairview, Kansas',)), ('death', ('1901',)), ('surname', ('Van Kemp', '-'))):
                    if dice.random() < .4:
                        people[label][key] = dice.choice(values)
            pool = [*people, *dice.sample(self.PEOPLE, 3)]
            for _ in range(dice.randint(1, 5)):
                fact = {'value': dice.choice(self.TEXTS)}
                who = dice.sample(pool, 3)
                shape = dice.randrange(5)
                if shape == 0:
                    fact.update(type=dice.choice(('marriage', 'divorce')), role={'spouse': who[:2], 'witness': who[2:]})
                elif shape == 1:
                    fact.update(type=dice.choice(('birth', 'baptism')), role={'child': who[:1], 'mother': who[1:2]})
                elif shape == 2:
                    fact.update(type='relationship', subtype='biological',
                                role={'child': who[:1], 'parent': who[1:2]})
                elif shape == 3:
                    fact.update(type='death', role={'deceased': who[:1], 'informant': who[1:2]}, persons=who)
                else:
                    fact.update(type=dice.choice(('residence', 'occupation', 'census')), persons=who[:dice.randint(1, 3)])
                    if dice.random() < .3:
                        fact['negated'] = True
                for key, values in (
                        ('date', ('1880-06-15', 'June 1880', 'about 1880', '[..1873-09-15]')), ('place', (FAIRVIEW,)),
                        ('place_text', ('Fairview', 'Fairview, Breton County, Kansas', 'Quillby')),
                        ('confidence', ('high', 'low')), ('information', ('primary', 'secondary')),
                        ('evidence', ('negative',)), ('anchor', ('line 3', 'p. 12')), ('notes', self.TEXTS)):
                    if dice.random() < .4:
                        fact[key] = dice.choice(values)
                facts.append(fact)
            records.append({'source': sid, **({'new_people': people} if people else {}), 'facts': facts})
        return records

    def one_by_one(self, root: Path, records: list[dict]) -> None:
        """What the assistant types today, one command after the other."""
        for record in records:
            ids = {}
            for label, given in record.get('new_people', {}).items():
                flags = [f'--{k.replace("_", "-")}={"" if v == "-" else v}' for k, v in given.items() if k != 'name']
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    rc = person._standalone_main(['new', given['name'], *flags, '--root', str(root)])
                self.assertEqual(rc, 0, out.getvalue())
                ids[label] = re.search(r'Created (p-\w+)', out.getvalue())[1]
            for fact in record['facts']:
                flags = []
                for key, value in fact.items():
                    if key == 'role':
                        flags += [f'--role={part}:{",".join(ids.get(p, p) for p in who)}'
                                  for part, who in value.items()]
                    elif key == 'persons':
                        flags.append(f'--persons={",".join(ids.get(p, p) for p in value)}')
                    else:
                        flags.append('--negated' if key == 'negated' else f'--{key.replace("_", "-")}={value}')
                rc, said = self.fha('--source', record['source'], '--status', 'suggested', *flags, root=root)
                self.assertEqual(rc, 0, said)

    def rows(self, root: Path) -> dict[str, list[tuple]]:
        """The index without the time each file was saved."""
        rows = index_table_rows(root / '.cache' / 'index.sqlite')
        rows['record_privacy'] = [(path, *rest) for path, _mtime, *rest in rows['record_privacy']]
        return rows

    def test_random_files_leave_the_same_files_and_index(self) -> None:
        for seed in range(6):
            with self.subTest(seed=seed):
                dice = random.Random(seed)
                records = self.random_records(dice)
                single, whole = self.copy(f'single{seed}'), self.copy(f'whole{seed}')
                for root in (single, whole):            # one source with Windows line ends
                    path = self.source(records[0]['source'], root)
                    path.write_bytes(path.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
                with fixed_ids(seed):
                    self.one_by_one(single, records)
                with fixed_ids(seed):
                    rc, said = self.run_file(self.drafts(yaml.safe_dump(
                        records, allow_unicode=True, sort_keys=False, default_flow_style=seed % 2 or None,
                        width=1000)), root=whole)
                self.assertEqual(rc, 0, said)
                self.assertEqual(self.files(single), self.files(whole))
                self.assertFalse(index_differences(self.rows(whole), self.rows(single)))

    def test_a_fact_is_refused_in_the_same_words(self) -> None:
        wrong = [
            {'type': 'berth', 'persons': THOMAS},
            {'type': 'birth', 'date': 'long ago', 'persons': THOMAS},
            {'type': 'residence', 'place': 'Fairview'},
            {'type': 'residence', 'persons': 'p-9999999999'},
            {'type': 'residence', 'persons': 'p-99'},
            {'type': 'residence', 'confidence': 'sure'},
            {'type': 'residence', 'information': 'first'},
            {'type': 'marriage', 'negated': 'true', 'evidence': 'direct'},
            {'type': 'birth', 'role': {'parents': THOMAS}},
            {'type': 'birth', 'role': {'child': THOMAS, 'parent': THOMAS}},
            {'type': 'marriage', 'role': {'spouse': [THOMAS, FRANCES, AMY]}},
        ]
        before = self.files()
        for fact in wrong:
            with self.subTest(fact):
                roles, _none = claim._parse_role_args([
                    f'{part}:{",".join([who] if isinstance(who, str) else who)}'
                    for part, who in fact.get('role', {}).items()] or None)
                flags = {k: v for k, v in fact.items() if k not in ('type', 'role', 'persons', 'negated')}
                alone = claim.run_claim_new(
                    self.root, source_id=CENSUS, claim_type=fact['type'], value='x', status='suggested', roles=roles,
                    persons=[fact['persons']] if 'persons' in fact else None, negated='negated' in fact, **flags)
                self.assertFalse(alone.ok)
                rc, said = self.run_file(self.drafts(yaml.safe_dump(
                    [{'source': CENSUS, 'facts': [{'value': 'x', **fact}]}])))
                self.assertEqual(rc, 3)
                self.assertIn(alone.messages[-1].text, said)
        self.assertEqual(self.files(), before)

    def test_warnings_are_passed_on(self) -> None:
        rc, said = self.run_file(self.drafts(
            f'source: {CENSUS}\nfacts:\n  - {{type: residence, value: Somewhere, place: l-0000000000}}\n'))
        self.assertEqual(rc, 0)
        self.assertIn('has no persons: yet', said)
        self.assertIn('--place l-0000000000 was not found in the place index', said)

    def test_a_bride_and_her_father_are_not_taken_for_the_couple(self) -> None:
        both = f'persons: [{THOMAS}, father]'
        rc, said = self.run_file(self.drafts(f"""\
- source: {BIBLE}
  new_people: {{father: {{name: Ellis Reed}}}}
  facts:
    - {{type: birth, value: Born, role: {{child: {THOMAS}, parent: father}}}}
    - {{type: marriage, value: Married, {both}}}
"""))
        self.assertEqual(rc, 3)
        self.assertIn('is recorded as a parent of', said)

    def test_a_parent_and_child_of_another_record_are_not_made_a_couple(self) -> None:
        """Only the index knows that Thomas is Calvin's father: the claim that
        says so is on another source than the one this file adds to."""
        calvin, before = 'p-fa7541e871', self.files()
        self.assertFalse([c for c in _lib.claims_in_text(_lib.read_text_exact(self.source(CENSUS)))
                          if calvin in str(c.get('persons'))])
        rc, said = self.run_file(self.drafts(
            f'source: {CENSUS}\nfacts:\n  - {{type: marriage, value: Married, persons: [{THOMAS}, {calvin}]}}\n'))
        self.assertEqual(rc, 3, said)
        self.assertIn('is recorded as a parent of', said)
        self.assertEqual(self.files(), before)

    def test_what_another_record_of_the_file_says_counts_too(self) -> None:
        """One record has a birth with its father, another a marriage that only
        lists the two. Which comes first in the file makes no difference, nor
        does it that the birth went in with an earlier run."""
        people = f'  new_people:\n    father: {{name: Ellis Reed}}\n    girl: {{name: Nell Reed}}\n'
        birth = '    - {type: birth, value: Born, role: {child: CHILD, parent: PARENT}}\n'
        married = '    - {type: marriage, value: Married, persons: [CHILD, PARENT]}\n'
        orders = {
            'the marriage first': [(BIBLE, people, married, 'girl', 'father'),
                                   (CENSUS, '', birth, f'{BIBLE}/girl', f'{BIBLE}/father')],
            'both on one record': [(BIBLE, people, married + birth, 'girl', 'father')],
            'the birth first': [(BIBLE, people, birth, 'girl', 'father'),
                                (CENSUS, '', married, f'{BIBLE}/girl', f'{BIBLE}/father')],
        }
        before = self.files()
        for order, records in orders.items():
            text = ''.join(f'- source: {sid}\n{new}  facts:\n' + facts.replace('CHILD', child).replace(
                'PARENT', parent) for sid, new, facts, child, parent in records)
            for more in (['--dry-run'], []):
                with self.subTest(order, more=more):
                    path = self.drafts(text)
                    rc, said = self.run_file(path, *more)
                    self.assertIn('is recorded as a parent of', said)
                    self.assertFalse(any('Married' in self.values(sid) for sid in (BIBLE, CENSUS)))
                    if order == 'the birth first':
                        self.assertEqual(rc, 1, said)
                        if not more:                    # and now that the birth is in
                            rc, said = self.run_file(path)
                            self.assertEqual(rc, 1, said)
                            self.assertIn('is recorded as a parent of', said)
                            self.assertNotIn('Married', self.values(CENSUS))
                    else:                               # the birth names people who wait with the marriage
                        self.assertEqual((rc, self.files()), (3, before), said)

    def test_people_files_that_do_not_read_are_named(self) -> None:
        """Nobody can say that Nell Penrose is new when a file that may be
        hers does not read."""
        spoilt = self.root / 'people' / 'stubs' / 'penrose__nell_p-9x8w7v6t5s.md'
        spoilt.write_bytes('---\nid: p-9x8w7v6t5s\nname: Nell Penrosé\n---\n'.encode('cp1252'))
        for more in (['--dry-run'], []):
            rc, said = self.run_file(self.drafts(MARRIAGE), *more)
            self.assertEqual(rc, 0, said)
            self.assertIn('1 person file(s) or folder(s) could not be read', said)
            self.assertIn(spoilt.name, said)


# ── Only the owner accepts ───────────────────────────────────────────────────

class OneSidedTiesTests(_Case):
    """SPEC §8.3: a tie that names one side only is reported, not refused. A
    slave schedule names the enslaver and nobody else, and the other facts of
    that record must not wait for it."""

    def test_a_record_with_one_sided_ties_goes_in_whole(self) -> None:
        kinds = {'enslaver': 'enslaver', 'enslaved': 'enslaved-by', 'employer': 'employer', 'friend': 'friend'}
        facts = ''.join(f"""\
    - type: relationship
      subtype: {kind}
      value: Thomas Hartley as {part}
      role: {{{part}: [{THOMAS}]}}
""" for part, kind in kinds.items())
        rc, out = self.run_file(self.drafts(f"""\
- source: {CENSUS}
  facts:
    - type: residence
      value: Thomas Hartley lived in Fairview
      persons: [{THOMAS}]
{facts}"""))
        text = self.source(CENSUS).read_text(encoding='utf-8')
        self.assertIn('Thomas Hartley lived in Fairview', text, out)
        for part in kinds:
            self.assertIn(f'Thomas Hartley as {part}', text, out)

    def test_the_single_command_takes_one_too(self) -> None:
        for part, kind in (('enslaver', 'enslaver'), ('friend', 'friend'), ('employer', 'employer')):
            with self.subTest(part):
                rc, out = self.fha('--source', CENSUS, '--type', 'relationship', '--subtype', kind,
                                   '--value', 'one side', '--role', f'{part}:{THOMAS}')
                self.assertEqual(rc, 0, out)


class OnlyTheOwnerAcceptsTests(_Case):
    def test_every_fact_is_suggested(self) -> None:
        rc, _said = self.run_file(self.drafts(MARRIAGE + '      status: suggested\n'))
        self.assertEqual(rc, 0)
        new = _lib.claims_in_text(_lib.read_text_exact(self.source(NOTICE)))[-2:]
        self.assertEqual([(c['status'], c.get('reviewed')) for c in new], [('suggested', None)] * 2)

    def test_accepted_is_refused_with_the_command_that_accepts(self) -> None:
        before = self.files()
        for status in ('accepted', '"accepted"'):
            rc, said = self.run_file(self.drafts(CENSUS_RECORD + f'      status: {status}\n'))
            self.assertEqual(rc, 3)
            self.assertIn('line 6: only the owner accepts a fact', said)
            self.assertIn('fha claim <c-id> --status accepted', said)
        rc, said = self.run_file(self.drafts(CENSUS_RECORD + '      reviewed_by: Ada\n'))
        self.assertIn('`reviewed_by` is not a key of a fact', said)
        self.assertEqual(self.files(), before)

    def test_one_fact_by_itself_is_accepted_as_ever(self) -> None:
        rc, _said = self.fha('--source', CENSUS, '--type', 'occupation', '--value', 'Bees', '--persons', THOMAS)
        self.assertEqual(rc, 0)
        self.assertEqual(_lib.claims_in_text(self.source(CENSUS).read_text(encoding='utf-8'))[-1]['status'], 'accepted')

    def test_the_two_ways_do_not_mix(self) -> None:
        path = self.drafts(MARRIAGE)
        for more in (['--value', 'x'], ['--source', CENSUS], ['--status', 'accepted'], ['--keep-living']):
            rc, said = self.run_file(path, *more)
            self.assertEqual(rc, 2)
            self.assertIn(f'leave out {more[0]}', said)
        rc, said = self.fha('--source', CENSUS)
        self.assertEqual(rc, 2)
        self.assertIn('the following arguments are required: --type, --value', said)


# ── A record goes in whole, or waits ─────────────────────────────────────────

class WholeRecordTests(_Case):
    def test_one_mistake_keeps_its_whole_record_waiting_and_no_other(self) -> None:
        notice = self.source(NOTICE).read_bytes()
        path = self.drafts(MARRIAGE.replace('persons: [bride]', 'persons: [brde]') + CENSUS_RECORD)
        rc, said = self.run_file(path)
        self.assertEqual(rc, 1)
        self.assertIn("line 13: 'brde' is neither a p-id nor one of this record's new people (bride)", said)
        self.assertEqual(self.source(NOTICE).read_bytes(), notice)
        self.assertFalse(list(self.root.rglob('penrose__nell*')))
        self.assertIn('Thomas Hartley kept bees', self.values(CENSUS))
        # Mended, the same command brings in what waited, and only that.
        path.write_text(path.read_text(encoding='utf-8').replace('brde', 'bride'), encoding='utf-8')
        rc, said = self.run_file(path)
        self.assertEqual(rc, 0)
        self.assertEqual(self.values(CENSUS).count('Thomas Hartley kept bees'), 1)
        self.assertIn('Nell Penrose lived in Fairview', self.values(NOTICE))

    def test_every_mistake_is_named_with_its_line(self) -> None:
        rc, said = self.run_file(self.drafts(f"""\
- source: {CENSUS}
  new_people:
    boy: {{nam: Orrin Kemp}}
  facts:
    - type: residence
      valeu: Fairview
      place:
      date: 1880
      date: 1881
    - type: residence
      value: He lived at house #3
      negated: maybe
- facts: [{{type: residence, value: x}}]
- source: s-0000000000
  facts: [{{type: residence, value: x}}]
"""))
        self.assertEqual(rc, 3)
        for words in ('line 3: `nam` is not a key of a new person. Did you mean `name`?',
                      'line 3: a new person needs `name`',
                      'line 6: `valeu` is not a key of a fact. Did you mean `value`?',
                      'line 5: a fact needs `value`', 'line 7: `place` is empty',
                      'line 9: `date` is there twice', 'line 11: YAML reads what follows the # as a comment',
                      "line 12: 'maybe' is neither true nor false", 'line 13: a record needs `source`',
                      "line 14: 's-0000000000' is not a source here"):
            self.assertIn(words, said)

    def test_null_is_an_empty_key_and_in_quotes_a_word(self) -> None:
        before = self.files()
        fact = CENSUS_RECORD + '      {}\n'
        for nothing in ('null', 'Null', 'NULL', '~', 'null   # not on the page', ''):
            for text, key, line in (
                    (fact.format(f'place_text: {nothing}'), 'place_text', 6),
                    (fact.format(f'notes: {nothing}'), 'notes', 6),
                    (fact.format(f'role: {{\n        witness: {nothing}\n        }}'), 'witness', 7),
                    (CENSUS_RECORD + f'  ai_pass:\n    by: a-model\n    note: {nothing}\n', 'note', 8),
                    (CENSUS_RECORD + f'  new_people:\n    boy:\n      name: Orrin Kemp\n      birth_place: {nothing}\n',
                     'birth_place', 9)):
                with self.subTest(nothing=nothing, key=key):
                    rc, said = self.run_file(self.drafts(text))
                    self.assertEqual(rc, 3, said)
                    self.assertIn(f'line {line}: `{key}` is empty', said)
        self.assertEqual(self.files(), before)
        for word in ('"null"', "'~'", 'nullified'):
            self.assertEqual(self.run_file(self.drafts(fact.format(f'notes: {word}')))[0], 0)
        notes = [c.get('notes') for c in _lib.claims_in_text(_lib.read_text_exact(self.source(CENSUS)))[-3:]]
        self.assertEqual(notes, ['null', '~', 'nullified'])

    def test_yaml_shorthand_for_the_same_entry_twice(self) -> None:
        """The pass may be said once for all records; a person or fact may not,
        since each has an id of its own."""
        for text in (f'- source: {CENSUS}\n  facts:\n    - &one {{type: residence, value: x, persons: {THOMAS}}}\n'
                     f'- source: {NOTICE}\n  facts: [*one]\n',
                     f'- &all\n  source: {CENSUS}\n  facts: [{{type: residence, value: x}}]\n- *all\n'):
            rc, said = self.run_file(self.drafts(text), '--dry-run')
            self.assertIn('written out in full, without & or *', said)
        rc, _said = self.run_file(self.drafts(
            CENSUS_RECORD + '  ai_pass: &pass {by: a-model}\n' + MARRIAGE + '  ai_pass: *pass\n'))
        self.assertEqual(rc, 0)
        self.assertIn('by: a-model', self.source(NOTICE).read_text(encoding='utf-8'))

    def test_a_file_that_is_no_list_of_records(self) -> None:
        before = self.files()
        for text, words in (('- source: [', 'line 1'), ('- value: a: b\n', 'line 1'), ('', 'holds no record'),
                            ('just words', 'holds no record')):
            rc, said = self.run_file(self.drafts(text))
            self.assertEqual(rc, 3)
            self.assertIn(words, said)
        rc, said = self.run_file(self.tmp / 'nowhere.yaml')
        self.assertEqual(rc, 3)
        self.assertEqual(self.files(), before)

    def test_a_name_that_has_a_record_waits_until_it_is_said_to_be_another(self) -> None:
        text = MARRIAGE.replace('Nell Penrose', 'Amy Tillman')
        rc, said = self.run_file(self.drafts(text))
        self.assertEqual(rc, 3)
        self.assertIn(f'Amy Tillman already has a record: {AMY}', said)
        rc, _said = self.run_file(self.drafts(text.replace('sex: F', 'sex: F, force: true')))
        self.assertEqual(rc, 0)
        self.assertEqual(len(list(self.root.rglob('tillman__amy_p-*.md'))), 2)

    def test_father_and_son_of_one_name(self) -> None:
        text = (f'source: {CENSUS}\nnew_people:\n  father: {{name: Orrin Kemp}}\n  son: {{name: ORRIN KEMP}}\n'
                'facts:\n  - {type: birth, value: Born, role: {child: son, father: father}}\n')
        rc, said = self.run_file(self.drafts(text))
        self.assertEqual(rc, 3)
        self.assertIn('ORRIN KEMP is a new person of this file already: write `father`', said)
        rc, _said = self.run_file(self.drafts(text.replace('ORRIN KEMP', 'Orrin Kemp, force: true')))
        self.assertEqual(rc, 0)

    def test_a_new_person_of_an_earlier_record(self) -> None:
        later = CENSUS_RECORD.replace(f'[{THOMAS}]', f'[{NOTICE}/bride]')
        rc, _said = self.run_file(self.drafts(MARRIAGE + later))
        self.assertEqual(rc, 0)
        self.assertEqual(len(list(self.root.rglob('penrose__nell*'))), 1)
        self.assertIn('Nell Penrose', self.source(CENSUS).read_text(encoding='utf-8'))

    def test_one_word_for_two_new_people_of_a_source(self) -> None:
        """Alma and Berta are both `bride` of one source: a later record that
        names s-…/bride could mean either, so it waits, and so does Berta."""
        def record(name: str, word: str = 'bride') -> str:
            return (f'- source: {NOTICE}\n  new_people:\n    {word}:\n      name: {name}\n  facts:\n'
                    f'    - {{type: residence, value: {name} lived here, persons: [{word}]}}\n')
        later = CENSUS_RECORD.replace(f'[{THOMAS}]', f'[{NOTICE}/bride]')
        path = self.drafts(record('Alma Lindqvist') + record('Berta Penrose') + later)
        rc, said = self.run_file(path)
        self.assertEqual(rc, 1, said)
        lines = [n for n, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1)
                 if line.startswith(f'- source: {NOTICE}')]
        self.assertIn(f'in the records of line {lines[0]} and line {lines[1]}', said)
        self.assertIn(f"'{NOTICE}/bride' could be any of the new people called that", said)
        self.assertTrue(list(self.root.rglob('lindqvist__alma*')))
        self.assertFalse(list(self.root.rglob('penrose__berta*')))
        self.assertNotIn('Thomas Hartley kept bees', self.values(CENSUS))
        text = path.read_text(encoding='utf-8')
        head, tail = text.split('- source', 2)[1], text.split('- source', 2)[2]
        path.write_text('- source' + head + '- source' + tail.replace('bride:', 'other:').replace('[bride]', '[other]')
                        .replace(f'{NOTICE}/bride', f'{NOTICE}/other'), encoding='utf-8')
        rc, said = self.run_file(path)
        self.assertEqual(rc, 0, said)
        self.assertIn('Berta Penrose', self.source(CENSUS).read_text(encoding='utf-8'))
        # The same when all of it stands on one line, and when the first one waits.
        self.root = self.copy('one_line')
        for first in ('Alma Lindqvist', 'Amy Tillman'):
            entries = [{'source': NOTICE, 'new_people': {'bride': {'name': name}},
                        'facts': [{'type': 'residence', 'value': 'x', 'persons': ['bride']}]}
                       for name in (first, 'Berta Penrose')]
            rc, said = self.run_file(self.drafts(json.dumps(entries)), '--dry-run')
            self.assertEqual(rc, 1 if first == 'Alma Lindqvist' else 3)
            self.assertIn('twice in this file', said)

    def test_who_leans_on_a_waiting_record_waits_too(self) -> None:
        before = self.files()
        later = CENSUS_RECORD.replace(f'[{THOMAS}]', f'[{NOTICE}/bride]')
        rc, said = self.run_file(self.drafts(MARRIAGE.replace('[bride]', '[brde]') + later))
        self.assertEqual(rc, 3)
        self.assertIn(f"'{NOTICE}/bride' is neither a p-id", said)
        self.assertEqual(self.files(), before)

    def test_a_record_that_cannot_be_written_takes_its_people_back(self) -> None:
        notice, real = self.source(NOTICE), claim_file.write_text_exact_atomic
        later = CENSUS_RECORD.replace(f'[{THOMAS}]', f'[{NOTICE}/bride]')

        def full(path, text):
            if Path(path) == notice:
                raise PermissionError('it is open elsewhere')
            real(path, text)
        before = self.files()
        path = self.drafts(MARRIAGE + later)
        with mock.patch.object(claim_file, 'write_text_exact_atomic', full):
            rc, said = self.run_file(path)
        self.assertEqual(rc, 3)
        self.assertIn('it could not be written', said)
        self.assertIn(f'names a new person of {NOTICE}', said)
        self.assertEqual(self.files(), before)
        self.assertEqual(self.run_file(path)[0], 0)
        self.assertEqual(self.values(NOTICE).count('Nell Penrose lived in Fairview'), 1)


# ── A name close to somebody's ───────────────────────────────────────────────

class CloseNamesTests(_Case):
    def close(self, name: str, *more: str) -> tuple[int, list[str], str]:
        rc, said = self.run_file(self.drafts(MARRIAGE.replace('name: Nell Penrose', f'name: {name}')), *more)
        return rc, [line.strip() for line in said.splitlines() if ' close to ' in line], said

    def test_a_close_name_is_said_in_the_preview_and_in_the_run(self) -> None:
        for more, line in ((['--dry-run'], 3), ([], 3)):
            rc, lines, said = self.close('Thomas E. Hartley', *more)
            self.assertEqual(rc, 0, said)
            self.assertEqual(lines, [
                f'line {line}: the new Thomas E. Hartley has a name close to Thomas Edward Hartley ({THOMAS}, '
                'born about 1840), who is in the archive. Nothing was held back.'])
        self.assertEqual(sum('name: Thomas E. Hartley' in p.read_text(encoding='utf-8')
                             for p in (self.root / 'people' / 'stubs').glob('*.md')), 1)
        rc, lines, _said = self.close('Orrin Kemp')
        self.assertEqual((rc, lines), (0, []))

    def test_a_name_many_have_lists_a_few_and_the_command_for_the_rest(self) -> None:
        rc, lines, _said = self.close('Hartley', '--dry-run')
        self.assertEqual((rc, len(lines)), (0, claim_file._CLOSE_NAMES + 1))
        self.assertIn('find --sounds-like Hartley', lines[-1])

    KEMPS = f"""\
- source: {NOTICE}
  new_people:
    clerk:
      name: Orrin B. Kemp
      birth: about 1850
    cousin:
      name: Orin Bartholomew Kemp
    wife:
      name: Nell Penrose
  facts:
    - {{type: residence, value: They lived here, persons: [clerk, cousin, wife]}}
- source: {CENSUS}
  new_people:
    clerk:
      name: Orrin Kemp
    son:
      name: Thomas E. Hartley
  facts:
    - {{type: residence, value: He lived here, persons: [clerk, son]}}
"""
    KEMP_LINES = [
        'the new Orin Bartholomew Kemp has a name close to Orrin B. Kemp (p-…, line {}, born about 1850), who is '
        'new in this file too. Nothing was held back.',
        'the new Orrin Kemp has a name close to Orrin B. Kemp (p-…, line {}, born about 1850), who is new in this '
        'file too. Nothing was held back.',
        'the new Orrin Kemp has a name close to Orin Bartholomew Kemp (p-…, line {}), who is new in this file too. '
        'Nothing was held back.',
        f'the new Thomas E. Hartley has a name close to Thomas Edward Hartley ({THOMAS}, born about 1840), who is '
        'in the archive. Nothing was held back.']

    def kemps(self, said: str) -> list[str]:
        """The lines about close names, without the ids drawn for this run."""
        return [re.sub(rf'(?!{THOMAS})p-[0-9a-z]{{10}}', 'p-…', line.split(': ', 1)[1])
                for line in said.splitlines() if ' close to ' in line]

    def test_two_new_people_of_close_names_are_said(self) -> None:
        """Each two once, whichever name is the longer, and with the line where
        the other stands: in the preview, and as the file is after the run."""
        path = self.drafts(self.KEMPS)
        for more, lines in ((['--dry-run'], (4, 4, 7)), ([], (4, 4, 8))):
            rc, said = self.run_file(path, *more)
            self.assertEqual(rc, 0, said)
            first, second, third, fourth = self.KEMP_LINES
            self.assertEqual(self.kemps(said), [
                first.format(lines[0]), second.format(lines[1]), third.format(lines[2]), fourth])
        typed = path.read_text(encoding='utf-8').splitlines()
        self.assertEqual([typed[n - 1].split(':')[0].strip() for n in (4, 8)], ['id', 'id'])
        self.assertEqual(len(list((self.root / 'people' / 'stubs').glob('kemp__or*'))), 3)

    def test_two_new_people_are_compared_without_an_index_too(self) -> None:
        (self.root / '.cache' / 'index.sqlite').unlink()
        _rc, said = self.run_file(self.drafts(self.KEMPS), '--dry-run')
        self.assertEqual(len(self.kemps(said)), 3, said)
        self.assertIn('There is no search index to read', said)

    def test_many_new_people_of_one_name_list_a_few(self) -> None:
        people = {f'child{n}': {'name': f'{given} Kemp'} for n, given in enumerate(
            ('Alma', 'Berta', 'Clyde', 'Della', 'Edwin', 'Flora', 'Grover'))}
        people['father'] = {'name': 'Kemp'}
        rc, said = self.run_file(self.drafts(json.dumps([{
            'source': NOTICE, 'new_people': people,
            'facts': [{'type': 'residence', 'value': 'x', 'persons': [*people]}]}])), '--dry-run')
        lines = [line for line in self.kemps(said) if 'in the archive' not in line]
        self.assertEqual((rc, len(lines)), (0, claim_file._CLOSE_NAMES + 1), said)
        self.assertEqual(lines[-1], 'more new people of this file have a name close to Kemp.')

    def test_a_private_name_is_not_shown(self) -> None:
        path = _lib.find_person_record_path(self.root, AMY)
        text = path.read_text(encoding='utf-8')
        for private in (False, True):
            path.write_text(text.replace('\nname:', '\nalso_known_as:\n  - {value: Wilhelmina Quillfeather'
                                         f'{", restricted: true" if private else ""}}}\nname:', 1), encoding='utf-8')
            index.build_index(self.root, _lib.load_fha_yaml(self.root))
            _rc, lines, _said = self.close('Wilhelmina Quilfeather', '--dry-run')
            self.assertEqual(len(lines), 0 if private else 1, lines)
        path.write_text(text, encoding='utf-8')

    def test_the_same_people_as_the_single_search_finds(self) -> None:
        with contextlib.closing(_lib.sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn:
            names = [name for name, in conn.execute('SELECT name FROM persons') if name]
            names += [word for name in names for word in name.split()]
            names += ['Tomas Hartly', 'Margarete Kole', 'Ivan Hartley', 'Van Hartley', 'O Reed', "O'Reed", 'T. E.', 'Томас']
            limit = 4
            together = find.close_names(self.root, conn, names, limit)
        for name in set(names):
            with self.subTest(name):
                alone = find.run_find_sounds_like(self.root, {}, name, limit=limit)
                hits = [(h['id'], h['label'], h['detail']) for h in alone.data.get('hits', [])]
                found = together.get(name, {'people': [], 'more': False})
                self.assertEqual([(p['id'], p['name'], p['years']) for p in found['people']], hits)
                self.assertEqual(found['more'], alone.data.get('more', 0) > 0)

    def test_an_index_that_is_missing_or_old_is_said(self) -> None:
        _rc, _lines, said = self.close('Thomas E. Hartley', '--dry-run')
        self.assertNotIn('search index', said)
        path = self.source(BIBLE)
        path.write_text(path.read_text(encoding='utf-8') + '\nOne more line.\n', encoding='utf-8')
        _rc, lines, said = self.close('Thomas E. Hartley', '--dry-run')
        self.assertEqual(len(lines), 1)
        self.assertIn('The search index is older than some records', said)
        (self.root / '.cache' / 'index.sqlite').unlink()
        rc, _lines, said = self.close('Thomas E. Hartley', '--dry-run')
        self.assertEqual(rc, 0)
        self.assertIn('There is no search index to read', said)

    def test_a_large_archive_costs_no_more_for_each_name(self) -> None:
        """Counted: the names compared, and the files read, for ten more new
        names. Tobias grows with the archive here, and Hartley does not."""
        def cost(root: Path, names: list[str]) -> tuple[int, int, int]:
            compared, scans, match, people = [0], [0], find._match_name, find._sounds_like_candidates

            def counted(*args):
                compared[0] += 1
                return match(*args)

            def scanned(conn):
                scans[0] += 1
                return people(conn)
            with contextlib.closing(_lib.sqlite3.connect(root / '.cache' / 'index.sqlite')) as conn, \
                    mock.patch.object(find, '_match_name', counted), \
                    mock.patch.object(find, '_sounds_like_candidates', scanned), files_opened(root) as opened:
                find.close_names(root, conn, names, 5)
            return compared[0], sum(opened.values()), scans[0]
        costs = {}
        for families in (20, 160):
            root = make_archive(self.tmp / f'families{families}', families, 1)
            index.build_index(root, _lib.load_fha_yaml(root))
            for names in (10, 50):
                costs[families, names] = cost(root, [
                    f'{given} {letter}. Hartley' for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXY'[:names // 2]
                    for given in ('Tobias', 'Thomas')])
        for names in (10, 50):
            self.assertEqual(costs[20, names], costs[160, names], costs)
        self.assertGreater(costs[20, 10][0], 0)


# ── Twice makes nothing twice ────────────────────────────────────────────────

class StoppedAndRunAgainTests(_Case):
    TEXT = (MARRIAGE + CENSUS_RECORD + f'- source: {BIBLE}\n  new_people:\n    boy:\n      name: Orrin Kemp\n'
            '  facts:\n    - {type: birth, value: Orrin was born, role: {child: boy}}\n'
            '  ai_pass: {by: a-model, note: read from the scan}\n')

    def new_since(self, before: dict[str, bytes]) -> tuple[list[str], list[str], list[str]]:
        """What stands in the archive beyond `before`: people, facts, passes."""
        people = sorted(re.sub(r'_p-.*', '', Path(p).name) for p in set(self.files()) - set(before))
        facts = sorted(v for sid in (NOTICE, CENSUS, BIBLE) for v in self.values(sid)
                       if v.encode() not in before[self.source(sid).relative_to(self.root).as_posix()])
        return people, facts, re.findall('by: a-model', self.source(BIBLE).read_text(encoding='utf-8'))

    WHOLE = (['kemp__orrin', 'penrose__nell'],
             ['Nell Penrose lived in Fairview', 'Orrin was born', 'Silas Frost married Nell Penrose in Fairview',
              'Thomas Hartley kept bees'], ['by: a-model'])

    def test_stopped_at_any_write_the_same_command_finishes(self) -> None:
        """Before and after each write, by Ctrl+C, or by a power cut that lets
        nothing be put back."""
        writes = 6                      # the ids, then two people and three sources
        for power_cut in (False, True):
            for stop_at in range(1, writes + 1):
                for after in (False, True):
                    with self.subTest(power_cut=power_cut, stop_at=stop_at, after=after):
                        self.root = self.copy(f'stop{power_cut}{stop_at}{after}')
                        before, path = self.files(), self.drafts(self.TEXT)
                        real, count = claim_file.write_text_exact_atomic, [0]

                        def write(target, text):
                            count[0] += 1
                            if count[0] == stop_at and not after:
                                raise SystemExit if power_cut else KeyboardInterrupt
                            real(target, text)
                            if count[0] == stop_at:
                                raise SystemExit if power_cut else KeyboardInterrupt
                        unlink = mock.patch.object(Path, 'unlink', lambda *a, **k: None) if power_cut \
                            else contextlib.nullcontext()
                        with mock.patch.object(claim_file, 'write_text_exact_atomic', write), unlink:
                            rc, said = self.run_file(path)
                        if not power_cut:
                            all_in = stop_at == writes and after
                            self.assertEqual((rc, 'Stopped' in said), (0, False) if all_in else (1, True), said)
                            # Nobody is left without the facts that name them.
                            for stub in set(self.files()) - set(before):
                                self.assertIn(Path(stub).stem[-12:], ''.join(
                                    self.source(s).read_text(encoding='utf-8') for s in (NOTICE, BIBLE)))
                        rc, said = self.run_file(path)
                        self.assertEqual(rc, 0, said)
                        self.assertEqual(self.new_since(before), self.WHOLE)
                        done = self.files()
                        rc, said = self.run_file(path)
                        self.assertEqual(rc, 0)
                        self.assertIn('Everything in this file is in the archive already', said)
                        self.assertEqual(self.files(), done)

    def test_the_index_catches_up_with_a_stopped_run(self) -> None:
        real = claim_file.write_text_exact_atomic

        def write(target, text):
            if Path(target) == self.source(BIBLE):
                raise KeyboardInterrupt
            real(target, text)
        with mock.patch.object(claim_file, 'write_text_exact_atomic', write):
            rc, said = self.run_file(self.drafts(self.TEXT))
        self.assertEqual(rc, 1)
        self.assertIn('1 record was not reached', said)
        rows = index_table_rows(self.root / '.cache' / 'index.sqlite')
        index.build_index(self.root, _lib.load_fha_yaml(self.root))
        self.assertFalse(index_differences(rows, index_table_rows(self.root / '.cache' / 'index.sqlite')))

    def index_is_right(self) -> None:
        rows = index_table_rows(self.root / '.cache' / 'index.sqlite')
        index.build_index(self.root, _lib.load_fha_yaml(self.root))
        self.assertFalse(index_differences(rows, index_table_rows(self.root / '.cache' / 'index.sqlite')))

    def test_the_index_catches_up_with_a_killed_run(self) -> None:
        """Killed after any write, with no index update. The next run reads
        what the killed one left, whether or not it writes anything itself."""
        class Killed(BaseException):
            pass
        for stop_at in range(2, 7):
            with self.subTest(stop_at=stop_at):
                self.root = self.copy(f'killed{stop_at}')
                path, real, count = self.drafts(self.TEXT), claim_file.write_text_exact_atomic, [0]

                def write(target, text):
                    real(target, text)
                    count[0] += 1
                    if count[0] == stop_at:
                        raise Killed
                with mock.patch.object(claim_file, 'write_text_exact_atomic', write), \
                        mock.patch.object(Path, 'unlink', lambda *a, **k: None), self.assertRaises(Killed):
                    self.run_file(path)
                rc, said = self.run_file(path)
                self.assertEqual(rc, 0, said)
                self.assertIn('The search index had not read', said)
                self.assertIn(_lib.WRITE_THROUGH_DONE_TEXT, said)
                self.assertNotIn('Run `fha index`', said)
                self.index_is_right()
                rc, said = self.run_file(path)          # and then there is nothing left to say
                self.assertNotIn('search index', said)

    def test_close_names_are_said_after_a_killed_run(self) -> None:
        """A killed run says nothing. Whatever it had written, the next run
        says every line about close names, and the one after that none."""
        class Killed(BaseException):
            pass
        case = CloseNamesTests()
        rc, said = self.run_file(self.drafts(case.KEMPS))
        whole = case.kemps(said)
        self.assertEqual((rc, len(whole)), (0, 4), said)
        for stop_at in range(1, 9):                     # the file, five people, two sources
            with self.subTest(stop_at=stop_at):
                self.root = self.copy(f'said{stop_at}')
                path, real, count = self.drafts(case.KEMPS), claim_file.write_text_exact_atomic, [0]

                def write(target, text):
                    real(target, text)
                    count[0] += 1
                    if count[0] == stop_at:
                        raise Killed
                with mock.patch.object(claim_file, 'write_text_exact_atomic', write), \
                        mock.patch.object(Path, 'unlink', lambda *a, **k: None), self.assertRaises(Killed):
                    self.run_file(path)
                rc, said = self.run_file(path)
                self.assertEqual((rc, sorted(case.kemps(said))), (0, sorted(whole)), said)
                rc, said = self.run_file(path)
                self.assertEqual((rc, case.kemps(said)), (0, []), said)

    def test_an_index_that_cannot_catch_up_is_not_called_up_to_date(self) -> None:
        path = self.drafts(CENSUS_RECORD)
        (self.root / '.cache' / 'index.sqlite').unlink()
        for _twice in range(2):
            rc, said = self.run_file(path)
            self.assertEqual(rc, 0)
            self.assertNotIn('up to date', said)
            self.assertIn('Run `fha index`', said)

    def test_the_ids_are_noted_and_every_other_word_is_kept(self) -> None:
        for newline in ('\n', '\r\n'):
            for mark in ('', '\ufeff'):
                with self.subTest(newline=newline, mark=mark):
                    self.root = self.copy(f'notes{len(newline)}{len(mark)}')
                    text = mark + ('# 🐝 the day\'s work\n' + self.TEXT).replace('\n', newline)
                    path = self.drafts(text)
                    self.assertEqual(self.run_file(path)[0], 0)
                    now = path.read_bytes().decode('utf-8')
                    self.assertEqual(len(re.findall(r'\bid: [pc]-', now)), 6)
                    without = re.sub(r'id: [pc]-\w{10}(, |\r?\n *)', '', now)
                    self.assertEqual(without, text)

    def test_nothing_is_written_when_the_ids_cannot_be_noted(self) -> None:
        before = self.files()
        with mock.patch.object(claim_file, 'write_text_exact_atomic', side_effect=PermissionError('read-only')):
            rc, said = self.run_file(self.drafts(self.TEXT))
        self.assertEqual(rc, 3)
        self.assertIn('could not be noted', said)
        self.assertEqual(self.files(), before)

    def test_a_fact_added_to_the_file_later(self) -> None:
        path = self.drafts(MARRIAGE)
        self.run_file(path)
        with path.open('a', encoding='utf-8') as fh:
            fh.write('    - {type: occupation, value: Nell taught school, persons: bride}\n')
        rc, said = self.run_file(path)
        self.assertEqual(rc, 0)
        self.assertIn('1 fact, beside 1 person, 2 facts in already', said)
        self.assertEqual(len(list(self.root.rglob('penrose__nell*'))), 1)

    def test_a_copied_entry_is_not_taken_for_one_that_is_in(self) -> None:
        path = self.drafts(CENSUS_RECORD)
        self.run_file(path)
        entry = path.read_text(encoding='utf-8').split('facts:\n')[1]
        with path.open('a', encoding='utf-8') as fh:
            fh.write(entry.replace('bees', 'geese'))
        rc, said = self.run_file(path)
        self.assertEqual(rc, 3)
        self.assertIn('stands on two entries of this file', said)

    def test_a_fact_the_owner_took_out_does_not_come_back(self) -> None:
        source = self.source(CENSUS)
        path = self.drafts(CENSUS_RECORD)
        before = source.read_bytes()
        self.run_file(path)
        cid = re.search(r'id: (c-\w+)', path.read_text(encoding='utf-8'))[1]
        source.write_bytes(before + f'\nTook out {cid}: these were his brother\'s bees.\n'.encode())
        now = self.files()
        rc, said = self.run_file(path)
        self.assertEqual(rc, 3)
        self.assertIn(f'{cid} is in the archive already, but not on {CENSUS}', said)
        self.assertEqual(self.files(), now)

    def test_a_drafts_file_kept_in_the_archive(self) -> None:
        path = self.root / 'notes' / 'drafts.yaml'
        path.write_text(self.TEXT, encoding='utf-8')
        real = claim_file.write_text_exact_atomic

        def write(target, text):
            if Path(target) != path:
                raise KeyboardInterrupt
            real(target, text)
        with mock.patch.object(claim_file, 'write_text_exact_atomic', write):
            self.assertEqual(self.run_file(path)[0], 1)
        self.assertEqual(self.run_file(path)[0], 0)


# ── One run at a time ────────────────────────────────────────────────────────

# `fha claim new --from-file` in a process of its own. With 'pause' it stops
# before its first write, says so, and goes on when its stdin closes.
_RUN = """
import sys
sys.path.insert(0, sys.argv[1])
import _lib, claim, claim_file
_lib.HEAVY_RUN_POLL_SECONDS = 0.05
real = claim_file.write_text_exact_atomic
def write(target, text):
    claim_file.write_text_exact_atomic = real
    print('paused', flush=True)
    sys.stdin.read()
    real(target, text)
if sys.argv[4:] == ['pause']:
    claim_file.write_text_exact_atomic = write
sys.exit(claim._standalone_main(['new', '--from-file', sys.argv[2], '--root', sys.argv[3]]))
"""
# The lock in another process, until its stdin closes.
_HOLD = """
import sys
sys.path.insert(0, sys.argv[1])
import _lib
with _lib.heavy_run_lock(sys.argv[2], sys.argv[3], name=sys.argv[4]):
    print('held', flush=True)
    sys.stdin.read()
"""


class OneRunAtATimeTests(_Case):
    def hold(self, command: str = 'fha claim new --from-file', name: str = claim.FILE_RUN_LOCK) -> subprocess.Popen:
        holder = self.start(_HOLD, self.root, command, name)
        self.assertEqual(holder.stdout.readline().strip(), 'held')
        return holder

    def lock(self) -> Path:
        return _lib.heavy_run_lock_path(self.root, claim.FILE_RUN_LOCK)

    def start(self, script: str, *args: object) -> subprocess.Popen:
        proc = subprocess.Popen(
            [sys.executable, '-c', script, str(REPO / 'tools'), *map(str, args)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8')

        def end() -> None:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        self.addCleanup(end)
        return proc

    def test_the_same_file_started_twice_makes_nobody_twice(self) -> None:
        """The second is started when the first has worked everything out and
        is about to write. It waits, and then finds everything in."""
        path = self.drafts(MARRIAGE)
        first = self.start(_RUN, path, self.root, 'pause')
        self.assertEqual(first.stdout.readline().strip(), 'paused')
        second = self.start(_RUN, path, self.root)
        self.assertIn('Another fha command is already working on this archive: `fha claim new --from-file`',
                      second.stderr.readline())
        out, err = first.communicate(timeout=60)
        self.assertEqual(first.returncode, 0, out + err)
        out, err = second.communicate(timeout=60)
        self.assertEqual(second.returncode, 0, out + err)
        self.assertIn('Everything in this file is in the archive already', out)
        self.assertEqual(len(list(self.root.rglob('penrose__nell*'))), 1)
        self.assertEqual(self.values(NOTICE).count('Nell Penrose lived in Fairview'), 1)
        self.assertFalse(self.lock().exists())

    def test_with_no_wait_the_second_run_ends_with_nothing_written(self) -> None:
        path, before = self.drafts(MARRIAGE), self.files()
        holder = self.hold()
        rc, said = self.run_file(path, '--no-wait')
        self.assertEqual(rc, 3, said)
        self.assertIn('already working on this archive', said)
        self.assertIn('Nothing was done', said)
        rc, said = self.run_file(path, '--no-wait', '--json')
        self.assertEqual((rc, json.loads(said)['data']['status']), (3, 'busy'))
        self.assertEqual((self.files(), path.read_text(encoding='utf-8')), (before, MARRIAGE))
        self.assertEqual(self.run_file(path, '--dry-run')[0], 0)     # a preview waits for nobody
        holder.communicate(timeout=60)
        self.assertEqual(self.run_file(path, '--no-wait')[0], 0)

    def test_the_lock_of_a_killed_run_is_not_in_the_way(self) -> None:
        holder = self.hold()
        holder.kill()
        holder.communicate(timeout=60)
        self.assertTrue(self.lock().exists())
        rc, said = self.run_file(self.drafts(MARRIAGE), '--no-wait')
        self.assertEqual(rc, 0, said)
        self.assertIn('no longer running', said)
        self.assertFalse(self.lock().exists())

    def test_a_long_build_of_the_site_holds_up_no_filing(self) -> None:
        self.hold('fha site', _lib.HEAVY_RUN_LOCK_NAME)
        rc, said = self.run_file(self.drafts(MARRIAGE), '--no-wait')
        self.assertIn(rc, (0, 1), said)          # 1: the index catches up later, and says so
        self.assertEqual(self.values(NOTICE).count('Nell Penrose lived in Fairview'), 1)

    def test_no_wait_goes_with_a_file(self) -> None:
        rc, said = self.fha('--source', CENSUS, '--type', 'occupation', '--value', 'x', '--no-wait')
        self.assertEqual(rc, 2)
        self.assertIn('--no-wait goes with --from-file', said)


# ── Beside the owner's own edits ─────────────────────────────────────────────

class NotOverSomebodyTests(_Case):
    def test_facts_are_added_to_what_is_there_now(self) -> None:
        path, source = self.drafts(CENSUS_RECORD), self.source(CENSUS)
        with source.open('a', encoding='utf-8', newline='') as fh:
            fh.write('\nHis own line.\n')
        before = source.read_text(encoding='utf-8')
        self.assertEqual(self.run_file(path)[0], 0)
        after = source.read_text(encoding='utf-8')
        added = after[after.index('\n- value: Thomas Hartley kept bees'):]
        added = added[:added.index('```')]
        self.assertEqual(after.replace(added, ''), before)

    def test_a_source_changed_while_it_runs_is_left_alone(self) -> None:
        source, real = self.source(CENSUS), claim_file.write_text_exact_atomic
        path = self.drafts(CENSUS_RECORD)

        def write(target, text):
            if Path(target) == path:
                with source.open('a', encoding='utf-8') as fh:
                    fh.write('\nSaved just now.\n')
            real(target, text)
        with mock.patch.object(claim_file, 'write_text_exact_atomic', write):
            rc, said = self.run_file(path)
        self.assertEqual(rc, 3)
        self.assertIn('was changed while this ran', said)
        self.assertNotIn('kept bees', source.read_text(encoding='utf-8'))
        self.assertEqual(self.run_file(path)[0], 0)
        self.assertIn('Saved just now.', source.read_text(encoding='utf-8'))

    def saved_while_the_people_are_written(self) -> tuple[int, str, Path]:
        """The owner saves the source after its new person was written."""
        source, real = self.source(NOTICE), claim_file.write_text_exact_atomic
        path = self.drafts(MARRIAGE)

        def write(target, text):
            real(target, text)
            if 'penrose__nell' in Path(target).name:
                with source.open('a', encoding='utf-8') as fh:
                    fh.write('\nSaved just now.\n')
        with mock.patch.object(claim_file, 'write_text_exact_atomic', write):
            return *self.run_file(path), path

    def test_a_source_saved_while_its_people_are_written(self) -> None:
        source = self.source(NOTICE)
        rc, said, path = self.saved_while_the_people_are_written()
        self.assertEqual(rc, 3, said)
        self.assertIn(f'{source.name} was changed while this ran', said)
        self.assertIn('taken out again: Nell Penrose.', said)
        self.assertFalse(list(self.root.rglob('penrose__nell*')))
        self.assertIn('Saved just now.', source.read_text(encoding='utf-8'))
        self.assertEqual(self.run_file(path)[0], 0)
        self.assertIn('Saved just now.', source.read_text(encoding='utf-8'))
        self.assertIn('Nell Penrose lived in Fairview', self.values(NOTICE))

    def test_a_person_who_cannot_be_taken_out_again_is_named(self) -> None:
        real = Path.unlink

        def unlink(path, *args, **kw):
            if 'penrose__nell' in path.name:
                raise PermissionError('it is open elsewhere')
            real(path, *args, **kw)
        with mock.patch.object(Path, 'unlink', unlink):
            rc, said, path = self.saved_while_the_people_are_written()
        self.assertEqual(rc, 3)
        stub, = self.root.rglob('penrose__nell*')
        self.assertIn('Nell Penrose was made for it and could not be taken out again', said)
        self.assertIn(stub.name, said)
        self.assertEqual(self.run_file(path)[0], 0)
        self.assertEqual(list(self.root.rglob('penrose__nell*')), [stub])

    def test_a_source_that_does_not_read_waits(self) -> None:
        good = self.source(CENSUS).read_bytes()
        for spoil in (lambda b: b.replace(b'title:', b'title: "', 1), lambda b: b + 'é'.encode('cp1252'),
                      lambda b: b.replace(b'```yaml', b'```yaml\n- [', 1)):
            self.source(CENSUS).write_bytes(spoil(good))
            before = self.source(CENSUS).read_bytes()
            rc, said = self.run_file(self.drafts(CENSUS_RECORD + MARRIAGE.replace('Nell', f'Nell{len(before)}')))
            self.assertEqual(rc, 1, said)
            self.assertIn('1 record waits', said)
            self.assertEqual(self.source(CENSUS).read_bytes(), before)

    def test_two_records_of_one_source(self) -> None:
        rc, _said = self.run_file(self.drafts(CENSUS_RECORD + CENSUS_RECORD.replace('bees', 'geese')))
        self.assertEqual(rc, 0)
        self.assertEqual(self.values(CENSUS)[-2:], ['Thomas Hartley kept bees', 'Thomas Hartley kept geese'])


# ── What it says, and the note of the pass ───────────────────────────────────

class WhatItSaysTests(_Case):
    def test_a_dry_run_shows_everything_and_writes_nothing(self) -> None:
        before, path = self.files(), self.drafts(MARRIAGE)
        rc, said = self.run_file(path, '--dry-run')
        self.assertEqual(rc, 0)
        self.assertIn('new person `bride`: Nell Penrose, F, born about 1850', said)
        self.assertIn('marriage: Silas Frost married Nell Penrose in Fairview', said)
        self.assertIn(f'spouse: Thomas Edward Hartley ({THOMAS}), Nell Penrose (new); date 1871-02; '
                      f'place Fairview ({FAIRVIEW}); at line 3', said)
        self.assertEqual(self.files(), before)
        self.assertEqual(path.read_text(encoding='utf-8'), MARRIAGE)

    def test_json_says_the_same_in_fields(self) -> None:
        rc, said = self.run_file(self.drafts(MARRIAGE + '- source: s-1\n  facts: [{type: census, value: x}]\n'), '--json')
        self.assertEqual(rc, 1)
        data = json.loads(said)['data']
        first, second = data['records']
        self.assertEqual((data['status'], first['status'], second['status']), ('waits', 'written', 'waits'))
        self.assertEqual([p['name'] for p in first['people']], ['Nell Penrose'])
        self.assertTrue(all(f['id'].startswith('c-') and f['new'] for f in first['facts']))
        self.assertEqual(second['why'][0]['line'], second['line'])

    def test_lines_are_those_of_the_file_with_the_ids_noted(self) -> None:
        path = self.drafts(MARRIAGE + '- source: s-1\n  facts: [{type: census, value: x}]\n')
        _rc, said = self.run_file(path)
        line = int(re.search(r"line (\d+): 's-1'", said)[1])
        self.assertIn('s-1', path.read_text(encoding='utf-8').splitlines()[line - 1])

    def test_the_pass_is_noted_once_and_beside_earlier_ones(self) -> None:
        note = '  ai_pass: {by: a-model, date: 2026-07-01, note: "read: twice"}\n'
        for sid in (CENSUS, NOTICE):            # one has passes already, the other has none
            with self.subTest(sid):
                was = _lib.read_record(self.source(sid))['meta'].get('ai_passes') or []
                path = self.drafts(CENSUS_RECORD.replace(CENSUS, sid) + note)
                for _twice in range(2):
                    self.assertEqual(self.run_file(path)[0], 0)
                meta = _lib.read_record(self.source(sid))['meta']
                self.assertEqual(len(meta['ai_passes']), len(was) + 1)
                self.assertEqual({k: str(v) for k, v in meta['ai_passes'][-1].items()}, {
                    'date': '2026-07-01', 'by': 'a-model', 'task': 'claims', 'note': 'read: twice'})
                self.assertLess(list(meta).index('ai_passes'), list(meta).index('created'))


    def test_the_pass_joins_a_list_wherever_its_dashes_stand(self) -> None:
        source = self.source(CENSUS)
        plain = source.read_bytes().decode('utf-8').replace('\r\n', '\n')
        block = re.search(r'^ai_passes:\n(?:[ ].*\n)+', plain, re.M)[0]
        was = _lib.read_record(source)['meta']['ai_passes']
        note = '  ai_pass: {by: a-model, date: 2026-07-01, note: read twice}\n'
        for indent in (0, 2, 4):
            for newline in ('\n', '\r\n'):
                for after in ('', '# his own line\n'):
                    with self.subTest(indent=indent, newline=newline, after=after):
                        moved = re.sub('^  ', ' ' * indent, block, flags=re.M) + after
                        text = plain.replace(block, moved).replace('\n', newline)
                        source.write_bytes(text.encode('utf-8'))
                        rc, said = self.run_file(self.drafts(CENSUS_RECORD + note))
                        self.assertEqual(rc, 0, said)
                        now = source.read_bytes().decode('utf-8')
                        self.assertIn(f'{newline}{" " * indent}- date: \'2026-07-01\'{newline}'
                                      f'{" " * indent}  by: a-model', now)
                        self.assertNotIn('\n', now.replace('\r\n', '') if newline == '\r\n' else '')
                        passes = _lib.read_record(source)['meta']['ai_passes']
                        self.assertEqual((passes[:-1], passes[-1]['note']), (was, 'read twice'))
                        self.assertIn('Thomas Hartley kept bees', self.values(CENSUS))

    def test_a_pass_with_a_note_typed_inside_it_is_not_split(self) -> None:
        source = self.source(CENSUS)
        text = _lib.read_text_exact(source)
        first = re.search(r'^  - date: .*\n', text, re.M)
        for dash in ('  - ', '- '):
            with self.subTest(dash):
                before = text[:first.start()] + f"{dash}date: 2026-01-01\n# Ada checked this one\n{' ' * len(dash)}by: his-own\n" \
                    + re.sub(r'\A(?:  .*\n)+', '', text[first.start():])
                _lib.write_text_exact_atomic(source, before)
                self.assertEqual(len(_lib.read_record(source)['meta']['ai_passes']), 1)
                rc, said = self.run_file(self.drafts(CENSUS_RECORD + '  ai_pass: {by: a-model}\n'))
                self.assertEqual((rc, _lib.read_text_exact(source)), (3, before), said)
                self.assertIn('would not read as it does now', said)


# ── A couple who are close family ────────────────────────────────────────────

class CoupleOrFamilyTests(_Case):
    """A marriage that only lists two people makes them the couple. Nobody
    ends up married to a recorded parent, child, brother or sister without a
    line that says so."""
    PEOPLE = '  new_people:\n    father: {name: Ellis Reed}\n    girl: {name: Nell Reed}\n'
    MARRIED = '    - {type: marriage, value: Married, persons: [girl, father]}\n'
    FIRST = f'- source: {BIBLE}\n{PEOPLE}  facts:\n{MARRIED}'
    HER_BIRTH = (f'- source: {CENSUS}\n  facts:\n    - {{type: birth, value: Born, '
                 f'role: {{child: {BIBLE}/girl, parent: {BIBLE}/father}}}}\n')

    def both_ways(self, path: Path) -> tuple[int, str]:
        """The preview, then the run: the same records wait, for the same reasons."""
        waits = []
        for more in (['--dry-run'], []):
            rc, said = self.run_file(path, *more, '--json')
            waits.append((rc, [(r['source_id'], [re.sub('line [0-9]+|[pc]-[0-9a-z]{10}', '', w['text']) for w in r['why']])
                               for r in json.loads(said)['data']['records']]))
        self.assertEqual(*waits)
        return rc, said

    def mend(self, path: Path, old: str, new: str) -> None:
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding='utf-8')

    def test_a_stopped_run_is_finished_when_a_marriage_only_lists_two(self) -> None:
        path, real, count = self.drafts(CENSUS_RECORD + self.FIRST), claim_file.write_text_exact_atomic, [0]

        def write(target, text):
            real(target, text)
            count[0] += 1
            if count[0] == 1:                           # the ids are noted, and nothing else is written
                raise KeyboardInterrupt
        with mock.patch.object(claim_file, 'write_text_exact_atomic', write):
            self.run_file(path)
        self.assertIn('id: c-', path.read_text(encoding='utf-8'))
        rc, said = self.run_file(path)
        self.assertEqual(rc, 0, said)
        self.assertEqual(self.values(BIBLE).count('Married'), 1)

    def test_a_birth_with_a_mistake_in_it_counts(self) -> None:
        for good, wrong in (('value: Born', 'value: Born, date: 1871-13'), ('value: Born', 'value: Born, dat: 1871'),
                            ('type: birth', 'type: brith'), ('type: birth', 'tpye: birth'), ('role:', 'rolle:'),
                            ('parent:', 'parnet:'), (CENSUS, 's-4f5f215e61'), ('facts:', 'fatcs:')):
            with self.subTest(wrong):
                self.root = self.copy(f'mistake{abs(hash(wrong))}')
                before = self.files()
                path = self.drafts(self.FIRST + self.HER_BIRTH.replace(good, wrong))
                rc, said = self.both_ways(path)
                self.assertEqual((rc, self.files()), (3, before), said)
                self.assertIn('is recorded as a parent of Nell Reed', said)
                self.assertIn('(line 9)', said)         # where it says so, since that fact has no id yet
                self.mend(path, 'persons: [girl, father]', 'role: {spouse: girl, parent: father}')
                self.mend(path, wrong, good)
                rc, said = self.run_file(path)
                self.assertEqual(rc, 0, said)
                self.assertNotIn('Nothing was held back', said)

    def test_a_birth_that_names_a_later_record_counts(self) -> None:
        path = self.drafts(self.HER_BIRTH + self.FIRST)
        rc, said = self.both_ways(path)
        self.assertEqual(rc, 3, said)
        self.assertIn('is recorded as a parent of', said)

    def married(self) -> tuple[Path, str, str, str]:
        """The marriage is in, by an earlier run. The file, and the ids."""
        path = self.drafts(self.FIRST)
        self.assertEqual(self.run_file(path)[0], 0)
        text = path.read_text(encoding='utf-8')
        return (path, *(re.search(rf'{before}id: (\S+),', text)[1] for before in ('girl: {', 'father: {', '- {')))

    def test_a_birth_after_the_marriage_went_in_is_said(self) -> None:
        path, girl, father, marriage = self.married()
        with path.open('a', encoding='utf-8') as fh:
            fh.write(self.HER_BIRTH)
        rc, said = self.both_ways(path)
        self.assertEqual(rc, 0, said)
        birth, = [r for r in json.loads(said)['data']['records'] if r['source_id'] == CENSUS]
        note, = [n for n in birth['notes'] if 'Nothing was held back' in n['text']]
        self.assertEqual(note['line'], birth['facts'][0]['line'])
        for word in (girl, father, marriage, birth['facts'][0]['id'], 'is recorded as a parent of Nell Reed'):
            self.assertIn(word, note['text'])
        self.assertIn(note['text'], self.run_file(path)[1])         # as long as it stands, also after a killed run
        self.take_the_advice(note['text'])
        self.assertNotIn('Nothing was held back', self.run_file(path)[1])

    def take_the_advice(self, said: str) -> None:
        """Run the command a warning prints, as it stands."""
        command, out = re.search(r'`[^`]*(claim c-\w{10} --[^`]*)`', said)[1], io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = claim._standalone_main([*shlex.split(command)[1:], '--root', str(self.root)])
        self.assertEqual(rc, 0, f'{command}\n{out.getvalue()}')

    def test_the_command_of_the_warning_runs_as_it_stands(self) -> None:
        """Whoever else has a part keeps it, whichever words the marriage uses."""
        married = {
            'a witness': f'type: marriage, role: {{spouse: [girl, father], witness: {THOMAS}}}',
            'other words': f'type: divorce, role: {{husband: father, wife: girl, informant: [father, {FRANCES}]}}',
            'her mother': f'type: marriage, role: {{spouse: [girl, father], mother: {FRANCES}}}',
            'one with no part': f'type: marriage, role: {{spouse: [girl, father]}}, persons: [girl, father, {AMY}]',
            'he is a witness too': f'type: marriage, role: {{spouse: [girl, father], officiant: [father, {THOMAS}]}}',
            'a relationship': 'type: relationship, role: {spouse: [girl, father]}'}
        ties = {'parent': '{type: birth, value: Born, role: {child: GIRL, parent: FATHER}}',
                'sibling': '{type: relationship, subtype: biological, value: One family, role: {sibling: [GIRL, FATHER]}}'}
        for n, ((what, marriage), (tie, fact)) in enumerate(itertools.product(married.items(), ties.items())):
            with self.subTest(what, tie=tie):
                self.root = self.copy(f'advice{n}')
                path = self.drafts(f'- source: {BIBLE}\n{self.PEOPLE}  facts:\n    - {{value: Married, {marriage}}}\n')
                self.assertEqual(self.run_file(path)[0], 0)
                ids = dict(re.findall(r'(girl|father): \{id: (\S+),', path.read_text(encoding='utf-8')))
                there, = [c for c in _lib.claims_in_text(_lib.read_text_exact(self.source(BIBLE))) if c['value'] == 'Married']
                more = self.drafts(f'- source: {CENSUS}\n  facts:\n    - ' + fact.replace(
                    'GIRL', ids['girl']).replace('FATHER', ids['father']) + '\n', 'more.yaml')
                rc, said = self.run_file(more)
                self.assertEqual((rc, said.count('Nothing was held back')), (0, 1), said)
                self.take_the_advice(said)
                self.assertNotIn('Nothing was held back', self.run_file(more)[1])
                now, = [c for c in _lib.claims_in_text(_lib.read_text_exact(self.source(BIBLE))) if c['id'] == there['id']]
                for pid in (THOMAS, FRANCES):           # nobody else gained or lost a part
                    self.assertEqual(*([word for word, who in c['roles'].items() if pid in str(who)] for c in (there, now)))

    def test_a_marriage_that_names_somebody_without_an_id_gets_a_sentence(self) -> None:
        _path, girl, father, marriage = self.married()
        source = self.source(BIBLE)
        text = _lib.read_text_exact(source)
        at = text.index(marriage)
        head, tail = text[:at], text[at:]
        source.write_text(head + tail.replace('  roles:\n', '  roles:\n    witness: ["Somebody Else"]\n', 1), encoding='utf-8')
        index.build_index(self.root, _lib.load_fha_yaml(self.root))
        rc, said = self.run_file(self.drafts(self.HER_BIRTH.replace(f'{BIBLE}/girl', girl).replace(
            f'{BIBLE}/father', father), 'more.yaml'))
        self.assertEqual(rc, 0, said)
        self.assertIn(f'say who did in {marriage} by hand', said)
        self.assertNotIn(f'claim {marriage} --', said)

    def test_a_misspelled_sibling_is_a_mistake(self) -> None:
        fact = (f'- source: {CENSUS}\n  facts:\n    - {{type: relationship, subtype: biological, value: One family, '
                f'role: {{WORD: [{BIBLE}/girl, {BIBLE}/father]}}}}\n')
        before = self.files()
        for word in ('sibbling', 'siblings', 'brother', 'sisters', 'brohter'):
            with self.subTest(word):
                rc, said = self.both_ways(self.drafts(self.FIRST + fact.replace('WORD', word)))
                self.assertEqual((rc, self.files()), (3, before), said)
                self.assertIn('--role sibling:', said)
                self.assertIn('as siblings, so say who married', said)

    def test_a_mistake_counts_beside_a_good_fact_of_its_record(self) -> None:
        birth = f'{{type: birth, value: Born, dat: 1871, role: {{child: {BIBLE}/girl, parent: {BIBLE}/father}}}}'
        good = f'{{type: residence, value: Here, persons: [{THOMAS}]}}'
        for facts in (f'[{good}, {birth}]', f'[{birth}, {good}]', f'\n    - {good}\n    - {birth}',
                      f'\n    - {birth}\n    - {good}'):
            with self.subTest(facts):
                rc, said = self.both_ways(self.drafts(f'{self.FIRST}- source: {CENSUS}\n  facts: {facts}\n'))
                self.assertEqual(rc, 3, said)
                self.assertIn('is recorded as a parent of Nell Reed', said)

    def test_a_marriage_that_is_in_counts_while_its_record_waits(self) -> None:
        """Its record has gained a fact with a mistake, and there is no index to ask."""
        path, girl, father, _marriage = self.married()
        birth = self.HER_BIRTH.replace(f'{BIBLE}/girl', girl).replace(f'{BIBLE}/father', father)
        with path.open('a', encoding='utf-8') as fh:
            fh.write('    - {type: residence, value: Here, dat: 1871}\n' + birth)
        (self.root / '.cache' / 'index.sqlite').unlink()
        rc, said = self.both_ways(path)
        self.assertEqual(rc, 1, said)
        self.assertIn('has the two as a couple', said)

    def test_a_couple_of_the_archive_is_said_too(self) -> None:
        """Their marriage is in no record of this file, only in the index."""
        _path, girl, father, marriage = self.married()
        facts = {
            'parent of': f'{{type: birth, value: Born, role: {{child: {girl}, father: {father}}}}}',
            'both recorded as children of': f'{{type: birth, value: Born, role: {{child: {girl}, parent: {AMY}}}}}\n'
                            f'    - {{type: birth, value: Born too, role: {{child: {father}, parent: {AMY}}}}}',
            'as siblings': f'{{type: relationship, subtype: biological, value: Of one family, '
                           f'role: {{sibling: [{girl}, {father}]}}}}'}
        for n, (says, fact) in enumerate(facts.items()):
            with self.subTest(says):
                rc, said = self.run_file(self.drafts(f'- source: {CENSUS}\n  facts:\n    - {fact}\n', f'{n}.yaml'),
                                         '--dry-run')
                self.assertEqual(rc, 0, said)
                self.assertEqual(said.count('Nothing was held back'), 1, said)
                self.assertIn(says, said)
                self.assertIn(marriage, said)

    def test_a_couple_who_are_no_family_or_never_married_are_not_named(self) -> None:
        path, girl, father, _marriage = self.married()
        with path.open('a', encoding='utf-8') as fh:
            fh.write(f'- source: {CENSUS}\n  facts:\n'
                     f'    - {{type: birth, value: A child, role: {{child: {THOMAS}, parent: [{girl}, {father}]}}}}\n'
                     f'    - {{type: birth, value: Not his, negated: true, role: {{child: {girl}, parent: {father}}}}}\n')
        rc, said = self.run_file(path)
        self.assertEqual(rc, 0, said)
        self.assertNotIn('Nothing was held back', said)

    def test_what_is_said_of_either_of_the_two_counts(self) -> None:
        """Brother and sister, by the birth of each on a record of its own."""
        for pair in ('girl, father', 'father, girl'):
            births = [f'- source: {sid}\n  facts:\n    - {{type: birth, value: Born, '
                      f'role: {{child: {BIBLE}/{who}, parent: {THOMAS}}}}}\n'
                      for sid, who in ((CENSUS, 'girl'), (NOTICE, 'father'))]
            rc, said = self.both_ways(self.drafts(self.FIRST.replace('girl, father', pair) + ''.join(births)))
            self.assertEqual(rc, 3, said)
            self.assertIn('are both recorded as children of', said)

    def test_a_record_waits_with_the_earlier_one_of_its_source(self) -> None:
        text = (f'- source: {BIBLE}\n{self.PEOPLE}  facts:\n    - {{type: residence, value: Here, persons: [girl]}}\n'
                f'- source: {CENSUS}\n  facts:\n    - {{type: marriage, value: Married, '
                f'persons: [{BIBLE}/girl, {BIBLE}/father]}}\n' + CENSUS_RECORD
                + self.HER_BIRTH.replace(CENSUS, NOTICE))
        path = self.drafts(text)
        rc, said = self.both_ways(path)
        self.assertEqual(rc, 1, said)
        first, second = [r for r in json.loads(said)['data']['records'] if r['source_id'] == CENSUS]
        self.assertEqual([r['status'] for r in (first, second)], ['waits', 'waits'])
        self.assertIn(f'line {first["line"]}', second['why'][0]['text'])
        self.assertNotIn('was changed while this ran', said)
        self.mend(path, f'persons: [{BIBLE}/girl, {BIBLE}/father]',
                  f'role: {{spouse: {BIBLE}/girl, parent: {BIBLE}/father}}')
        rc, said = self.run_file(path)
        self.assertEqual(rc, 0, said)
        self.assertEqual(self.values(CENSUS)[-2:], ['Married', 'Thomas Hartley kept bees'])

    def test_many_marriages_of_one_couple_are_asked_about_once(self) -> None:
        """What is gone through does not grow with the square of the records."""
        real, seen = _lib.claim_owed_relationship_entries, {}
        for records in (5, 20):
            count = [0]

            def owed(*args, **kw):
                count[0] += 1
                return real(*args, **kw)
            marriage = '    - {type: marriage, value: Married, persons: [%s, %s]}\n' % (THOMAS, 'p-6f7g8h9jka')
            sources = [p for p in _lib.walk_files(self.root / 'sources', suffix='.md')
                       if '```yaml' in p.read_text(encoding='utf-8')]
            text = ''.join(f'- source: {sources[n % len(sources)].stem[-12:]}\n  facts:\n{marriage}'
                           for n in range(records))
            with mock.patch.object(claim_file, 'claims_in_text', lambda _text: []), \
                    mock.patch.object(claim, 'claims_in_text', lambda _text: []), \
                    mock.patch.object(_lib, 'claim_owed_relationship_entries', owed):
                rc, said = self.run_file(self.drafts(text), '--dry-run')
            seen[records] = count[0]
        self.assertLessEqual(seen[20], 4 * seen[5] + 4, seen)


# ── One look, one index update ───────────────────────────────────────────────

class OneLookTests(unittest.TestCase):
    """What one run looks through is counted for 1, 10 and 50 records, in a
    small archive and in one eight times as large."""

    @staticmethod
    def drafts(records: range, families: int) -> str:
        return ''.join(f"""\
- source: {source_id(n)}
  new_people:
    bride: {{name: Nell{n} Lindqvist{n}, sex: F}}
  facts:
    - {{type: marriage, value: They married, persons: [{person_id(n % families, 2)}, bride], place_text: Fairview}}
    - {{type: residence, value: At Fairview, persons: [{person_id(n % families, 0)}]}}
""" for n in records)

    def count(self, root: Path, families: int, records: range) -> tuple[int, collections.Counter, int]:
        folders, calls, real = [0], collections.Counter(), os.scandir

        def scandir(path='.'):
            folders[0] += not isinstance(path, int) and str(path).startswith(str(root))
            return real(path)

        def counted(module, name):
            func = getattr(module, name)

            def call(*args, **kw):
                calls[name] += 1
                return func(*args, **kw)
            return mock.patch.object(module, name, call)
        drafts = root.parent / 'drafts.yaml'
        drafts.write_text(self.drafts(records, families), encoding='utf-8')
        with contextlib.ExitStack() as stack:
            for patch in (mock.patch.object(os, 'scandir', scandir), counted(index, 'update_index'),
                          counted(claim_file, 'scan_ids_in_tree'), counted(claim_file, 'find_people_by_name'),
                          counted(claim_file, 'open_index_quietly'), counted(claim_file, 'read_places_registry'),
                          contextlib.redirect_stdout(io.StringIO())):
                stack.enter_context(patch)
            opened = stack.enter_context(files_opened(root))
            rc = claim._standalone_main(['new', '--from-file', str(drafts), '--root', str(root)])
        self.assertEqual(rc, 0)
        return folders[0], calls, sum(opened.values())

    def test_the_archive_is_gone_through_once(self) -> None:
        folders, opened = {}, {}
        for families, sources in ((20, 60), (160, 480)):
            for records in (1, 10, 50):
                with tempfile.TemporaryDirectory() as tmp:
                    root = make_archive(Path(tmp) / 'archive', families, sources)
                    for path in root.rglob('*'):        # nothing saved just now, so the scans can keep it
                        if path.is_file():
                            os.utime(path, (1_700_000_000, 1_700_000_000))
                    index.build_index(root, _lib.load_fha_yaml(root))
                    # The first run after a rebuild reads each file once, for the next to keep.
                    self.count(root, families, range(59, 60))
                    size = (families, records)
                    folders[size], calls, opened[size] = self.count(root, families, range(records))
                self.assertEqual(calls, dict.fromkeys(calls, 1), size)
                self.assertEqual(len(calls), 5)
        self.assertEqual(len(set(folders.values())), 1, folders)
        for records in (1, 10, 50):     # as many files opened in the large archive as in the small one
            self.assertLessEqual(abs(opened[160, records] - opened[20, records]), 5, opened)


if __name__ == '__main__':
    unittest.main()
