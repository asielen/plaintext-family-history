"""Tests for `fha person split` (tools/person_split.py): the plan.

What the owner gets: a record that turns out to be a father and a son is shown
to him taken apart, on paper, before anything is touched. So each test checks
what the plan says, and every one of them (`PlanCase.plan`) also compares the
whole archive byte by byte: a plan that changed one file would be a lie.

The archive is made here, small enough to read: Thomas Hartley's record holds
his own life and his son's. `THOMAS_JR` is the son where he has a record
already.
"""

import contextlib
import io
import json
import shlex
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index  # noqa: E402
import person  # noqa: E402
import person_split  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS, load_fha_yaml, parse_frontmatter_strict  # noqa: E402

THOMAS, THOMAS_JR = 'p-aaaaaaaaaa', 'p-bbbbbbbbbb'
CALEB, MARGARET, ETHEL, SUSAN = 'p-cccccccccc', 'p-dddddddddd', 'p-eeeeeeeeee', 'p-ffffffffff'
OLD = 'p-gggggggggg'                  # merged into Thomas once
CENSUS, NOTICE, CERT, DNA, ROSTER = ('s-aaaaaaaaaa', 's-bbbbbbbbbb', 's-cccccccccc', 's-dddddddddd',
                                     's-eeeeeeeeee')
BIRTH, HOME, WORK, WED, CHILD, DEATH, MEMBER, KIT, REJECTED = (
    f'c-{n}000000000' for n in '123456789')
# The son's own facts, in the records above.
JR_MEMBER, JR_WORK = 'c-a000000000', 'c-b000000000'
EVENT = 'e-aaaaaaaaaa'


def person_file(pid, name, extra='living: false\n', body=''):
    return f'---\nid: {pid}\naliases: [{pid}, {name}]\nname: {name}\n{extra}tier: stub\n---\n\n# {name}\n{body}'


def claim(cid, kind, value, persons, status='accepted', extra=''):
    people = ', '.join(f'"[[{p}]]"' for p in persons)
    return (f'- value: {value}\n  id: {cid}\n  type: {kind}\n  persons: [{people}]\n  status: {status}\n'
            f'  reviewed: 2026-06-12\n  confidence: medium\n{extra}')


def source(sid, title, people, claims, kind='census', extra='', body=''):
    listed = ''.join(f'  - "[[{p}]]"\n' for p in people)
    return (f'---\nid: {sid}\naliases: [{sid}]\ntitle: {title}\nsource_type: {kind}\npeople:\n{listed}{extra}'
            f'created: 2026-06-12\n---\n\n## Claims\n```yaml\n{chr(10).join(claims)}```\n{body}')


FILES = {
    'fha.yaml': 'roots:\n  photos: photos\n  documents: documents\n',
    'people/stubs/hartley__thomas_p-aaaaaaaaaa.md': person_file(
        THOMAS, 'Thomas Hartley',
        'name_variants: [Tommy Hartley]\nprofile_photo: thomas.jpg\nliving: false\nbirth: 1840~\n'
        'relationships:\n'
        f'  - to: "[[{CALEB}|Caleb Hartley]]"\n    type: parent\n'
        f'  - to: "[[{MARGARET}|Margaret Cole]]"\n    type: spouse\n    claims: ["[[{WED}]]"]\n'
        f'  - to: "[[{ETHEL}|Ethel Hartley]]"\n    type: child\n    claims: ["[[{CHILD}]]"]\n'
        f'  - to: "[[{SUSAN}|Susan Cole]]"\n    type: sibling\n    status: hypothesis\n'
        'external_ids:\n  wikitree: Hartley-1\n',
        f'\n## Biography\nHe kept the books for the railroad [[{NOTICE}]].\n\nHe was born in New York.\n'),
    'people/stubs/hartley__thomas_p-bbbbbbbbbb.md': person_file(
        THOMAS_JR, 'Thomas Hartley Jr', 'living: unknown\nrelationships: []\n'),
    'people/stubs/hartley__caleb_p-cccccccccc.md': person_file(CALEB, 'Caleb Hartley'),
    'people/stubs/cole__margaret_p-dddddddddd.md': person_file(
        MARGARET, 'Margaret Cole', 'living: false\nrelationships:\n'
        f'  - to: "[[{THOMAS}|Thomas Hartley]]"\n    type: spouse\n    claims: ["[[{WED}]]"]\n'),
    'people/stubs/hartley__ethel_p-eeeeeeeeee.md': person_file(ETHEL, 'Ethel Hartley'),
    'people/stubs/cole__susan_p-ffffffffff.md': person_file(SUSAN, 'Susan Cole'),
    'sources/census/1880-census_s-aaaaaaaaaa.md': source(
        CENSUS, '1880 census', [THOMAS, MARGARET],
        [claim(BIRTH, 'birth', 'Thomas Hartley born about 1840', [THOMAS],
               extra='  date: 1840~\n  place_text: New York\n'),
         claim(HOME, 'residence', 'Hartley household in Fairview', [THOMAS, MARGARET],
               extra='  date: 1880-06\n  place_text: Fairview\n')],
        extra=f'named_as:\n  - person: "[[{THOMAS}]]"\n    as_written: Tommy Hartley\n',
        body=f'\n## Household\n```yaml\ncolumns: [Name]\nrows:\n  - person: "[[{THOMAS}]]"\n'
             '    answers: ["Hartley, Thomas"]\n```\n'),
    'sources/newspaper/1871-notice_s-bbbbbbbbbb.md': source(
        NOTICE, 'Marriage notice, 1871', [THOMAS, MARGARET],
        [claim(WED, 'marriage', 'Thomas Hartley married Margaret Cole', [THOMAS, MARGARET],
               extra=f'  roles: {{spouse: [{THOMAS}, {MARGARET}]}}\n  date: 1871\n'),
         claim(WORK, 'occupation', 'Bookkeeper', [THOMAS],
               extra=f'  date: 1871\n  corroborates: [{HOME}]\n'),
         claim(JR_WORK, 'occupation', 'Clerk', [THOMAS_JR], extra='  date: 1871\n')], 'newspaper'),
    'sources/vital/1915-death_s-cccccccccc.md': source(
        CERT, 'Death certificate, 1915', [THOMAS, ETHEL],
        [claim(DEATH, 'death', 'Thomas Hartley died in Fairview', [THOMAS],
               extra='  date: 1915-03-02\n'),
         claim(CHILD, 'relationship', 'Ethel is a child of Thomas', [ETHEL, THOMAS],
               extra=f'  subtype: biological\n  roles: {{child: {ETHEL}, parent: {THOMAS}}}\n')],
        'vital-record'),
    'sources/dna/kit_s-dddddddddd.md': source(
        DNA, 'DNA kit', [THOMAS], [claim(KIT, 'note', 'A match', [THOMAS])], 'dna',
        extra=f'tested_person: "[[{THOMAS}]]"\n'),
    'sources/other/roster_s-eeeeeeeeee.md': source(
        ROSTER, 'Lodge roster, 1882', [THOMAS, THOMAS_JR],
        [claim(MEMBER, 'event', 'Member of the Fairview lodge', [THOMAS], extra='  date: 1882\n'),
         claim(JR_MEMBER, 'event', 'Member of the Fairview Lodge.', [THOMAS_JR], extra='  date: 1882\n'),
         claim(REJECTED, 'event', 'Treasurer', [THOMAS], 'rejected', '  date: 1882\n')], 'other'),
    'events/wedding_e-aaaaaaaaaa.md':
        f'---\nid: {EVENT}\naliases: [{EVENT}]\ntitle: Hartley-Cole wedding\nkind: wedding\ndate: 1871\n'
        f'subjects:\n  - "[[{THOMAS}]]"\n  - "[[{MARGARET}]]"\npeople:\n  - "[[{THOMAS}]]"\n  - "[[{MARGARET}]]"\n'
        f'sources:\n  - "[[{NOTICE}]]"\nclaims:\n  - "[[{WED}]]"\n  - "[[{WORK}]]"\ncreated: 2026-06-12\n---\n\n## Story\n',
    'notes/questions.md': f'# Open Questions\n\n## Q: When did Thomas die?\n- status: open\n- refs: [{THOMAS}]\n',
    'notes/research-log.md': f'# Research log\n\n- date: 2026-06-12\n  question: "death of [[{THOMAS}|Thomas]]"\n'
                             '  repository: FamilySearch\n  result: nil\n',
    'notes/records-to-get.md': f'# Records to get\n\n## County clerk\n\n- Thomas Hartley: will. Refs: {THOMAS}\n',
    'notes/narratives/the-books.md': f'---\ntitle: The books\n---\n\n[[{THOMAS}|Thomas]] kept the books.\n',
}


def tree(root):
    """Every file with its bytes, and every folder."""
    return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None for p in root.rglob('*')}


class PlanCase(unittest.TestCase):
    files: dict = {}

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='fha-split-test-'))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        for rel, text in {**FILES, **self.files}.items():
            self.write(rel, text)
        self.index()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')

    def change(self, rel, old, new):
        text = (self.root / rel).read_text(encoding='utf-8')
        self.assertIn(old, text)
        self.write(rel, text.replace(old, new))
        self.index()

    def index(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index.build_index(self.root, load_fha_yaml(self.root))

    def plan(self, code=None, pid=THOMAS, **asked):
        """The plan's Result; the archive must be byte for byte what it was."""
        asked.setdefault('reason', 'Two men of one name')
        if 'to' not in asked:
            asked.setdefault('as_name', 'Thomas Hartley Jr')
        before = tree(self.root)
        result = person_split.run_split(self.root, pid, **asked)
        self.assertEqual(tree(self.root), before, 'the plan wrote something')
        self.assertEqual(result.changed, [])
        if code is not None:
            self.assertEqual(result.exit_code, code, [m.text for m in result.messages])
        return result

    def said(self, result):
        return ' '.join(m.text for m in result.messages)

    def shown(self, *words, code=None):
        """What `fha person split` prints, as (stdout, stderr)."""
        before = tree(self.root)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                got = person._standalone_main(['split', THOMAS, *words, '--root', str(self.root)])
            except SystemExit as stop:
                got = stop.code
        self.assertEqual(tree(self.root), before, 'the plan wrote something')
        if code is not None:
            self.assertEqual(got, code, out.getvalue() + err.getvalue())
        return out.getvalue(), err.getvalue()


class TestWhatMoves(PlanCase):
    def facts(self, result):
        return {f['id'] for f in result['moves']['facts']}

    def record(self, result, sid):
        return next(r for r in result['moves']['records'] if r['id'] == sid)

    def test_chosen_by_facts(self):
        result = self.plan(claims=[BIRTH, WORK])
        self.assertEqual(self.facts(result), {BIRTH, WORK})
        self.assertEqual(result['counts'], {'facts': 2, 'records': 2})

    def test_chosen_by_records_takes_every_status(self):
        self.assertEqual(self.facts(self.plan(sources=[ROSTER])), {MEMBER, REJECTED})

    def test_chosen_by_both(self):
        self.assertEqual(self.facts(self.plan(sources=[CENSUS], claims=[WORK, BIRTH])), {BIRTH, HOME, WORK})

    def test_his_place_in_a_record_follows_when_nothing_of_his_is_left(self):
        record = self.record(self.plan(sources=[CENSUS]), CENSUS)
        self.assertTrue(record['follows'])
        self.assertEqual([f['field'] for f in record['fields']], ['people', 'named_as', 'household'])
        self.assertEqual(record['stay_facts'], [])
        lines = (self.root / record['path']).read_text(encoding='utf-8').splitlines()
        for field in record['fields']:
            self.assertIn(THOMAS, lines[field['line'] - 1], field)

    def test_otherwise_the_second_person_joins_and_the_rest_is_listed(self):
        record = self.record(self.plan(claims=[BIRTH]), CENSUS)
        self.assertFalse(record['follows'])
        self.assertEqual([f['id'] for f in record['stay_facts']], [HOME])
        self.assertEqual([f['field'] for f in record['fields']], ['named_as', 'household'])

    def test_a_rejected_fact_left_behind_counts(self):
        self.assertFalse(self.record(self.plan(claims=[MEMBER]), ROSTER)['follows'])

    def test_a_dna_record_moves_only_when_it_is_named(self):
        by_fact, by_record = (self.record(self.plan(**asked), DNA) for asked in (
            {'claims': [KIT]}, {'sources': [DNA]}))
        self.assertFalse(by_fact['follows'])
        self.assertIn('tested_person', [f['field'] for f in by_fact['fields']])
        self.assertTrue(by_record['follows'])

    def test_an_event_follows_its_own_facts(self):
        joins = self.plan(claims=[WED])['moves']['events']
        follows = self.plan(claims=[WED, WORK])['moves']['events']
        self.assertEqual([(e['id'], e['follows'], [f['id'] for f in e['stay_facts']]) for e in joins + follows],
                         [(EVENT, False, [WORK]), (EVENT, True, [])])

    def test_a_tie_an_accepted_fact_makes_follows(self):
        result = self.plan(claims=[WED])
        said = '\n'.join(t['text'] for t in result['moves']['ties'])
        self.assertIn("Thomas Hartley's record would no longer list Margaret Cole as a spouse", said)
        self.assertIn("Margaret Cole's record would no longer list Thomas Hartley as a spouse", said)
        self.assertIn("Thomas Hartley Jr's record would list Margaret Cole as a spouse", said)
        self.assertIn("Margaret Cole's record would list Thomas Hartley Jr as a spouse", said)

    def test_a_drafted_fact_moves_no_tie(self):
        self.change('sources/newspaper/1871-notice_s-bbbbbbbbbb.md',
                    'type: marriage\n  persons: ["[[p-aaaaaaaaaa]]", "[[p-dddddddddd]]"]\n  status: accepted',
                    'type: marriage\n  persons: ["[[p-aaaaaaaaaa]]", "[[p-dddddddddd]]"]\n  status: suggested')
        self.assertEqual(self.plan(claims=[WED])['moves']['ties'], [])

    def test_two_facts_that_make_one_tie_take_it_together(self):
        """Neither may keep it for the other, as each alone would."""
        second = 'c-c000000000'
        self.write('sources/other/bible_s-ffffffffff.md', source(
            's-ffffffffff', 'Family Bible', [THOMAS, MARGARET],
            [claim(second, 'marriage', 'They married', [THOMAS, MARGARET],
                   extra=f'  roles: {{spouse: [{THOMAS}, {MARGARET}]}}\n')], 'other'))
        self.index()
        said = [t['text'] for t in self.plan(claims=[WED, second])['moves']['ties']]
        self.assertTrue(any('would no longer list Margaret Cole as a spouse' in t for t in said), said)
        kept = [t['text'] for t in self.plan(claims=[WED])['moves']['ties']]
        self.assertFalse(any('Thomas Hartley\'s record would no longer list' in t for t in kept), kept)

    def test_the_two_are_not_the_same_person(self):
        self.assertEqual(self.plan(claims=[BIRTH])['not_same_person'], {'already': False})
        self.write('notes/cooccur_dismissed.json', json.dumps(
            {'not_same_person': [{'persons': [THOMAS, THOMAS_JR], 'date': '2026-06-12'}]}))
        self.assertEqual(self.plan(claims=[BIRTH], to=THOMAS_JR)['not_same_person'], {'already': True})


class TestWhatStays(PlanCase):
    def test_typed_ties_and_guesses_come_with_the_command(self):
        stay = self.plan(claims=[BIRTH], to=THOMAS_JR)['stays']['ties']
        self.assertEqual([t['person'] for t in stay], [CALEB, SUSAN])
        self.assertIn(f'person relate {THOMAS_JR} --parent {CALEB}', stay[0]['commands'][0])
        self.assertIn(f'person relate {THOMAS} --remove {CALEB}', stay[0]['commands'][1])
        self.assertIn(f'--sibling {SUSAN}', stay[1]['commands'][0])

    def test_a_tie_typed_only_on_somebody_elses_record(self):
        """Dora's birth moves and gives her the second Thomas; the first one she
        lists herself has to go by hand, or she would have two fathers."""
        dora, birth = 'p-hhhhhhhhhh', 'c-c000000000'
        self.write('people/stubs/hartley__dora_p-hhhhhhhhhh.md', person_file(
            dora, 'Dora Hartley', f'living: false\nrelationships:\n  - to: "[[{THOMAS}|Thomas Hartley]]"\n    type: parent\n'))
        self.write('sources/vital/dora_s-ffffffffff.md', source(
            's-ffffffffff', 'Birth of Dora', [dora, THOMAS],
            [claim(birth, 'birth', 'Dora, daughter of Thomas', [dora, THOMAS],
                   extra=f'  roles: {{child: {dora}, parent: {THOMAS}}}\n')], 'vital-record'))
        self.index()
        tie = next(t for t in self.plan(claims=[birth], to=THOMAS_JR)['stays']['ties'] if t['person'] == dora)
        self.assertEqual(tie['commands'], [f'fha person relate {dora} --remove {THOMAS}'])
        self.assertNotIn(dora, [t['person'] for t in self.plan(claims=[WORK], to=THOMAS_JR)['stays']['ties']],
                         'the birth stays and makes that tie, so there is nothing to do')
        # The command does what the plan says, once the fact has moved.
        self.change('sources/vital/dora_s-ffffffffff.md', THOMAS, THOMAS_JR)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(person._standalone_main(
                ['relate', dora, '--remove', THOMAS, '--root', str(self.root)]), 0)
        self.assertNotIn(THOMAS, (self.root / 'people/stubs/hartley__dora_p-hhhhhhhhhh.md').read_text('utf-8'))

    def test_a_guess_on_somebody_elses_record(self):
        self.change('people/stubs/cole__susan_p-ffffffffff.md', 'living: false\n',
                    f'living: false\nrelationships:\n  - to: "[[{THOMAS}]]"\n    type: parent\n    status: hypothesis\n')
        ties = [t for t in self.plan(claims=[WORK], to=THOMAS_JR)['stays']['ties'] if t['person'] == SUSAN]
        self.assertEqual([t['type'] for t in ties], ['sibling', 'parent'])
        self.assertEqual(ties[1]['commands'], [f'fha person relate {SUSAN} --parent {THOMAS_JR}',
                                               f'fha person relate {SUSAN} --remove {THOMAS}'])

    def run_commands(self, commands):
        """Type each printed command, as he would."""
        for command in commands:
            words = shlex.split(command)
            self.assertEqual(words[:2], ['fha', 'person'])
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(person._standalone_main([*words[2:], '--root', str(self.root)]), 0,
                                 f'{command}: {err.getvalue()}')

    def entries(self, rel, other):
        meta = parse_frontmatter_strict((self.root / rel).read_text('utf-8'))
        return [e for e in meta.get('relationships') or [] if other in e['to']]

    def test_the_commands_keep_what_a_guess_says(self):
        """Its working answer, its nature in his words, and the other side of it."""
        thomas, susan, jr = ('people/stubs/hartley__thomas_p-aaaaaaaaaa.md', 'people/stubs/cole__susan_p-ffffffffff.md',
                             'people/stubs/hartley__thomas_p-bbbbbbbbbb.md')
        answer = 'h-aaaaaaaaaa'
        guess = f'    subtype: half, by Caleb\n    status: hypothesis\n    hypothesis: "[[{answer}]]"\n'
        self.write('notes/questions.md', f'# Open Questions\n\n## Q: Was Susan his sister?\n- id: {answer}\n'
                                         '- status: open\n- guess: yes\n- basis: a letter\n- verify: the Bible\n')
        self.change(thomas, '    type: sibling\n    status: hypothesis\n', '    type: sibling\n' + guess)
        self.change(susan, 'living: false\n', f'living: false\nrelationships:\n  - to: "[[{THOMAS}]]"\n'
                                              '    type: sibling\n' + guess)
        ties = [t for t in self.plan(claims=[WORK], to=THOMAS_JR)['stays']['ties'] if t['person'] == SUSAN]
        self.assertEqual(len(ties), 1)
        self.assertEqual(ties[0]['by_hand'], [])
        self.run_commands(ties[0]['commands'])
        for rel, other in (jr, SUSAN), (susan, THOMAS_JR):
            entry, = self.entries(rel, other)
            self.assertEqual((entry['type'], entry['subtype'], entry['status'], answer in entry['hypothesis']),
                             ('sibling', 'half, by Caleb', 'hypothesis', True), rel)
        self.assertEqual(self.entries(thomas, SUSAN) + self.entries(susan, THOMAS), [])

    def test_what_a_command_cannot_carry_is_said(self):
        rel = 'people/stubs/hartley__thomas_p-aaaaaaaaaa.md'
        self.change(rel, '    type: sibling\n    status: hypothesis\n',
                    '    type: sibling\n    status: hypothesis\n    hypothesis: h-bbbbbbbbbb\n'
                    f'    source: "[[{NOTICE}]]"\n    note: Aunt Rose said so\n')
        caleb, susan = self.plan(claims=[BIRTH], to=THOMAS_JR)['stays']['ties']
        self.assertEqual(caleb['by_hand'], ['It is written as a guess (`status: hypothesis`). Take that line out '
                                            'if you are sure of it.'])
        # No question has that id, so the command would be refused with it.
        self.assertNotIn('--working-answer', susan['commands'][0])
        self.assertEqual(susan['by_hand'], [f'Before the second command, copy these lines over by hand: hypothesis: h-bbbbbbbbbb; '
                                            f'source: [[{NOTICE}]]; note: Aunt Rose said so'])
        out, _err = self.shown('--claims', BIRTH, '--to', THOMAS_JR, '--reason', 'x')
        self.assertIn('note: Aunt Rose said so', out)
        self.run_commands(caleb['commands'] + susan['commands'])

    def test_the_other_commands_run_as_printed(self):
        import claim as claim_tool
        self.change('sources/other/roster_s-eeeeeeeeee.md',
                    f'persons: ["[[{THOMAS_JR}]]"]\n  status: accepted', f'persons: ["[[{THOMAS_JR}]]"]\n  status: suggested')
        plan = self.plan(claims=[MEMBER, DEATH], to=THOMAS_JR)
        twin = next(f['twin'] for f in plan['moves']['facts'] if f['id'] == MEMBER)
        living = next(x['command'] for x in plan['look_first'] if x['about'] == 'living')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertIn(claim_tool._standalone_main([*shlex.split(twin['command'])[2:], '--root', str(self.root)]), (0, 1))
        self.assertIn('status: superseded', (self.root / 'sources/other/roster_s-eeeeeeeeee.md').read_text('utf-8'))
        self.run_commands([living])
        self.assertIn('living: unknown', (self.root / 'people/stubs/hartley__thomas_p-aaaaaaaaaa.md').read_text('utf-8'))

    def test_facts_are_said_in_words(self):
        """An id alone tells him nothing."""
        out, _err = self.shown('--claims', f'{WORK},{BIRTH}', '--as', 'Tom Hartley', '--reason', 'x')
        self.assertIn(f'residence: Hartley household in Fairview (June 1880) [{HOME}]', out)
        out, _err = self.shown('--claims', f'{WED},{DEATH},{CHILD}', '--to', THOMAS_JR, '--reason', 'x')
        for line in out.splitlines():
            if 'c-' in line and '--' not in line:
                self.assertRegex(line, r'[a-z]+: .+ \[c-', line)

    def test_the_summary_and_tags_that_match_a_moved_fact(self):
        rel = 'people/stubs/hartley__thomas_p-aaaaaaaaaa.md'
        self.change(rel, 'living: false\n', 'living: false\nsummary: Bookkeeper with three children.\n'
                                            'tags: [Bookkeepers, Freemason]\n')
        fields = [(f['field'], f['value']) for f in self.plan(claims=[WORK])['stays']['own_fields']]
        self.assertIn(('summary', 'Bookkeeper with three children.'), fields)
        self.assertIn(('tags', 'Bookkeepers'), fields)
        self.assertNotIn(('tags', 'Freemason'), fields)
        self.assertFalse({'summary', 'tags'} & {f['field'] for f in self.plan(claims=[BIRTH])['stays']['own_fields']})

    def noted(self, **asked):
        """(file, words) of every line of his own writing the plan lists."""
        return [(n['path'], n['text']) for n in self.plan(**asked)['stays']['notes']]

    def test_an_events_story_that_names_him(self):
        rel = 'events/wedding_e-aaaaaaaaaa.md'
        self.change(rel, '## Story\n', f'## Story\n[[{THOMAS}|Thomas]] married Margaret here.\nIt rained.\n')
        said = [words for path, words in self.noted(claims=[WED, WORK]) if path == rel]
        self.assertEqual(said, ['Thomas married Margaret here.'])

    def test_his_notes_in_a_record(self):
        """The record's own words when it moves, and another's when it cites a moved fact."""
        notice, proof = 'sources/newspaper/1871-notice_s-bbbbbbbbbb.md', 'sources/proofs/proof_s-ffffffffff.md'
        with (self.root / notice).open('a', encoding='utf-8', newline='\n') as out:
            out.write(f'\n## Notes\n[[{THOMAS}|Thomas]] kept this clipping.\n')
        self.write(proof, source('s-ffffffffff', 'Proof', [THOMAS], [claim(
            'c-c000000000', 'note', 'Proved', [THOMAS], extra=f'  corroborates: [{WED}]\n')], 'proof',
            body=f'\n## Argument\nThe wedding [[{WED}]] settles it.\n[[{THOMAS}|Thomas]] had a dog.\n'))
        self.index()
        said = self.noted(claims=[WED])
        self.assertIn((notice, 'Thomas kept this clipping.'), said)
        self.assertEqual([words for path, words in said if path == proof], ['The wedding settles it.'])

    def test_what_still_uses_the_id_of_a_record_merged_into_his(self):
        self.write(f'people/stubs/MERGED-INTO-{THOMAS}__hartley__tom_{OLD}.md', person_file(
            OLD, 'Tom Hartley', f'living: false\nstatus: merged\nmerged_into: {THOMAS}\n',
            f'\n## Biography\nTom married [[{WED}]].\n'))
        for rel in ('notes/questions.md', 'notes/research-log.md', 'notes/records-to-get.md',
                    'notes/narratives/the-books.md', 'people/stubs/hartley__thomas_p-aaaaaaaaaa.md'):
            if rel.startswith('notes/'):
                self.write(rel, (self.root / rel).read_text('utf-8').replace(THOMAS, OLD))
        self.write('people/stubs/cole__margaret_p-dddddddddd.md', person_file(
            MARGARET, 'Margaret Cole', body=f'\nShe married [[{OLD}|Tom]] [[{WED}]].\n'))
        self.index()
        said = self.noted(claims=[WED])
        for rel in ('notes/questions.md', 'notes/research-log.md', 'notes/records-to-get.md',
                    'notes/narratives/the-books.md', 'people/stubs/cole__margaret_p-dddddddddd.md'):
            self.assertIn(rel, [path for path, _words in said])
        self.assertFalse([path for path, _words in said if 'MERGED-INTO' in path], 'nobody reads that page')

    def test_a_question_that_names_him_without_an_id(self):
        self.change('notes/questions.md', f'- refs: [{THOMAS}]', '- see [[Thomas Hartley]]')
        self.assertIn('notes/questions.md', [path for path, _words in self.noted(claims=[WED])])

    def test_a_fact_and_a_decision_under_the_merged_id(self):
        self.write(f'people/stubs/MERGED-INTO-{THOMAS}__hartley__tom_{OLD}.md', person_file(
            OLD, 'Tom Hartley', f'living: false\nstatus: merged\nmerged_into: {THOMAS}\n'))
        rel = 'sources/other/roster_s-eeeeeeeeee.md'
        self.write(rel, (self.root / rel).read_text('utf-8').replace(f'"[[{THOMAS}]]"', OLD))
        self.write('notes/dismissed.json', '{}')
        self.index()
        plan = self.plan(claims=[MEMBER], to=THOMAS_JR)
        self.assertEqual([f['id'] for f in plan['moves']['facts']], [MEMBER])
        whole = self.plan(sources=[ROSTER], to=THOMAS_JR)['moves']['records'][0]
        self.assertTrue(whole['follows'])
        self.assertTrue(all(f['line'] for f in whole['fields']), whole['fields'])
        with mock.patch.object(person_split, 'load_not_same_person',
                               return_value={frozenset((OLD, THOMAS_JR)): None}):
            self.assertTrue(self.plan(claims=[MEMBER], to=THOMAS_JR)['not_same_person']['already'])

    def test_a_link_between_two_facts_that_would_cross(self):
        crossing = self.plan(claims=[WORK])['stays']['links']
        self.assertEqual([(x['from']['id'], x['rel'], x['to']['id']) for x in crossing], [(WORK, 'corroborates', HOME)])
        self.assertEqual(self.plan(claims=[WORK, HOME])['stays']['links'], [])

    def test_his_own_fields(self):
        fields = {f['field']: f['value'] for f in self.plan(sources=[CENSUS])['stays']['own_fields']}
        self.assertEqual(fields, {'birth': '1840~', 'profile_photo': 'thomas.jpg',
                                  'external_ids': 'wikitree: Hartley-1', 'name_variants': 'Tommy Hartley'})
        self.assertNotIn('name_variants',
                         [f['field'] for f in self.plan(claims=[WORK])['stays']['own_fields']])

    def test_what_he_wrote_by_file_and_line(self):
        notes = self.plan(claims=[WORK])['stays']['notes']
        for rel, words in (('people/stubs/hartley__thomas_p-aaaaaaaaaa.md', 'He kept the books'),
                           ('notes/questions.md', 'Q: When did Thomas die?'),
                           ('notes/research-log.md', 'death of'),
                           ('notes/records-to-get.md', 'will'), ('notes/narratives/the-books.md', 'kept the books')):
            found = [n for n in notes if n['path'] == rel]
            self.assertEqual(len(found), 1, rel)
            self.assertIn(words, found[0]['text'])
        self.assertNotIn('He was born in New York', str(notes))

    def catalog(self):
        """A photo list with three marked photos: one the census uses, one it
        shares with the notice, one no record uses."""
        import photoindex
        db = self.root / '.cache' / 'photos.sqlite'
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.executescript(photoindex._DDL)
            for path, sid in (('photos/a.jpg', CENSUS), ('photos/b.jpg', CENSUS), ('photos/c.jpg', None)):
                conn.execute('INSERT INTO photos(path, source_id) VALUES (?,?)', (path, sid))
                conn.execute("INSERT INTO photo_people VALUES (?,?,'pid-keyword')", (path, THOMAS))
            conn.commit()
        self.change('sources/newspaper/1871-notice_s-bbbbbbbbbb.md', 'created:',
                    'files:\n  - file: photos/b.jpg\n    role: front\ncreated:')

    def test_photos_stay_unless_asked(self):
        self.catalog()
        result = self.plan(sources=[CENSUS])
        self.assertEqual((result['moves']['photos'], result['stays']['photos']),
                         ([], ['photos/a.jpg', 'photos/b.jpg', 'photos/c.jpg']))
        result = self.plan(sources=[CENSUS], photos=True)
        self.assertEqual((result['moves']['photos'], result['stays']['photos']),
                         (['photos/a.jpg'], ['photos/b.jpg', 'photos/c.jpg']))

    def test_a_photo_marked_with_the_merged_id(self):
        self.write(f'people/stubs/MERGED-INTO-{THOMAS}__hartley__tom_{OLD}.md', person_file(
            OLD, 'Tom Hartley', f'living: false\nstatus: merged\nmerged_into: {THOMAS}\n'))
        self.catalog()
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'photos.sqlite')) as conn:
            conn.execute("UPDATE photo_people SET person_ref = ? WHERE path = 'photos/c.jpg'", (OLD,))
            conn.commit()
        self.assertIn('photos/c.jpg', self.plan(sources=[CENSUS])['stays']['photos'])

    def test_photos_asked_for_with_no_photo_list(self):
        out, _err = self.shown('--sources', CENSUS, '--as', 'Thomas Hartley Jr', '--reason', 'x', '--photos')
        self.assertIn('fha photoindex', out)


class TestOneNameForBoth(PlanCase):
    files = {
        'notes/narratives/the-farm.md': '---\ntitle: The farm\n---\n\n[[Thomas Hartley]] farmed.\n',
        'people/stubs/hartley__caleb_p-cccccccccc.md': person_file(
            CALEB, 'Caleb Hartley',
            'living: false\nrelationships:\n  - to: "[[Thomas Hartley]]"\n    type: child\n'),
        'sources/other/deed_s-ffffffffff.md': source(
            's-ffffffffff', 'Deed', ['Thomas Hartley'],
            [claim('c-c000000000', 'event', 'Sold a field', ['Thomas Hartley'])], 'other'),
    }

    def test_bare_links_are_pinned_or_listed(self):
        names = self.plan(claims=[BIRTH], as_name='Thomas Hartley')['names']
        self.assertEqual((names['name'], names['means']), ('Thomas Hartley', THOMAS))
        self.assertEqual(sorted({p['path'] for p in names['pin']}),
                         ['people/stubs/hartley__caleb_p-cccccccccc.md', 'sources/other/deed_s-ffffffffff.md'])
        self.assertEqual(len([p for p in names['pin'] if p['path'].startswith('sources/')]), 2)
        self.assertEqual([(p['path'], p['line']) for p in names['prose']], [('notes/narratives/the-farm.md', 5)])

    def test_a_bare_name_in_a_moved_fact_goes_with_it(self):
        names = self.plan(claims=['c-c000000000'], as_name='Thomas Hartley')['names']
        self.assertNotIn('sources/other/deed_s-ffffffffff.md', [p['path'] for p in names['pin']])

    def test_a_name_of_his_own_needs_none_of_it(self):
        self.assertIsNone(self.plan(claims=[BIRTH])['names'])

    def test_the_two_are_told_apart_in_words(self):
        out, _err = self.shown('--claims', WED, '--as', 'Thomas Hartley', '--reason', 'x')
        self.assertIn('the new Thomas Hartley', out)
        self.assertIn('Both have the same name', out)


class TestOneNameForTwoRecords(PlanCase):
    """Both have a record and a name in common, so a bare link says neither."""

    def test_every_field_that_can_hold_the_name(self):
        rel = 'people/stubs/hartley__thomas_p-bbbbbbbbbb.md'
        self.write('people/stubs/hartley__ethel_p-eeeeeeeeee.md', person_file(
            ETHEL, 'Ethel Hartley', 'living: false\nrelationships:\n  - to: "[[Thomas Hartley]]"\n    type: parent\n',
            '\nShe lived with [[Thomas Hartley]].\n'))
        plain = f'---\nid: {THOMAS_JR}\n{{}}living: unknown\ntier: stub\n---\n'
        for fields in ('name: Thomas Hartley\n', f'aliases: [{THOMAS_JR}, Thomas Hartley]\nname: Thomas Hartley\n',
                       f'aliases: [{THOMAS_JR}, Thomas Hartley]\nname: Tom\n',
                       *(f'name: Tom\n{key}: {value}\n' for key, value in (
                           ('name_variants', '[Thomas Hartley]'), ('also_known_as', '[Thomas Hartley]'),
                           ('name_at_birth', 'Thomas Hartley'), ('married_name', 'Thomas Hartley')))):
            with self.subTest(fields):
                self.write(rel, plain.format(fields))
                self.index()
                names = self.plan(claims=[BIRTH], to=THOMAS_JR)['names']
                self.assertEqual(names['name'], 'Thomas Hartley')
                self.assertEqual([(u['path'], u['line']) for u in names['unclear']],
                                 [('people/stubs/hartley__ethel_p-eeeeeeeeee.md', n) for n in (7, 14)])


class TestLookFirst(PlanCase):
    def about(self, result):
        return [x['about'] for x in result['look_first']]

    def test_marked_no_longer_living_and_the_only_death_record_goes(self):
        result = self.plan(EXIT_WARNINGS, claims=[DEATH])
        self.assertIn('living', self.about(result))
        look = next(x for x in result['look_first'] if x['about'] == 'living')
        self.assertIn(f'person set-living {THOMAS} unknown', look['command'])

    def test_not_while_another_death_record_stays(self):
        self.write('sources/vital/burial_s-ffffffffff.md', source(
            's-ffffffffff', 'Burial', [THOMAS], [claim('c-c000000000', 'burial', 'Buried', [THOMAS])],
            'vital-record'))
        self.index()
        self.assertNotIn('living', self.about(self.plan(claims=[DEATH])))

    def test_it_comes_before_everything_else(self):
        out, _err = self.shown('--claims', DEATH, '--as', 'Thomas Hartley Sr', '--reason', 'x')
        self.assertLess(out.index('LOOK FIRST'), out.index('WHAT WOULD MOVE'))

    def test_a_name_in_use_is_said(self):
        look = self.plan(claims=[BIRTH], as_name='Caleb Hartley')['look_first']
        self.assertEqual([x['about'] for x in look], ['name'])
        self.assertIn(f'--to {CALEB}', look[0]['text'])

    def test_facts_that_all_came_from_one_merge(self):
        self.write(f'people/stubs/MERGED-INTO-{THOMAS}__hartley__tom_{OLD}.md',
                   f'---\nid: {OLD}\naliases: [{OLD}]\nname: Tom Hartley\nliving: false\nstatus: merged\n'
                   f'merged_into: {THOMAS}\nmerge_reason: One man\nmerged_date: 2026-06-20\nmerge_moved:\n'
                   f'  - file: sources/census/1880-census_{CENSUS}.md\n    claims: [{BIRTH}, {HOME}]\n---\n')
        self.index()
        look = self.plan(claims=[BIRTH])['look_first']
        self.assertEqual(look[0]['about'], 'merge')
        self.assertIn(f'confirm unmerge {OLD}', look[0]['command'])
        self.assertNotIn('merge', self.about(self.plan(claims=[BIRTH, WORK])))


class TestAlreadyThere(PlanCase):
    def twin(self, cid, **asked):
        return next(f for f in self.plan(to=THOMAS_JR, **asked)['moves']['facts'] if f['id'] == cid).get('twin')

    def test_the_same_fact_is_kept_as_superseded(self):
        twin = self.twin(MEMBER, sources=[ROSTER])
        self.assertEqual((twin['claim'], twin['match'], twin['result']), (JR_MEMBER, 'same', 'superseded'))

    def test_a_tie_the_receivers_own_fact_makes_is_not_written_twice(self):
        """The moved one is put aside, so it makes no tie; the first person's goes."""
        self.change('sources/newspaper/1871-notice_s-bbbbbbbbbb.md', '- value: Clerk',
                    claim('c-c000000000', 'marriage', 'Thomas Jr married Margaret', [THOMAS_JR, MARGARET],
                          extra=f'  roles: {{spouse: [{THOMAS_JR}, {MARGARET}]}}\n  date: 1871\n')
                    + '- value: Clerk')
        self.assertEqual(self.twin(WED, claims=[WED])['result'], 'superseded')
        said = ' '.join(t['text'] for t in self.plan(claims=[WED], to=THOMAS_JR)['moves']['ties'])
        self.assertIn('would no longer list Margaret Cole as a spouse', said)
        self.assertNotIn('would list', said)

    def test_a_list_the_receiver_is_on_already(self):
        out, _err = self.shown('--sources', ROSTER, '--to', THOMAS_JR, '--reason', 'x')
        self.assertIn('Thomas Hartley comes off the list of people', out)
        self.assertIn('Thomas Hartley Jr is on already', out)

    def test_only_the_lists_the_receiver_is_on_lose_a_name(self):
        """The quote and the printed name are the first person's until they pass on."""
        self.change('sources/other/roster_s-eeeeeeeeee.md', 'created:',
                    f'speakers: [{THOMAS}]\nquotes:\n  - speaker: {THOMAS}\n    text: I kept the books.\n'
                    f'named_as:\n  - person: {THOMAS}\n    as_written: T. Hartley\ncreated:')
        out, _err = self.shown('--sources', ROSTER, '--to', THOMAS_JR, '--reason', 'x')
        off = next(line for line in out.splitlines() if 'comes off' in line)
        passes = next(line for line in out.splitlines() if 'takes the place of' in line)
        for words in ('the speakers', 'a quote', 'the name as the record writes it'):
            self.assertNotIn(words, off)
            self.assertIn(words, passes)

    def test_a_death_record_marks_a_receiver_nobody_knew_had_died(self):
        self.assertEqual(len(self.plan(claims=[DEATH], to=THOMAS_JR)['moves']['living']), 1)
        self.assertEqual(self.plan(claims=[BIRTH], to=THOMAS_JR)['moves']['living'], [])

    def test_a_looser_one_moves(self):
        twin = self.twin(WORK, claims=[WORK])
        self.assertEqual((twin['claim'], twin['match'], twin['result']), (JR_WORK, 'maybe', 'moves'))

    def test_another_date_is_no_match(self):
        self.change('sources/newspaper/1871-notice_s-bbbbbbbbbb.md',
                    "persons: [\"[[p-bbbbbbbbbb]]\"]\n  status: accepted\n  reviewed: 2026-06-12\n"
                    '  confidence: medium\n  date: 1871', "persons: [\"[[p-bbbbbbbbbb]]\"]\n"
                    '  status: accepted\n  reviewed: 2026-06-12\n  confidence: medium\n  date: 1899')
        self.assertIsNone(self.twin(WORK, claims=[WORK]))

    def test_an_accepted_fact_is_not_put_aside_for_a_drafted_one(self):
        self.change('sources/other/roster_s-eeeeeeeeee.md',
                    f'"[[{THOMAS_JR}]]"]\n  status: accepted', f'"[[{THOMAS_JR}]]"]\n  status: suggested')
        twin = self.twin(MEMBER, claims=[MEMBER])
        self.assertEqual((twin['match'], twin['result']), ('same', 'moves'))
        self.assertIn(f'claim {JR_MEMBER} --status superseded', twin['command'])

    def test_two_organizations_are_two_memberships(self):
        rel = 'sources/other/roster_s-eeeeeeeeee.md'
        facts = [claim(cid, 'relationship', 'Member', [who], extra=f'  subtype: member-of\n  date: 1882\n{org}')
                 for cid, who, org in (('c-c000000000', THOMAS, '  value_org: Fairview Lodge\n'),
                                       ('c-d000000000', THOMAS_JR, '  value_org: Oak Hill Lodge\n'))]
        self.change(rel, '- value: Member of the Fairview lodge\n', ''.join(facts)
                    + '- value: Member of the Fairview lodge\n')
        asked = {'claims': ['c-c000000000']}
        twin = self.twin('c-c000000000', **asked)
        self.assertEqual((twin['match'], twin['result']), ('maybe', 'moves'))
        out, _err = self.shown('--claims', 'c-c000000000', '--to', THOMAS_JR, '--reason', 'x')
        self.assertIn('This one: relationship: Member, Fairview Lodge (1882)', out)
        self.assertIn('Theirs:   relationship: Member, Oak Hill Lodge (1882)', out)
        self.change(rel, 'Oak Hill Lodge', 'fairview lodge')
        self.assertEqual(self.twin('c-c000000000', **asked)['match'], 'same')
        self.change(rel, '  value_org: fairview lodge\n', '')
        self.assertEqual(self.twin('c-c000000000', **asked)['match'], 'maybe')

    def test_with_no_date_and_no_place_it_is_only_a_maybe(self):
        self.change('sources/census/1880-census_s-aaaaaaaaaa.md', '- value: Hartley household',
                    claim('c-c000000000', 'residence', 'Lived at 214 North 5th Street', [THOMAS])
                    + claim('c-d000000000', 'residence', 'Boarded at the Oak Street hotel', [THOMAS_JR])
                    + '- value: Hartley household')
        twin = self.twin('c-c000000000', claims=['c-c000000000'])
        self.assertEqual((twin['match'], twin['result']), ('maybe', 'moves'))

    def test_both_wordings_are_shown(self):
        for cid, words in ((WORK, ('Bookkeeper', 'Clerk')),
                           (MEMBER, ('Member of the Fairview lodge', 'Member of the Fairview Lodge.'))):
            out, _err = self.shown('--claims', cid, '--to', THOMAS_JR, '--reason', 'x')
            lines = out.splitlines()
            at = next(i for i, line in enumerate(lines) if 'This one:' in line)
            self.assertIn(words[0], lines[at])
            self.assertIn(words[1], lines[at + 1])

    def test_a_rejected_one_does_not_count(self):
        self.change('sources/other/roster_s-eeeeeeeeee.md',
                    f'"[[{THOMAS_JR}]]"]\n  status: accepted', f'"[[{THOMAS_JR}]]"]\n  status: rejected')
        self.assertIsNone(self.twin(MEMBER, claims=[MEMBER]))
        self.assertIsNone(self.twin(REJECTED, claims=[REJECTED]))

    def test_the_wording_of_a_vital_event_need_not_match(self):
        self.change('sources/census/1880-census_s-aaaaaaaaaa.md', f'- value: Hartley household',
                    claim('c-c000000000', 'birth', 'Born in New York about 1840', [THOMAS_JR],
                          extra='  date: 1840~\n  place_text: new york\n') + '- value: Hartley household')
        self.assertEqual(self.twin(BIRTH, claims=[BIRTH])['match'], 'same')


class TestRefusals(PlanCase):
    def refused(self, *words, **asked):
        said = self.said(self.plan(EXIT_FAILURE, **asked))
        for word in words:
            self.assertIn(word, said)

    def test_a_fact_that_names_both(self):
        self.write('sources/other/letter_s-ffffffffff.md', source(
            's-ffffffffff', 'Letter', [THOMAS, THOMAS_JR],
            [claim('c-c000000000', 'event', 'Father and son at the fair', [THOMAS, THOMAS_JR])], 'letter'))
        self.index()
        self.refused('c-c000000000', to=THOMAS_JR, claims=['c-c000000000'])

    def test_a_death_going_to_someone_living(self):
        self.change('people/stubs/hartley__thomas_p-bbbbbbbbbb.md', 'living: unknown', 'living: true')
        self.refused('--confirm-deceased', to=THOMAS_JR, claims=[DEATH])
        self.plan(EXIT_WARNINGS, to=THOMAS_JR, claims=[DEATH], confirm_deceased=True)

    def test_a_merged_record_on_either_side(self):
        self.write(f'people/stubs/MERGED-INTO-{THOMAS}__hartley__tom_{OLD}.md',
                   person_file(OLD, 'Tom', f'status: merged\nmerged_into: {THOMAS}\n'))
        self.index()
        self.refused(THOMAS, pid=OLD, claims=[BIRTH])
        self.refused(THOMAS, pid=THOMAS_JR, to=OLD, claims=[JR_WORK])

    def test_an_index_older_than_the_records(self):
        self.write('notes/new.md', 'New.\n')
        self.write('people/stubs/hartley__ethel_p-eeeeeeeeee.md', person_file(ETHEL, 'Ethel May Hartley'))
        self.refused('fha index', claims=[BIRTH])
        (self.root / '.cache' / 'index.sqlite').unlink()
        self.refused('fha index', claims=[BIRTH])

    def test_ids_that_are_not_here(self):
        self.refused('p-zzzzzzzzzz', pid='p-zzzzzzzzzz', claims=[BIRTH])
        self.refused('p-zzzzzzzzzz', to='p-zzzzzzzzzz', claims=[BIRTH])
        self.refused('c-zzzzzzzzzz', claims=['c-zzzzzzzzzz'])
        self.refused('s-zzzzzzzzzz', sources=['s-zzzzzzzzzz'])

    def test_a_fact_or_a_record_about_somebody_else(self):
        self.refused(JR_WORK, claims=[JR_WORK])
        self.refused(CENSUS, pid=SUSAN, sources=[CENSUS])

    def test_both_a_name_and_a_person_or_neither(self):
        self.refused('--as', '--to', to=THOMAS_JR, as_name='Tom', claims=[BIRTH])
        self.refused('--as', '--to', to=None, claims=[BIRTH])

    def test_the_same_person_on_both_sides(self):
        self.refused('same person', to=THOMAS, claims=[BIRTH])

    def test_apply_is_not_there_yet(self):
        self.refused('plan', '--apply', claims=[BIRTH], apply=True)

    def test_mistyped(self):
        for asked in ({}, {'claims': [BIRTH], 'reason': ' '}, {'claims': ['birth']}, {'claims': [CENSUS]}):
            with self.subTest(asked):
                self.plan(EXIT_ERRORS, **asked)
        self.shown('--claims', BIRTH, '--as', 'Tom', code=EXIT_ERRORS)      # no --reason


class TestTheCommand(PlanCase):
    def test_json_is_all_of_stdout(self):
        out, _err = self.shown('--claims', f'{BIRTH},{WORK}', '--as', 'Tom Hartley', '--reason', 'x', '--json')
        data = json.loads(out)['data']
        self.assertEqual(sorted(data), ['counts', 'look_first', 'moves', 'names', 'not_same_person', 'person',
                                        'reason', 'second', 'status', 'stays'])
        self.assertEqual(sorted(data['moves']), ['events', 'facts', 'living', 'photos', 'records', 'ties'])
        self.assertEqual(sorted(data['stays']), ['events', 'links', 'notes', 'own_fields', 'photos',
                                                 'photos_known', 'ties'])
        self.assertEqual((data['status'], data['person']['id'], data['second']['new']), ('planned', THOMAS, True))
        self.assertNotIn(person_split.NEW_PERSON, out)

    def test_a_refusal_in_json(self):
        out, _err = self.shown('--claims', 'c-zzzzzzzzzz', '--as', 'Tom', '--reason', 'x', '--json',
                               code=EXIT_FAILURE)
        self.assertFalse(json.loads(out)['ok'])

    def test_the_count_is_said_and_nothing_is_done(self):
        out, _err = self.shown('--claims', f'{BIRTH},{WORK}', '--as', 'Tom Hartley', '--reason', 'x')
        self.assertIn('2 facts in 2 records', out)
        self.assertIn('Nothing has been changed', out)

    def test_a_clean_plan(self):
        dora = 'p-hhhhhhhhhh'
        self.write('people/stubs/hartley__dora_p-hhhhhhhhhh.md', person_file(dora, 'Dora Hartley'))
        self.write('sources/other/school_s-ffffffffff.md', source(
            's-ffffffffff', 'School list', [dora], [claim('c-c000000000', 'event', 'At school', [dora])], 'other'))
        self.write('sources/other/school2_s-gggggggggg.md', source(
            's-gggggggggg', 'School list 2', [dora], [claim('c-d000000000', 'event', 'Again', [dora])], 'other'))
        self.index()
        self.plan(EXIT_CLEAN, pid=dora, as_name='Dora Cole', claims=['c-c000000000'])

    def a_wedding_and_nothing_else(self, dora_ties='', jr_ties='relationships: []\n'):
        """Dora's wedding goes to the second Thomas, and no list of the plan has
        anything in it but the tie."""
        dora, ben, wed = 'p-hhhhhhhhhh', 'p-jjjjjjjjjj', 'c-c000000000'
        self.write('people/stubs/hartley__dora_p-hhhhhhhhhh.md', person_file(
            dora, 'Dora Hartley', f'living: false\n{dora_ties}'))
        self.write('people/stubs/cole__ben_p-jjjjjjjjjj.md', person_file(ben, 'Ben Cole', 'living: false\n'))
        self.write('people/stubs/hartley__thomas_p-bbbbbbbbbb.md', person_file(
            THOMAS_JR, 'Thomas Hartley Jr', f'living: false\n{jr_ties}'))
        for sid, cid, kind in ('s-ffffffffff', wed, 'marriage'), ('s-gggggggggg', 'c-d000000000', 'note'):
            self.write(f'sources/other/x_{sid}.md', source(sid, 'Paper', [dora, ben], [
                claim(cid, kind, 'Dora and Ben', [dora, ben],
                      extra=f'  roles: {{spouse: [{dora}, {ben}]}}\n' if kind == 'marriage' else '')], 'other'))
        self.index()
        return dora, wed

    def test_a_tie_he_has_to_put_right_is_not_a_clean_plan(self):
        dora, wed = self.a_wedding_and_nothing_else()
        self.plan(EXIT_CLEAN, pid=dora, to=THOMAS_JR, claims=[wed])
        # A list on one line that the tools cannot add to.
        self.a_wedding_and_nothing_else(
            jr_ties=f'relationships: [{{to: "[[{CALEB}]]", type: parent, claims: [c-e000000000]}}]\n')
        ties = self.plan(EXIT_WARNINGS, pid=dora, to=THOMAS_JR, claims=[wed])['moves']['ties']
        self.assertTrue(any(t['check'] for t in ties), ties)
        # A tie with his own note, which stays with nothing behind it.
        self.a_wedding_and_nothing_else(
            dora_ties=f'relationships:\n  - to: "[[p-jjjjjjjjjj|Ben Cole]]"\n    type: spouse\n    claims: ["[[{wed}]]"]\n'
                      '    note: Grandmother said so\n')
        ties = self.plan(EXIT_WARNINGS, pid=dora, to=THOMAS_JR, claims=[wed])['moves']['ties']
        self.assertTrue(any(t['check'] and 'would still list' in t['text'] for t in ties), ties)

    def test_only_the_files_it_needs_are_opened(self):
        """A large archive has tens of thousands of records."""
        opened, watching = [], [False]
        sys.addaudithook(lambda name, args: opened.append(str(args[0]))
                         if watching[0] and name == 'open' and str(args[0]).endswith('.md') else None)

        def count():
            opened.clear()
            watching[0] = True
            try:
                person_split.run_split(self.root, THOMAS, as_name='Thomas Hartley Jr', reason='x', claims=[WED])
            finally:
                watching[0] = False
            return {Path(p).name for p in opened}
        few = count()
        for n in range(60):
            code = f'{n:03}'.translate(str.maketrans('ilou', 'jkmn'))
            self.write(f'people/stubs/reed__ada_p-zzzzzzz{code}.md', person_file(f'p-zzzzzzz{code}', f'Ada Reed {n}'))
            self.write(f'sources/other/x_s-zzzzzzz{code}.md', source(
                f's-zzzzzzz{code}', f'Record {n}', [f'p-zzzzzzz{code}'],
                [claim(f'c-zzzzzzz{code}', 'event', 'There', [f'p-zzzzzzz{code}'])], 'other'))
        self.index()
        self.assertEqual(count(), few)
        self.assertLessEqual(len(few), 9)

    def test_links_by_file_name(self):
        """`links: obsidian`: the plan reads them, and writes nothing either."""
        self.write('fha.yaml', FILES['fha.yaml'] + 'links: obsidian\n')
        self.index()
        self.assertTrue(self.plan(claims=[WED])['moves']['ties'])


if __name__ == '__main__':
    unittest.main()
