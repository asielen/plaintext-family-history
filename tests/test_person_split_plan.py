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
import re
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
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS, claims_in_text  # noqa: E402
from _lib import fha_launcher, load_fha_yaml, parse_frontmatter_strict, shell_quote  # noqa: E402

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

    def run_commands(self, commands):
        """Type each printed command, as he would."""
        for command in commands:
            words = shlex.split(command)
            self.assertEqual(words[:2], ['fha', 'person'])
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(person._standalone_main([*words[2:], '--root', str(self.root)]), 0,
                                 f'{command}: {err.getvalue()}')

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
        # `--remove` would take his guess that she is his sister along with it.
        self.assertEqual([t['commands'] for t in ties], [[f'fha person relate {THOMAS_JR} --sibling {SUSAN}'],
                                                         [f'fha person relate {SUSAN} --parent {THOMAS_JR}']])
        for tie in ties:
            self.assertIn('take it out of the record of', tie['by_hand'][-1])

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
        self.assertEqual(susan['by_hand'], ['Before you take it from Thomas Hartley, copy these lines over by hand: '
                                            'hypothesis: h-bbbbbbbbbb; '
                                            f'source: [[{NOTICE}]]; note: Aunt Rose said so'])
        out, _err = self.shown('--claims', BIRTH, '--to', THOMAS_JR, '--reason', 'x')
        self.assertIn('note: Aunt Rose said so', out)
        self.run_commands(caleb['commands'] + susan['commands'])

    def test_a_birth_does_not_prove_a_guess_of_adoption(self):
        """Caleb is his father by birth, and was he adopted by him too? The guess stays a question."""
        rel, born = 'people/stubs/hartley__thomas_p-aaaaaaaaaa.md', 'c-c000000000'
        self.write('sources/vital/thomas_s-ffffffffff.md', source('s-ffffffffff', 'Baptism', [THOMAS, CALEB], [
            claim(born, 'relationship', 'Thomas, son of Caleb', [THOMAS, CALEB],
                  extra=f'  subtype: biological\n  roles: {{child: {THOMAS}, parent: {CALEB}}}\n')], 'vital-record'))
        entry = '    type: parent\n'
        for nature, listed in ('adoptive', True), ('biological', False):
            with self.subTest(nature):
                self.change(rel, entry, f'    type: parent\n    subtype: {nature}\n    status: hypothesis\n')
                entry = f'    type: parent\n    subtype: {nature}\n    status: hypothesis\n'
                ties = self.plan(claims=[WORK], to=THOMAS_JR)['stays']['ties']
                self.assertEqual(CALEB in [t['person'] for t in ties], listed)
        for nature, listed in ('adoptive', True), ('biological', False):
            with self.subTest(nature, on='his father'):
                self.write('people/stubs/hartley__caleb_p-cccccccccc.md', person_file(
                    CALEB, 'Caleb Hartley', f'living: false\nrelationships:\n  - to: "[[{THOMAS}]]"\n    type: child\n'
                                            f'    subtype: {nature}\n    status: hypothesis\n'))
                self.index()
                ties = self.plan(claims=[WORK], to=THOMAS_JR)['stays']['ties']
                self.assertEqual(CALEB in [t['on'] for t in ties], listed)

    def test_facts_are_said_in_words(self):
        """An id alone tells him nothing."""
        out, _err = self.shown('--claims', f'{WORK},{BIRTH}', '--as', 'Tom Hartley', '--reason', 'x')
        self.assertIn(f'residence: Hartley household in Fairview (June 1880) [{HOME}]', out)
        out, _err = self.shown('--claims', f'{WED},{DEATH},{CHILD}', '--to', THOMAS_JR, '--reason', 'x')
        columns = next(part for part in out.split('\n\n') if part.startswith('THE TWO LIVES'))
        for line in out.replace(columns, '').splitlines():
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

    def catalog(self, *photos):
        """A photo list. Each photo: (path, its record, the keywords in the
        file, how each person is found in it, its group, a name on a face)."""
        import photoindex
        db = self.root / '.cache' / 'photos.sqlite'
        db.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.executescript(photoindex._DDL)
            for path, sid, words, people, group, face in photos:
                conn.execute('INSERT INTO photos(path, source_id, group_id) VALUES (?,?,?)', (path, sid, group))
                conn.executemany('INSERT INTO photo_keywords VALUES (?,?)', [(path, word) for word in words])
                conn.executemany('INSERT INTO photo_people VALUES (?,?,?)', [(path, *who) for who in people.items()])
                if face:
                    conn.execute("INSERT INTO photo_face_regions VALUES (?,?,'Face','')", (path, face))
            conn.commit()

    @staticmethod
    def marked(path, sid, *ids, group=None):
        """A photo with these ids in the file."""
        return path, sid, ids, {pid.lower(): 'pid-keyword' for pid in ids}, group, None

    def three_photos(self):
        """One the census uses, one it shares with the notice, one no record uses."""
        self.catalog(*(self.marked(path, sid, THOMAS) for path, sid in (
            ('photos/a.jpg', CENSUS), ('photos/b.jpg', CENSUS), ('photos/c.jpg', None))))
        self.change('sources/newspaper/1871-notice_s-bbbbbbbbbb.md', 'created:',
                    'files:\n  - file: photos/b.jpg\n    role: front\ncreated:')

    def photos(self, **asked):
        """(photos that are likely the second person's, the rest that are marked)"""
        stays = self.plan(**{'sources': [CENSUS], 'photos': True, **asked})['stays']
        return [p['path'] for p in stays['photos_likely_theirs']], stays['photos']

    def test_photos_are_told_apart_only_when_asked(self):
        self.three_photos()
        self.assertEqual(self.photos(photos=False), ([], ['photos/a.jpg', 'photos/b.jpg', 'photos/c.jpg']))
        self.assertEqual(self.photos(), (['photos/a.jpg'], ['photos/b.jpg', 'photos/c.jpg']))

    def test_the_commands_for_a_photo_that_is_likely_the_sons(self):
        """Whole lines that PowerShell runs as pasted, whatever is in the file's name."""
        for path in 'photos/a.jpg', 'photos/the farm/a.jpg', 'photos/a&b.jpg', 'photos/cost $5 ride.jpg':
            with self.subTest(path):
                self.catalog(self.marked(path, CENSUS, THOMAS))
                out, _err = self.shown('--sources', CENSUS, '--to', THOMAS_JR, '--reason', 'x', '--photos')
                name, fha = shell_quote(path), fha_launcher()
                for command in (f'    {fha} photoindex', f'      {fha} photoindex untag-person {name} {THOMAS}',
                                f'      {fha} photoindex tag-person {THOMAS_JR} --paths {name}'):
                    self.assertIn(command, out.splitlines())
        self.assertIn('it reads only photos that changed', out)
        self.assertIn('The split changes no photo.', out)
        self.assertNotIn('The mark on', out)

    def test_a_name_on_a_face_is_not_a_mark(self):
        """No id is in the file, so there is none to take off."""
        for via in 'face-tag', 'name-match':
            with self.subTest(via):
                self.catalog(('photos/a.jpg', CENSUS, (), {THOMAS: via}, None, 'Thomas Hartley'))
                self.assertEqual(self.photos(), ([], []))
                stays = self.plan(sources=[CENSUS])['stays']
                self.assertEqual((stays['photos'], stays['photos_by_face']), ([], ['photos/a.jpg']))
                out, _err = self.shown('--sources', CENSUS, '--as', 'Tom', '--reason', 'x', '--photos')
                self.assertNotIn('photo marked with', out)
                self.assertNotIn('untag-person', out)
                self.assertIn('photos/a.jpg', out)

    def test_only_the_version_that_carries_the_mark_is_listed(self):
        """The photo list gives a mark on the back to the front as well."""
        found = {THOMAS: 'pid-keyword'}
        self.catalog(('photos/a.jpg', CENSUS, (), found, 'a', None), ('photos/a-back.jpg', None, (THOMAS,), found, 'a', None))
        self.assertEqual(self.photos(photos=False), ([], ['photos/a-back.jpg']))
        self.assertEqual(self.photos(), (['photos/a-back.jpg'], []))

    def test_a_record_that_stays_and_uses_another_version_keeps_it(self):
        self.catalog(self.marked('photos/a.jpg', CENSUS, THOMAS, group='a'),
                     ('photos/a-back.jpg', NOTICE, (), {THOMAS: 'pid-keyword'}, 'a', None))
        self.assertEqual(self.photos(), ([], ['photos/a.jpg']))

    def test_a_record_that_stays_keeps_it_however_it_writes_the_path(self):
        self.catalog(self.marked('photos/a.jpg', CENSUS, THOMAS))
        text = (self.root / 'sources/newspaper/1871-notice_s-bbbbbbbbbb.md').read_text(encoding='utf-8')
        for written in 'photos/a.jpg', 'photos\\a.jpg', 'Photos\\A.JPG':
            with self.subTest(written):
                self.write('sources/newspaper/1871-notice_s-bbbbbbbbbb.md',
                           text.replace('created:', f'files:\n  - file: {written}\n    role: front\ncreated:'))
                self.index()
                self.assertEqual(self.photos(), ([], ['photos/a.jpg']))

    def scanned(self, *photos):
        """The photo list as a scan makes it: who is in a photo, for each version."""
        import photoindex
        self.catalog(*((path, sid, words, {}, group, face) for path, sid, words, group, face in photos))
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'photos.sqlite')) as conn:
            photoindex._rebuild_photo_people(conn, self.root)
            conn.commit()

    def test_a_name_on_the_front_and_the_mark_on_the_back_are_both_listed(self):
        for sid in None, CENSUS:
            with self.subTest(sid):
                self.scanned(('photos/a.jpg', sid, (), 'a', 'Thomas Hartley'), ('photos/a-back.jpg', None, (THOMAS,), 'a', None))
                stays = self.plan(sources=[CENSUS])['stays']
                self.assertEqual((stays['photos'], stays['photos_by_face']), (['photos/a-back.jpg'], ['photos/a.jpg']))

    def test_the_mark_is_found_when_the_record_names_him_on_another_version(self):
        self.scanned(('photos/a.jpg', CENSUS, (), 'a', None), ('photos/a.tif', None, (THOMAS,), 'a', None))
        self.assertEqual(self.photos(), (['photos/a.tif'], []))

    def test_the_mark_of_the_second_person_is_found_on_another_version_too(self):
        self.change('sources/census/1880-census_s-aaaaaaaaaa.md', 'people:\n', f'people:\n  - "[[{THOMAS_JR}]]"\n')
        self.scanned(('photos/a.jpg', CENSUS, (THOMAS,), 'a', None), ('photos/a.tif', None, (THOMAS_JR,), 'a', None))
        self.assertEqual(self.photos(to=THOMAS_JR), ([], ['photos/a.jpg']))

    def test_a_name_on_a_face_that_is_somebody_elses_is_not_listed(self):
        """He said whose face the name is, or two people have it."""
        for extra in 'face_tags: [Thomas Hartley]\n', 'name_variants: [Thomas Hartley]\n':
            with self.subTest(extra):
                self.write('people/stubs/hartley__thomas_p-bbbbbbbbbb.md',
                           person_file(THOMAS_JR, 'Thomas Hartley Jr', f'living: unknown\n{extra}'))
                self.index()
                self.scanned(('photos/a.jpg', None, (), 'a', 'Thomas Hartley'), ('photos/a-back.jpg', None, (THOMAS,), 'a', None))
                self.assertEqual(self.plan(sources=[CENSUS])['stays']['photos_by_face'], [])

    def test_a_photo_marked_with_both_is_for_him_to_look_at(self):
        self.catalog(self.marked('photos/a.jpg', CENSUS, THOMAS, THOMAS_JR))
        self.assertEqual(self.photos(to=THOMAS_JR), ([], ['photos/a.jpg']))

    def test_a_photo_that_is_not_on_disk_gets_no_command(self):
        self.catalog(self.marked('MISSING:photos/a.jpg', CENSUS, THOMAS))
        self.assertEqual(self.photos(), ([], ['photos/a.jpg']))

    def test_a_photo_marked_with_the_merged_id(self):
        self.write(f'people/stubs/MERGED-INTO-{THOMAS}__hartley__tom_{OLD}.md', person_file(
            OLD, 'Tom Hartley', f'living: false\nstatus: merged\nmerged_into: {THOMAS}\n'))
        self.index()
        self.catalog(self.marked('photos/a.jpg', CENSUS, OLD.upper()), self.marked('photos/c.jpg', None, OLD))
        stays = self.plan(sources=[CENSUS], photos=True, to=THOMAS_JR)['stays']
        self.assertEqual(stays['photos'], ['photos/c.jpg'])
        self.assertEqual(stays['photos_likely_theirs'], [{'path': 'photos/a.jpg', 'commands': [
            f'{fha_launcher()} photoindex untag-person {shell_quote("photos/a.jpg")} {OLD}',
            f'{fha_launcher()} photoindex tag-person {THOMAS_JR} --paths {shell_quote("photos/a.jpg")}']}])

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


class TestNoPrintedCommandDestroysAnything(PlanCase):
    """Every command the plan prints is run on an archive where the split has
    been made. `--remove` takes every tie between two people that no fact makes,
    so where there is more than one it must not be what he is told to run."""

    TOM, JR = 'people/stubs/hartley__thomas_p-aaaaaaaaaa.md', 'people/stubs/hartley__thomas_p-bbbbbbbbbb.md'
    ETH, SUE = 'people/stubs/hartley__ethel_p-eeeeeeeeee.md', 'people/stubs/cole__susan_p-ffffffffff.md'

    @staticmethod
    def tie(to, kind, *more, guess=True):
        return (f'  - to: "[[{to}]]"\n    type: {kind}\n' + ''.join(f'    {line}\n' for line in more)
                + ('    status: hypothesis\n' if guess else ''))

    def carry_out(self, **asked):
        """The plan, and the archive as it is once the split has been made."""
        plan = self.plan(to=THOMAS_JR, **asked)
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn:
            split = person_split._Split(self.root, conn, THOMAS, THOMAS_JR, None, False, False)
            split.plan(asked.get('claims', []), asked.get('sources', []))
        for sid, text in split.texts.items():
            self.write(split.records[sid]['path'], text)
        for path, edit in split.tie_edits.items():
            self.write(path.relative_to(self.root).as_posix(), edit['after'])
        self.index()
        return plan

    def ties(self):
        """{(whose record, whom, kind, nature, note, guess)} over the four of them."""
        out = set()
        for pid, rel in (THOMAS, self.TOM), (THOMAS_JR, self.JR), (ETHEL, self.ETH), (SUSAN, self.SUE):
            for e in parse_frontmatter_strict((self.root / rel).read_text('utf-8')).get('relationships') or []:
                whom = next(p for p in (THOMAS, THOMAS_JR, ETHEL, SUSAN, CALEB, MARGARET) if p in e['to'])
                out.add((pid, whom, e['type'], e.get('subtype'), e.get('note'), e.get('status')))
        return out

    def printed(self, plan):
        """Every `fha person relate` the page shows, and the ones under each tie."""
        page = person_split.render(plan)
        return [' '.join(c.split()) for c in re.findall(r'(fha person relate p-[^`\n]+)', page)]

    def test_a_guess_of_adoption_when_the_birth_moves(self):
        """The reviewer's case: the fact makes Ethel the son's child by birth.
        It says nothing of the adoption, which both of them must not lose."""
        for both in False, True:
            with self.subTest(on_both_records=both):
                self.setUp()
                self.change(self.TOM, 'external_ids:', self.tie(ETHEL, 'child', 'subtype: adoptive') + 'external_ids:')
                self.write(self.ETH, person_file(ETHEL, 'Ethel Hartley', 'living: false\nrelationships:\n' + (
                    self.tie(THOMAS, 'parent', 'subtype: adoptive') if both else
                    self.tie(SUSAN, 'sibling'))))
                self.index()
                plan = self.carry_out(claims=[CHILD])
                tie, = [t for t in plan['stays']['ties'] if t['person'] == ETHEL]
                self.assertEqual(tie['commands'], [])
                self.assertIn('by hand', ' '.join(tie['by_hand']))
                self.assertIn('subtype: adoptive', ' '.join(tie['by_hand']))
                before = self.ties()
                self.run_commands([c for c in self.printed(plan) if ETHEL in c])
                self.assertEqual(self.ties(), before)
                self.assertIn((THOMAS, ETHEL, 'child', 'adoptive', None, 'hypothesis'), before)

    def test_the_commands_of_one_tie_leave_every_other_tie(self):
        """Tie by tie: what he does not hand over is still where it was, and
        what he does hand over is on the other record, or is still on the first."""
        cases = {
            'two kinds': [self.tie(SUSAN, 'sibling'), self.tie(SUSAN, 'spouse')],
            'two natures': [self.tie(ETHEL, 'child', 'subtype: adoptive'), self.tie(ETHEL, 'child', 'subtype: step')],
            'one he is sure of': [self.tie(SUSAN, 'sibling', guess=False), self.tie(SUSAN, 'spouse')],
            'one kind': [self.tie(SUSAN, 'spouse')],
        }
        elsewhere = {'nothing on hers': [], 'another kind on hers': [self.tie(THOMAS, 'parent')],
                     'the same on hers': [self.tie(THOMAS, 'spouse')]}
        theirs = {'none on the second': '', 'one of another nature on the second': self.tie(SUSAN, 'spouse', 'subtype: civil')
                  + self.tie(ETHEL, 'child', 'subtype: foster'),
                  'the same on the second': self.tie(SUSAN, 'spouse')}
        for case, mine in cases.items():
            for hers, on_hers in elsewhere.items():
                for his, on_his in theirs.items():
                    self.one_by_one(f'{case}, {hers}, {his}', mine, on_hers, on_his)

    def one_by_one(self, case, mine, on_hers, on_his):
        notice = 'sources/newspaper/1871-notice_s-bbbbbbbbbb.md'

        def lay():
            self.write(notice, FILES[notice])
            self.write(self.TOM, person_file(THOMAS, 'Thomas Hartley', 'living: false\nrelationships:\n' + ''.join(mine)))
            self.write(self.SUE, person_file(SUSAN, 'Susan Cole', 'living: false\n' + (
                'relationships:\n' + ''.join(on_hers) if on_hers else '')))
            self.write(self.JR, person_file(THOMAS_JR, 'Thomas Hartley Jr', 'living: false\n' + (
                'relationships:\n' + on_his if on_his else 'relationships: []\n')))
            self.index()
        lay()
        count = len(self.plan(claims=[WORK], to=THOMAS_JR)['stays']['ties'])
        self.assertGreaterEqual(count, len(mine), case)
        for n in range(count):
            with self.subTest(case, tie=n):
                lay()
                plan = self.carry_out(claims=[WORK])
                tie, before = plan['stays']['ties'][n], self.ties()
                self.run_commands(tie['commands'])
                after = self.ties()
                handed = (tie['type'] if tie['on'] == THOMAS else
                          {'parent': 'child', 'child': 'parent'}.get(tie['type'], tie['type']))
                for gone in before - after:
                    # Only this tie, off the first person's side and its mirror, and the second has it.
                    self.assertIn(THOMAS, gone[:2])
                    self.assertIn(tie['person'], gone[:2])
                    kind = gone[2] if gone[0] == THOMAS else {'parent': 'child', 'child': 'parent'}.get(gone[2], gone[2])
                    self.assertEqual(kind, handed)
                    swapped = tuple(THOMAS_JR if x == THOMAS else x for x in gone[:4])
                    self.assertIn(swapped, {x[:4] for x in after})

    def test_the_line_about_a_tie_left_with_no_fact(self):
        """It has a `--remove` of its own, which would take the guess beside it too."""
        self.change(self.TOM, f'    type: child\n    claims: ["[[{CHILD}]]"]\n',
                    f'    type: child\n    claims: ["[[{CHILD}]]"]\n    note: She said so\n' + self.tie(ETHEL, 'sibling'))
        plan = self.carry_out(claims=[CHILD])
        self.assertIn('would still list', str(plan['moves']['ties']))
        before = self.ties()
        self.run_commands([c for c in self.printed(plan) if ETHEL in c and '--remove' in c])
        self.assertEqual(self.ties(), before)
        self.assertIn('by hand', ' '.join(t['text'] for t in plan['moves']['ties']))

    def test_a_command_for_the_whole_archive_is_called_that(self):
        self.change(self.JR, 'relationships: []\n', '')
        said = [t['text'] for t in self.plan(claims=[WED], to=THOMAS_JR)['moves']['ties'] if '--fix-' in t['text']]
        self.assertEqual(len(said), 1)
        self.assertIn('in the whole archive', said[0])

    def test_the_other_commands_change_the_one_thing_they_say(self):
        import claim as claim_tool
        roster = 'sources/other/roster_s-eeeeeeeeee.md'
        self.change(roster, f'persons: ["[[{THOMAS_JR}]]"]\n  status: accepted',
                    f'persons: ["[[{THOMAS_JR}]]"]\n  status: suggested')
        plan = self.plan(claims=[MEMBER, DEATH], to=THOMAS_JR)
        twin = next(f['twin'] for f in plan['moves']['facts'] if f['id'] == MEMBER)
        living = next(x['command'] for x in plan['look_first'] if x['about'] == 'living')

        def changed(run):
            before = tree(self.root)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                run()
            after = tree(self.root)
            return {rel for rel in before | after if before.get(rel) != after.get(rel) and not rel.startswith('.cache')}
        self.assertEqual(changed(lambda: claim_tool._standalone_main(
            [*shlex.split(twin['command'])[2:], '--root', str(self.root)])), {roster})
        facts = {c['id']: c for c in claims_in_text((self.root / roster).read_text('utf-8'))}
        self.assertEqual([facts[c]['status'] for c in (MEMBER, JR_MEMBER, REJECTED)],
                         ['accepted', 'superseded', 'rejected'])
        old = (self.root / self.TOM).read_text('utf-8')
        self.assertEqual(changed(lambda: self.run_commands([living])), {self.TOM})
        self.assertEqual((self.root / self.TOM).read_text('utf-8'), old.replace('living: false', 'living: unknown'))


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


class TestEveryPlaceThatNamesAPerson(PlanCase):
    """Three reviews in a row found a place the plan did not look. This is the
    list of them, by kind of file and field (SPEC §9, §12, §14, §15, §15a, §17,
    A.8, A.10). A new one fails here until it is given a line."""

    # What he wrote: (file, what is in it with {} where the person stands).
    # Each is tried with his id, with the id of a record merged into his, and
    # with his bare name, and has to be shown.
    RECORD = 'sources/newspaper/1871-notice_s-bbbbbbbbbb.md'
    EVENT_FILE = 'events/wedding_e-aaaaaaaaaa.md'
    WORDS = {
        'a note': ('notes/ideas.md', 'I think {} went west.\n'),
        'a family name page': ('notes/surnames/hartley.md', 'It began with {}.\n'),
        'the home page': ('notes/home.md', 'We come from {}.\n'),
        'the discoveries': ('notes/discoveries.md', '- 2026-07-03: Found {}.\n'),
        'a story': ('notes/narratives/west.md', '---\ntitle: West\n---\n\n{} went west.\n'),
        "a story's people": ('notes/narratives/west.md', '---\ntitle: West\npeople:\n  - "{}"\n---\n\nHe went.\n'),
        "a story's author": ('notes/narratives/west.md', '---\ntitle: West\nauthor: "{}"\n---\n\nWe went.\n'),
        'a question': ('notes/questions.md', '# Q\n\n## Q: Who was it?\n- status: open\n- context: {} knew\n'),
        'a search': ('notes/research-log.md', '- date: 2026-06-12\n  question: "death of {}"\n  result: nil\n'),
        'a record to get': ('notes/records-to-get.md', '# Get\n\n- A will of {}. Free.\n'),
        'a note waiting in the inbox': ('inbox/letter.notes.md', 'A letter from {}.\n'),
        'the first page': ('START_HERE.md', 'This began with {}.\n'),
        "a question in somebody else's research file": (
            'people/stubs/cole__margaret_research_p-dddddddddd.md',
            f'---\nid: {MARGARET}\n---\n\n## Open Questions\n\n## Q: Whom did she marry?\n- context: {{}} perhaps\n'),
        "somebody else's life story": (
            'people/stubs/cole__margaret_p-dddddddddd.md',
            person_file(MARGARET, 'Margaret Cole', body=f'\nShe married {{}} [[{WED}]].\n')),
        "somebody else's summary": (
            'people/stubs/cole__margaret_p-dddddddddd.md',
            person_file(MARGARET, 'Margaret Cole', f'living: false\nsummary: "Wife of {{}} [[{WED}]]"\n')),
        "a place's page": ('places/fairview_l-aaaaaaaaaa.md',
                           f'---\naliases: [l-aaaaaaaaaa, Fairview]\n---\n\n# Fairview\n\n## Stories\n{{}} married here [[{WED}]].\n'),
        'the list of places': ('places/places.yaml',
                               f'- id: l-aaaaaaaaaa\n  name: Fairview\n  notes: "{{}} married here [[{WED}]]"\n'),
        'the note under the title of a record': (RECORD, 'display_note: "{} married here."\n', 'created:'),
        "a fact's own note": (RECORD, '  notes: "{} was a guest."\n', '  reviewed:'),
        "a record's notes": (RECORD, '\n## Notes\n{} kept it.\n', None),
        "an event's summary": (EVENT_FILE, 'summary: "{} married."\n', 'created:'),
        "an event's story": (EVENT_FILE, '{} married.\n', None),
    }
    # A bare id, with no brackets round it, where SPEC writes one.
    BARE = {
        'the person the archive is centred on': ('fha.yaml', FILES['fha.yaml'] + 'root_person: {}\n'),
        'a person on the site': ('fha.yaml', FILES['fha.yaml'] + 'site:\n  featured_person: {}\n'),
        'the refs of a question': ('notes/questions.md', '# Q\n\n## Q: Who?\n- refs: [c-e000000000, {}]\n'),
        'the refs in his own research file': (
            'people/stubs/hartley__thomas_research_p-aaaaaaaaaa.md',
            f'---\nid: {THOMAS}\n---\n\n## Open Questions\n\n## Q: Where was he?\n- refs: [{{}}]\n'),
        "the refs in somebody else's": (
            'people/stubs/cole__margaret_research_p-dddddddddd.md',
            f'---\nid: {MARGARET}\n---\n\n## Open Questions\n\n## Q: Where was she?\n- refs: [{MARGARET}, {{}}]\n'),
        'the refs of a record to get': ('notes/records-to-get.md', '# Get\n\n- A will. Free. Refs: {}\n'),
        'who can answer': ('notes/questions.md', '# Q\n\n## Q: Who?\n- ask: {}\n'),
        'a note': ('notes/ideas.md', 'See {}.\n'),
    }
    # The fields the tools read, which are moved or shown with the record.
    FIELDS = {
        'people': None, 'tested_person': 'tested_person: "{}"\n', 'speakers': 'speakers: ["{}"]\n',
        'quotes': 'quotes:\n  - speaker: "{}"\n    text: Hello.\n',
        'named_as': 'named_as:\n  - person: "{}"\n    as_written: T. Hartley\n',
    }
    # Places that name a person and are left out on purpose.
    LEFT_OUT = {
        'notes/cooccur_dismissed.json': 'what he decided about the first person still holds for him; the "not the '
                                        'same person" pair of these two is read and said',
        'notes/gedcom-imports/*.csv': 'which record each person of an imported file became, a log of that day',
        'notes/obsidian/canvas/*.canvas': 'made again by the tools',
        'notes/site-pages/*.html': 'finished pages of his own that no tool reads',
        'generated/': 'made again by the tools', 'docs/': 'the manual',
        'documents/': 'the originals and their transcripts, which are never changed',
        'inbox/processed/': 'the originals of what is filed',
        'set-aside/': 'out of the archive',
        'places/ files of his that are no place page': 'the index does not read them',
        "a merged person's page": 'nobody reads it, and the ties to it go through the merge',
        'the caption in a photo': 'words, not a link; the photo itself is listed when it is marked with him',
        "somebody else's page that only names him": 'it is still about them, and says nothing of what moves',
    }
    # Every table of the index that says who somebody is, and what reads it.
    TABLES = {
        'persons': 'the two people', 'person_variants': 'own_fields', 'person_face_tags': 'own_fields',
        'person_files': 'notes', 'person_external': 'own_fields', 'person_other_pages': 'own_fields',
        'source_named_as': 'records', 'claim_persons': 'facts', 'claim_role_people': 'facts',
        'open_names': 'names', 'source_people': 'records', 'relationships': 'ties', 'search_log': 'notes',
        'hypotheses': 'notes', 'hypothesis_persons': 'notes', 'citations': 'notes', 'aliases': 'names',
        'names_in_sources': 'names', 'names_in_links': 'names', 'event_people': 'events',
    }

    def setUp(self):
        super().setUp()
        self.write(f'people/stubs/MERGED-INTO-{THOMAS}__hartley__tom_{OLD}.md', person_file(
            OLD, 'Tommy Boy', f'living: false\nstatus: merged\nmerged_into: {THOMAS}\n'))

    def places(self, **asked):
        """Every file the plan points at, for a second person of the same name."""
        plan = self.plan(as_name='Thomas Hartley', **asked)
        names = plan['names'] or {}
        return {x['path'] for x in (*plan['stays']['notes'], *(names.get('prose') or ()), *(names.get('pin') or ()))}

    def put(self, rel, text, before=None, add=False):
        old = (self.root / rel).read_text('utf-8') if (self.root / rel).is_file() else ''
        self.write(rel, text if not add else old + text if before is None else old.replace(before, text + before, 1))
        return old

    def back(self, rel, old):
        if old:
            self.write(rel, old)
        else:
            (self.root / rel).unlink()

    def test_what_he_wrote_is_shown(self):
        spelled = {'his id': f'[[{THOMAS}|Thomas]]', 'the merged id': f'[[{OLD}|Tom]]', 'his name': '[[Thomas Hartley]]'}
        for kind, (rel, text, *before) in self.WORDS.items():
            for how, who in spelled.items():
                with self.subTest(kind, how=how):
                    old = self.put(rel, text.replace('{}', who), *before, add=bool(before))
                    self.index()
                    self.assertIn(rel, self.places(sources=[NOTICE]))
                    self.back(rel, old)

    def test_a_bare_id_is_shown(self):
        for kind, (rel, text) in self.BARE.items():
            for who in THOMAS, OLD:
                with self.subTest(kind, who=who):
                    old = self.put(rel, text.replace('{}', who))
                    self.index()
                    self.assertIn(rel, self.places(claims=[WORK]))
                    self.back(rel, old)

    def test_the_fields_of_a_record(self):
        from _lib import SOURCE_PERSON_ENTRY_LISTS, SOURCE_PERSON_ID_LISTS, SOURCE_PERSON_SCALARS
        self.assertEqual(set(self.FIELDS), {'people', *SOURCE_PERSON_ID_LISTS, *SOURCE_PERSON_SCALARS,
                                            *(key for key, _person in SOURCE_PERSON_ENTRY_LISTS)})
        for field, text in self.FIELDS.items():
            for who in f'[[{THOMAS}]]', f'[[{OLD}]]', '[[Thomas Hartley]]':
                with self.subTest(field, who=who):
                    if text:
                        old = self.put(self.RECORD, text.replace('{}', who), 'created:', add=True)
                    else:
                        old = (self.root / self.RECORD).read_text('utf-8')
                        self.write(self.RECORD, old.replace(f'  - "[[{THOMAS}]]"', f'  - "{who}"', 1))
                    self.index()
                    record = self.plan(sources=[NOTICE], as_name='Thomas Hartley')
                    self.assertIn(field, [f['field'] for f in record['moves']['records'][0]['fields']])
                    self.assertNotIn(self.RECORD, [p['path'] for p in (record['names'] or {}).get('pin', ())],
                                     'it passes to the second person, so it is not pinned to the first')
                    self.back(self.RECORD, old)

    def test_the_people_of_an_event_that_goes_whole(self):
        old = (self.root / self.EVENT_FILE).read_text('utf-8')
        for who in f'[[{THOMAS}]]', f'[[{OLD}]]', '[[Thomas Hartley]]':
            with self.subTest(who):
                self.write(self.EVENT_FILE, old.replace(f'[[{THOMAS}]]', who))
                self.index()
                plan = self.plan(sources=[NOTICE], as_name='Thomas Hartley')
                self.assertEqual([f['field'] for f in plan['moves']['events'][0]['fields']], ['subjects', 'people'])
                self.assertNotIn(self.EVENT_FILE, [p['path'] for p in (plan['names'] or {}).get('pin', ())])

    def test_every_table_that_names_a_person_has_a_reader(self):
        naming = {'person_id', 'other_id', 'person_ref', 'canonical_id', 'token', 'hypothesis_persons'}
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn:
            tables = [name for name, in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            found = {name for name in tables if naming & {c[1] for c in conn.execute(f'PRAGMA table_info("{name}")')}}
        self.assertEqual(found - set(self.TABLES), set(), 'a new table names people: does the plan read it?')

    def test_every_setting_that_names_a_person_is_read(self):
        from _lib import SITE_SETTINGS
        for name in ('root_person', *(s.name for s in SITE_SETTINGS if s.kind == 'person')):
            with self.subTest(name):
                self.write('fha.yaml', FILES['fha.yaml'] + ('' if name == 'root_person' else 'site:\n  ')
                           + f'{name}: {THOMAS}\n')
                self.index()
                self.assertIn('fha.yaml', self.places(claims=[WORK]))

    def test_every_folder_of_the_archive_is_accounted_for(self):
        """From the tree in SPEC §12, so that a new folder has to be decided on."""
        spec = (ROOT / 'SPEC.md').read_text('utf-8').split('## 12. The on-disk tree', 1)[1].split('```', 2)[1]
        folders = set(re.findall(r'^  ([a-z-]+)/', spec, re.M))
        looked = {rel.split('/')[0] for rel, *_ in (*self.WORDS.values(), *self.BARE.values())} | {'sources', 'events'}
        out = {rel.split('/')[0] for rel in self.LEFT_OUT}
        self.assertTrue({'people', 'notes', 'sources'} <= folders, folders)
        self.assertEqual(folders - looked - out - {'photos'}, set())

    def test_what_is_left_out_on_purpose(self):
        for rel in ('docs/HELP.md', 'generated/x.md', 'documents/letters/x.md', 'inbox/processed/x.md'):
            with self.subTest(rel):
                self.write(rel, f'[[{THOMAS}|Thomas]] married [[{WED}]].\n')
                self.index()
                self.assertNotIn(rel, [n['path'] for n in self.plan(claims=[WED])['stays']['notes']])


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

    def test_mistyped(self):
        for asked in ({}, {'claims': [BIRTH], 'reason': ' '}, {'claims': ['birth']}, {'claims': [CENSUS]}):
            with self.subTest(asked):
                self.plan(EXIT_ERRORS, **asked)
        self.shown('--claims', BIRTH, '--as', 'Tom', code=EXIT_ERRORS)      # no --reason


class TestTheCommand(PlanCase):
    def test_json_is_all_of_stdout(self):
        out, _err = self.shown('--claims', f'{BIRTH},{WORK}', '--as', 'Tom Hartley', '--reason', 'x', '--json')
        data = json.loads(out)['data']
        self.assertEqual(sorted(data), ['counts', 'dates', 'lives', 'look_first', 'moves', 'names', 'not_same_person', 'person',
                                        'reason', 'second', 'status', 'stays'])
        self.assertEqual(sorted(data['moves']), ['events', 'facts', 'living', 'records', 'restricted', 'ties'])
        self.assertEqual(sorted(data['stays']), ['events', 'links', 'notes', 'own_fields', 'photos', 'photos_by_face',
                                                 'photos_known', 'photos_likely_theirs', 'summary_lines', 'ties'])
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

    def test_a_folder_named_after_a_child_who_goes(self):
        old = 'people/stubs/hartley__thomas_p-aaaaaaaaaa.md'
        self.write('people/040 Thomas Hartley [Ethel]/hartley__thomas_p-aaaaaaaaaa.md', (self.root / old).read_text(encoding='utf-8'))
        (self.root / old).unlink()
        self.index()
        about = lambda **asked: [x['command'] for x in self.plan(**asked)['look_first'] if x['about'] == 'folder']  # noqa: E731
        self.assertEqual(about(claims=[CHILD]), ['fha views brackets --fix'])
        self.assertEqual(about(claims=[WORK]), [])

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
