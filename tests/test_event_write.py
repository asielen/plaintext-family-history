"""
test_event_write.py - writing event records (SPEC §15a, TOOLING §3e; plan 20 step 4).

An owner who decides Ada and Ben's wedding deserves one record should be able
to start it with one command, add the newspaper notice to it later, tell its
story once, and see the report offer the weddings and reunions the records
already point at. These tests cover `fha event new|add|remove|edit|note|
edit-note`, the report's event candidates, `fha confirm event` (promote and
dismiss), `fha confirm draft <e-id>` and `fha find --kind event`. Each builds a
tiny archive in a temporary folder.
"""

from __future__ import annotations

import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import confirm  # noqa: E402
import event  # noqa: E402
import fha  # noqa: E402
import find  # noqa: E402
import index as index_mod  # noqa: E402
import report  # noqa: E402
from _lib import (  # noqa: E402
    SUBJECTS_LIST, SUBJECTS_NONE, event_candidates, load_fha_yaml, load_not_events,
    read_event,
)

ADA, BEN, CARA, DAN = ('p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc', 'p-dddddddddd')
FAIRVIEW = 'l-1111111111'
NOTICE, BIBLE, LETTER = 's-1111111111', 's-2222222222', 's-3333333333'
WED_NOTICE, WED_BIBLE, REUNION, BIRTH = (
    'c-1111111111', 'c-2222222222', 'c-3333333333', 'c-4444444444')
OTHER = 'e-9999999999'


def _claim(cid: str, ctype: str, persons: list[str], date: str, *, subtype: str = '',
           status: str = 'accepted') -> str:
    sub = f'  subtype: {subtype}\n' if subtype else ''
    return (f'- id: {cid}\n  type: {ctype}\n{sub}  value: {ctype} of the family\n'
            f'  persons: [{", ".join(persons)}]\n  date: {date}\n  status: {status}\n'
            '  reviewed: 2026-01-01\n')


def _source(sid: str, title: str, claims: str) -> str:
    return (f'---\nid: {sid}\naliases: [{sid}]\ntitle: {title}\nsource_type: note\n---\n\n'
            f'## Claims\n```yaml\n{claims}```\n')


class _Archive(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._conns: list[sqlite3.Connection] = []
        self.root = Path(self._tmp.name)
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
        (self.root / 'people').mkdir()
        (self.root / 'places').mkdir()
        (self.root / 'places' / 'places.yaml').write_text(
            f'- id: {FAIRVIEW}\n  name: Fairview\n', encoding='utf-8')
        (self.root / 'sources' / 'notes').mkdir(parents=True)
        for pid, name in ((ADA, 'Ada Hartley'), (BEN, 'Ben Hartley'),
                          (CARA, 'Cara Hartley'), (DAN, 'Dan Hartley')):
            first, last = name.lower().split()
            (self.root / 'people' / f'{last}__{first}_{pid}.md').write_text(
                f'---\nid: {pid}\nname: {name}\nliving: false\ntier: stub\n---\n\n# {name}\n',
                encoding='utf-8')
        self._write_source(NOTICE, 'Marriage notice',
                           _claim(WED_NOTICE, 'event', [ADA, BEN, CARA], '1871-02-15',
                                  subtype='wedding')
                           + _claim(REUNION, 'event', [ADA, BEN, DAN], '1890',
                                    subtype='reunion'))
        self._write_source(BIBLE, 'Family bible',
                           _claim(WED_BIBLE, 'marriage', [ADA, BEN, CARA], '1871-02-15')
                           + _claim(BIRTH, 'birth', [DAN], '1872-03-01'))
        self._write_source(LETTER, 'A letter', '')

    def tearDown(self) -> None:
        for conn in self._conns:
            conn.close()
        self._tmp.cleanup()

    def _write_source(self, sid: str, title: str, claims: str) -> None:
        (self.root / 'sources' / 'notes' / f'{title.lower().replace(" ", "-")}_{sid}.md'
         ).write_text(_source(sid, title, claims), encoding='utf-8')

    def build(self) -> sqlite3.Connection:
        index_mod.build_index(self.root, load_fha_yaml(self.root))
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        self._conns.append(conn)
        return conn

    def new(self, **kw):
        args = dict(title='Hartley wedding', kind='wedding', subjects=f'{ADA},{BEN}')
        args.update(kw)
        return event.run_event_new(self.root, **args)

    def event_files(self) -> list[Path]:
        return sorted((self.root / 'events').glob('*.md')) if (self.root / 'events').is_dir() else []

    def other_event(self, claims: list[str]) -> Path:
        (self.root / 'events').mkdir(exist_ok=True)
        path = self.root / 'events' / f'old-wedding_{OTHER}.md'
        lines = ''.join(f'  - "[[{c}]]"\n' for c in claims)
        path.write_text(
            f'---\nid: {OTHER}\naliases:\n  - {OTHER}\ntitle: Old wedding\nkind: wedding\n'
            f'subjects:\n  - "[[{ADA}|Ada Hartley]]"\nclaims:\n{lines}created: 2026-11-29\n'
            '---\n\n## Story\n\n## Notes\n', encoding='utf-8')
        return path


class EventNewTests(_Archive):
    def test_new_writes_the_record_with_claim_people_and_sources(self) -> None:
        result = self.new(date='1871-02-15', place=FAIRVIEW, claims=[WED_NOTICE],
                          people=[DAN])
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        [path] = self.event_files()
        eid = result.data['event_id']
        self.assertEqual(path.name, f'hartley-wedding_{eid}.md')
        text = path.read_text(encoding='utf-8')
        keys = [ln.split(':')[0] for ln in text.split('---')[1].splitlines()
                if ln and not ln.startswith(' ')]
        self.assertEqual(keys, ['id', 'aliases', 'title', 'kind', 'date', 'place',
                                'subjects', 'people', 'sources', 'claims', 'created'])
        self.assertIn(f'"[[{ADA}|Ada Hartley]]"', text)
        self.assertIn(f'"[[{FAIRVIEW}|Fairview]]"', text)
        self.assertIn(f'"[[{NOTICE}|Marriage notice]]"', text)
        self.assertIn(f'"[[{WED_NOTICE}]]"', text)
        self.assertIn('yours to write', text)
        self.assertIn('## Story', text)
        self.assertIn('## Notes', text)
        ev = read_event(path)
        self.assertEqual(ev.subjects_form, SUBJECTS_LIST)
        self.assertEqual(ev.subjects, [ADA, BEN])
        # Subjects first, then the hand-named guest, then the claim's own people.
        self.assertEqual(ev.people, [ADA, BEN, DAN, CARA])
        self.assertEqual(ev.sources, [NOTICE])
        self.assertEqual(ev.claims, [WED_NOTICE])

    def test_group_event_says_none(self) -> None:
        result = self.new(title='Reunion', kind='reunion', subjects='none', people=[ADA, DAN])
        self.assertEqual(result.data['status'], 'ok')
        ev = read_event(self.event_files()[0])
        self.assertEqual(ev.subjects_form, SUBJECTS_NONE)
        self.assertEqual(ev.people, [ADA, DAN])

    def test_title_with_no_latin_letters_names_the_file_event(self) -> None:
        # A record titled in another alphabet must not be filed as a "source".
        result = self.new(title='Свадьба')
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        self.assertEqual(self.event_files()[0].name, f'event_{result.data["event_id"]}.md')

    def test_refusals_write_nothing(self) -> None:
        cases = {
            'wedding with none': dict(subjects='none'),
            'no subjects': dict(subjects=''),
            'unknown person': dict(subjects='p-zzzzzzzzzz'),
            'bad date': dict(date='Feb 1871'),
            'unknown place': dict(place='l-zzzzzzzzzz'),
            'unknown claim': dict(claims=['c-zzzzzzzzzz']),
            'blank title': dict(title='  '),
        }
        for label, kw in cases.items():
            with self.subTest(label):
                result = self.new(**kw)
                self.assertFalse(result.ok)
                self.assertEqual(self.event_files(), [])

    def test_claim_already_on_another_event_is_refused_by_name(self) -> None:
        self.other_event([WED_NOTICE])
        result = self.new(claims=[WED_NOTICE])
        self.assertFalse(result.ok)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('Old wedding', text)
        self.assertIn(OTHER, text)

    def test_dry_run_writes_nothing(self) -> None:
        result = self.new(dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertEqual(self.event_files(), [])
        self.assertIn('title: Hartley wedding', '\n'.join(m.text for m in result.messages))

    def test_obsidian_mode_writes_person_links_as_file_names(self) -> None:
        (self.root / 'fha.yaml').write_text(
            'roots:\n  documents: documents\nlinks: obsidian\n', encoding='utf-8')
        eid = self.new(people=[DAN]).data['event_id']
        text = self.event_files()[0].read_text(encoding='utf-8')
        self.assertIn(f'[[hartley__ada_{ADA}|Ada Hartley]]', text)
        event.run_event_add(self.root, eid, people=[CARA])
        text = self.event_files()[0].read_text(encoding='utf-8')
        self.assertIn(f'[[hartley__cara_{CARA}|Cara Hartley]]', text)
        self.assertEqual(read_event(self.event_files()[0]).people, [ADA, BEN, DAN, CARA])

    def test_cli_new(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = fha.main(['event', 'new', '--root', str(self.root), '--title', 'Hartley wedding',
                           '--kind', 'wedding', '--subjects', f'{ADA},{BEN}',
                           '--claim', WED_NOTICE])
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertEqual(len(self.event_files()), 1)


class EventMembershipTests(_Archive):
    def setUp(self) -> None:
        super().setUp()
        result = self.new(people=[DAN], sources=[LETTER])
        self.eid = result.data['event_id']
        self.path = self.event_files()[0]

    def test_add_claim_adds_its_people_and_source(self) -> None:
        result = event.run_event_add(self.root, self.eid, claims=[WED_NOTICE])
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        ev = read_event(self.path)
        self.assertEqual(ev.claims, [WED_NOTICE])
        self.assertEqual(ev.people, [ADA, BEN, DAN, CARA])
        self.assertEqual(ev.sources, [LETTER, NOTICE])
        again = event.run_event_add(self.root, self.eid, claims=[WED_NOTICE])
        self.assertEqual(again.data['status'], 'already')

    def test_add_claim_on_another_event_is_refused(self) -> None:
        self.other_event([WED_BIBLE])
        before = self.path.read_text(encoding='utf-8')
        result = event.run_event_add(self.root, self.eid, claims=[WED_BIBLE])
        self.assertFalse(result.ok)
        self.assertIn('Old wedding', ' '.join(m.text for m in result.messages))
        self.assertEqual(self.path.read_text(encoding='utf-8'), before)

    def test_remove_claim_keeps_people_and_sources(self) -> None:
        event.run_event_add(self.root, self.eid, claims=[WED_NOTICE])
        result = event.run_event_remove(self.root, self.eid, claims=[WED_NOTICE])
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        ev = read_event(self.path)
        self.assertEqual(ev.claims, [])
        self.assertEqual(ev.people, [ADA, BEN, DAN, CARA])
        self.assertEqual(ev.sources, [LETTER, NOTICE])

    def test_remove_one_person_or_source(self) -> None:
        self.assertEqual(event.run_event_remove(self.root, self.eid, people=[DAN]).data['status'], 'ok')
        self.assertEqual(event.run_event_remove(self.root, self.eid, sources=[LETTER]).data['status'], 'ok')
        ev = read_event(self.path)
        self.assertEqual(ev.people, [ADA, BEN])
        self.assertEqual(ev.sources, [])

    def test_remove_a_subject_from_people_is_refused(self) -> None:
        result = event.run_event_remove(self.root, self.eid, people=[ADA])
        self.assertFalse(result.ok)
        self.assertEqual(read_event(self.path).people, [ADA, BEN, DAN])

    def test_remove_missing_entry_is_not_found(self) -> None:
        result = event.run_event_remove(self.root, self.eid, people=[CARA])
        self.assertEqual(result.data['status'], 'not-found')

    def test_hand_edits_survive(self) -> None:
        text = self.path.read_text(encoding='utf-8').replace(
            'people:\n', 'people:   # everyone at the church\n')
        self.path.write_text(text, encoding='utf-8')
        event.run_event_add(self.root, self.eid, people=[CARA])
        self.assertIn('people:   # everyone at the church', self.path.read_text(encoding='utf-8'))
        self.assertEqual(read_event(self.path).people, [ADA, BEN, DAN, CARA])

    def test_add_claim_naming_a_merged_persons_survivor_adds_no_twin(self) -> None:
        # Dan's old duplicate record, merged into him, is the one the owner
        # listed by hand. A claim naming Dan must not list him a second time.
        old = 'p-eeeeeeeeee'
        (self.root / 'people' / f'hartley__old_{old}.md').write_text(
            f'---\nid: {old}\nname: Old Dan\nstatus: merged\nmerged_into: {DAN}\n'
            'living: false\ntier: stub\n---\n', encoding='utf-8')
        text = self.path.read_text(encoding='utf-8')
        self.assertIn(f'"[[{DAN}|Dan Hartley]]"', text)
        self.path.write_text(text.replace(f'"[[{DAN}|Dan Hartley]]"', f'"[[{old}|Old Dan]]"'),
                             encoding='utf-8')
        result = event.run_event_add(self.root, self.eid, claims=[REUNION])
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        ev = read_event(self.path)
        self.assertEqual(ev.claims, [REUNION])
        self.assertEqual(ev.people, [ADA, BEN, old])

    def test_dry_run_add_writes_nothing(self) -> None:
        before = self.path.read_text(encoding='utf-8')
        result = event.run_event_add(self.root, self.eid, claims=[WED_NOTICE], dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertEqual(self.path.read_text(encoding='utf-8'), before)


class EventProseTests(_Archive):
    def setUp(self) -> None:
        super().setUp()
        self.eid = self.new().data['event_id']
        self.path = self.event_files()[0]

    def test_edit_and_note_story(self) -> None:
        story = f'Ada married Ben in the spring [[{NOTICE}]].'
        result = event.run_event_edit(self.root, self.eid, 'story', text=story)
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        self.assertEqual(read_event(self.path).story, story)
        event.run_event_note(self.root, self.eid, 'notes', 'The license is still to find.')
        event.run_event_note(self.root, self.eid, 'notes', 'Ask the county.')
        self.assertEqual(read_event(self.path).notes,
                         'The license is still to find.\n\nAsk the county.')
        event.run_event_edit_note(self.root, self.eid, 'notes', 'Ask the county.',
                                  'Ask the county clerk.')
        self.assertIn('Ask the county clerk.', read_event(self.path).notes)
        self.assertEqual(read_event(self.path).story, story)

    def test_replacing_a_private_fence_warns(self) -> None:
        event.run_event_edit(self.root, self.eid, 'story',
                             text='Public. <!-- private -->Hidden.<!-- /private -->')
        result = event.run_event_edit(self.root, self.eid, 'story', text='Public only.')
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(any(m.level == 'warning' for m in result.messages))

    def test_edit_note_that_drops_a_private_fence_warns(self) -> None:
        # `fha person edit-note`'s twin: rewording a private note so its
        # markers fall out must say so, or the note could publish.
        private = '<!-- private -->Cousin Mae was ill.<!-- /private -->'
        event.run_event_note(self.root, self.eid, 'notes', private)
        result = event.run_event_edit_note(self.root, self.eid, 'notes', private,
                                           'Cousin Mae was ill.')
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(any(m.level == 'warning' and 'private' in m.text
                            for m in result.messages))
        unbalanced = event.run_event_edit_note(self.root, self.eid, 'notes',
                                               'Cousin Mae was ill.', 'See [[s-1111111111.')
        self.assertEqual(unbalanced.exit_code, 1)

    def test_accept_ai_draft_in_story(self) -> None:
        event.run_event_edit(self.root, self.eid, 'story',
                             text='They married. [[s-1111111111]]\n'
                                  '<!-- AI-DRAFT 2026-11-29 model -->')
        result = confirm.run_accept_draft(self.root, person_id=self.eid)
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        self.assertIn('AI-ACCEPTED', self.path.read_text(encoding='utf-8'))


class EventCandidateTests(_Archive):
    def test_day_and_claim_candidates(self) -> None:
        conn = self.build()
        cands = event_candidates(conn)
        keys = [c['key'] for c in cands]
        # The wedding day: two sources name the same three people. The
        # reunion: one accepted event claim naming three. The wedding's own
        # event claim folds into the day; a one-person birth is no candidate.
        self.assertEqual(sorted(keys), sorted(['1871-02-15', REUNION]))
        day = next(c for c in cands if c['key'] == '1871-02-15')
        self.assertEqual(sorted(day['claims']), sorted([WED_NOTICE, WED_BIBLE]))
        self.assertEqual(sorted(day['sources']), sorted([NOTICE, BIBLE]))
        self.assertEqual(sorted(day['people']), sorted([ADA, BEN, CARA]))

    def test_skips_claims_already_in_an_event_and_dismissed(self) -> None:
        self.other_event([WED_BIBLE])
        conn = self.build()
        self.assertEqual([c['key'] for c in event_candidates(conn, dismissed={REUNION})], [])

    def test_two_unrelated_families_on_one_day_are_not_pooled(self) -> None:
        # The Moss family married the same day as the Hartleys. Saying yes to
        # one wedding must not file the other inside it, and once one has its
        # record the other is still offered.
        moss = ('p-ffffffffff', 'p-gggggggggg', 'p-hhhhhhhhhh')
        for pid, first in zip(moss, ('xavier', 'yvonne', 'zeke')):
            (self.root / 'people' / f'moss__{first}_{pid}.md').write_text(
                f'---\nid: {pid}\nname: {first.title()} Moss\nliving: false\ntier: stub\n'
                '---\n', encoding='utf-8')
        self._write_source('s-4444444444', 'Moss notice',
                           _claim('c-5555555555', 'event', list(moss), '1871-02-15',
                                  subtype='wedding'))
        self._write_source('s-5555555555', 'Moss bible',
                           _claim('c-6666666666', 'marriage', list(moss), '1871-02-15'))
        hartley = {ADA, BEN, CARA}
        [day] = [c for c in event_candidates(self.build()) if c['basis'] == 'day']
        self.assertIn(set(day['people']), (hartley, set(moss)))
        first = set(day['people'])
        self.other_event([WED_BIBLE] if first == hartley else ['c-6666666666'])
        [day] = [c for c in event_candidates(self.build()) if c['basis'] == 'day']
        self.assertEqual(set(day['people']), (set(moss) if first == hartley else hartley))
        self.assertEqual(len(day['claims']), 2)

    def test_a_witness_in_a_claim_of_her_own_still_joins_the_wedding(self) -> None:
        # The license and the notice each name Ada and Ben in the marriage
        # and Cara, the witness, in a claim of her own.
        for path in (self.root / 'sources' / 'notes').glob('*.md'):
            path.unlink()
        self._write_source(NOTICE, 'Marriage notice',
                           _claim(WED_NOTICE, 'marriage', [ADA, BEN], '1871-02-15')
                           + _claim('c-5555555555', 'event', [CARA], '1871-02-15',
                                    subtype='witness'))
        self._write_source(BIBLE, 'License',
                           _claim(WED_BIBLE, 'marriage', [ADA, BEN], '1871-02-15')
                           + _claim('c-6666666666', 'event', [CARA], '1871-02-15',
                                    subtype='witness'))
        [day] = event_candidates(self.build())
        self.assertEqual(sorted(day['people']), sorted([ADA, BEN, CARA]))
        self.assertEqual(len(day['claims']), 4)

    def test_one_column_naming_both_couples_does_not_join_them(self) -> None:
        # The Gazette's marriages column names both couples in one source.
        # The weddings stay apart, and the report line says the other one
        # comes next and that setting the day aside covers both.
        moss = ('p-ffffffffff', 'p-gggggggggg', 'p-hhhhhhhhhh')
        for pid, first in zip(moss, ('xavier', 'yvonne', 'zeke')):
            (self.root / 'people' / f'moss__{first}_{pid}.md').write_text(
                f'---\nid: {pid}\nname: {first.title()} Moss\nliving: false\ntier: stub\n'
                '---\n', encoding='utf-8')
        self._write_source('s-4444444444', 'Moss notice',
                           _claim('c-5555555555', 'event', list(moss), '1871-02-15',
                                  subtype='wedding'))
        self._write_source('s-5555555555', 'Gazette marriages',
                           _claim('c-6666666666', 'marriage', [ADA, BEN], '1871-02-15')
                           + _claim('c-7777777777', 'marriage', list(moss), '1871-02-15'))
        conn = self.build()
        [day] = [c for c in event_candidates(conn) if c['basis'] == 'day']
        self.assertIn(set(day['people']), ({ADA, BEN, CARA}, set(moss)))
        self.assertEqual(day['other_groups'], 1)
        text = '\n'.join(report._section_event_candidates(conn, self.root))
        self.assertIn('1 other group(s) of people that day', text)

    def test_a_lone_witness_joins_the_family_most_of_her_records_name(self) -> None:
        # Wilma witnessed the Moss wedding: the Moss notice and the Gazette
        # column (which names both couples) each have a claim of her own.
        moss = ('p-ffffffffff', 'p-gggggggggg', 'p-hhhhhhhhhh')
        wilma = 'p-jjjjjjjjjj'
        for pid, first in zip(moss + (wilma,), ('xavier', 'yvonne', 'zeke', 'wilma')):
            (self.root / 'people' / f'moss__{first}_{pid}.md').write_text(
                f'---\nid: {pid}\nname: {first.title()} Moss\nliving: false\ntier: stub\n'
                '---\n', encoding='utf-8')
        self._write_source('s-4444444444', 'Moss notice',
                           _claim('c-5555555555', 'event', list(moss), '1871-02-15',
                                  subtype='wedding')
                           + _claim('c-5555555556', 'event', [wilma], '1871-02-15',
                                    subtype='witness'))
        self._write_source('s-5555555555', 'Gazette marriages',
                           _claim('c-6666666666', 'marriage', [ADA, BEN], '1871-02-15')
                           + _claim('c-7777777777', 'marriage', list(moss), '1871-02-15')
                           + _claim('c-7777777778', 'event', [wilma], '1871-02-15',
                                    subtype='witness'))
        [day] = [c for c in event_candidates(self.build()) if c['basis'] == 'day']
        self.assertEqual(set(day['people']), set(moss) | {wilma})

    def test_report_section_lists_candidates_with_commands(self) -> None:
        conn = self.build()
        lines = report._section_event_candidates(conn, self.root)
        text = '\n'.join(lines)
        self.assertIn('1871-02-15', text)
        self.assertIn(f'fha confirm event {REUNION}', text)
        self.assertIn('--dismiss', text)
        self.assertIn('event-candidates', report._SECTION_KEYS)


class ConfirmEventTests(_Archive):
    def test_promote_claim_candidate(self) -> None:
        self.build()
        result = confirm.run_confirm_event(
            self.root, candidate=REUNION, title='Hartley reunion', kind='reunion',
            subjects='none')
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        ev = read_event(self.event_files()[0])
        self.assertEqual(ev.claims, [REUNION])
        self.assertEqual(ev.people, [ADA, BEN, DAN])
        self.assertEqual(ev.sources, [NOTICE])
        self.assertEqual(ev.date, '1890')

    def test_promote_day_candidate(self) -> None:
        self.build()
        result = confirm.run_confirm_event(
            self.root, candidate='1871-02-15', title='Hartley wedding', kind='wedding',
            subjects=f'{ADA},{BEN}')
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        ev = read_event(self.event_files()[0])
        self.assertEqual(sorted(ev.claims), sorted([WED_NOTICE, WED_BIBLE]))
        self.assertEqual(ev.date, '1871-02-15')

    def test_unknown_candidate_is_not_found(self) -> None:
        self.build()
        result = confirm.run_confirm_event(
            self.root, candidate=BIRTH, title='Birth', kind='birthday', subjects=DAN)
        self.assertEqual(result.data['status'], 'not-found')
        self.assertEqual(self.event_files(), [])

    def test_dismiss_and_undismiss(self) -> None:
        result = confirm.run_confirm_event(self.root, candidate=REUNION, dismiss=True)
        self.assertEqual(result.data['status'], 'ok', [m.text for m in result.messages])
        self.assertIn(REUNION, load_not_events(self.root))
        data = json.loads((self.root / 'notes' / 'cooccur_dismissed.json').read_text(encoding='utf-8'))
        self.assertIn('not_events', data)
        conn = self.build()
        self.assertNotIn(REUNION, [c['key'] for c in report._event_candidate_rows(conn, self.root)])
        again = confirm.run_confirm_event(self.root, candidate=REUNION, dismiss=True)
        self.assertEqual(again.data['status'], 'already')
        back = confirm.run_confirm_event(self.root, candidate=REUNION, undismiss=True)
        self.assertEqual(back.data['status'], 'ok')
        self.assertNotIn(REUNION, load_not_events(self.root))


class FindKindEventTests(_Archive):
    def test_find_json_kind_event(self) -> None:
        self.new()
        self.build()
        hits = find.search_json(self.root, load_fha_yaml(self.root), 'Hartley wedding',
                                kinds=['event'])
        self.assertEqual([h['type'] for h in hits], ['event'])


if __name__ == '__main__':
    unittest.main()
