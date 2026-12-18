"""
test_relate_connections.py - `fha relate`'s `Connected:` answer: how two
people with no family tie are joined through the records (#813, TOOLING §7
"Connections through records").

He asks how Ethel Hartley and Harold Lindqvist are related. No family tie
joins them, but Ethel's father is named in the 1900 census beside Harold's
wife. The command says so step by step, notes a record naming too many people
to count, marks a step that rests on a claim not yet reviewed, and gives the
chain in --json. A family path keeps the answer as it was unless
--connections asks for the chain. Each test builds its own small archive,
indexes it, and runs `fha relate` through the command line.

Names are from the example archive; the census, the Bible register and the
marriage are invented for the tests.
"""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import fha
import index as index_mod
from _lib import EXIT_CLEAN, EXIT_ERRORS, load_fha_yaml

ETHEL = 'P-ethe0aaaaa'
THOMAS = 'P-th0masaaaa'
IDA = 'P-1damaeaaaa'
HAROLD = 'P-har01daaaa'
OLD_IDA = 'P-1dacasteaa'          # Ida's duplicate record, merged into her
BIRTH = 'S-b1rthaaaaa'
MARRIAGE = 'S-marr1aaaaa'
CENSUS = 'S-cens5saaaa'
BIBLE = 'S-b1b1eaaaaa'

_PEOPLE = {ETHEL: ('Ethel Hartley', 'F'), THOMAS: ('Thomas Edward Hartley', 'M'),
           IDA: ('Ida Mae Castle', 'F'), HAROLD: ('Harold Lindqvist', 'M')}

_TAIL = ('  status: {status}\n  reviewed: 2026-01-01\n  confidence: high\n'
         '  information: primary\n  evidence: direct\n  notes: x.\n')


def _child_of(cid: str, child: str, parent: str) -> str:
    return (f'- value: "{child} child of {parent}"\n  id: {cid}\n  type: relationship\n'
            f'  subtype: biological\n  persons: [{child}, {parent}]\n'
            f'  roles:\n    child: {child}\n    parent: [{parent}]\n'
            + _TAIL.format(status='accepted'))


def _married(cid: str, a: str, b: str) -> str:
    return (f'- value: "{a} married {b}"\n  id: {cid}\n  type: marriage\n'
            f'  persons: [{a}, {b}]\n  roles: {{spouse: [{a}, {b}]}}\n'
            + _TAIL.format(status='accepted'))


def _household(cid: str, people: list[str], status: str = 'accepted',
               negated: bool = False) -> str:
    plist = ', '.join(people)
    text = (f'- value: "{plist} in one household"\n  id: {cid}\n  type: residence\n'
            f'  persons: [{plist}]\n  roles: {{resident: [{plist}]}}\n'
            + _TAIL.format(status=status))
    if negated:
        text = text.replace('  evidence: direct\n', '  evidence: negative\n  negated: true\n')
    return text


def _person(root: Path, pid: str, name: str, sex: str, extra: str = '') -> None:
    (root / 'people' / 'stubs' / f'p__{pid[2:]}_{pid}.md').write_text(
        f'---\nid: {pid}\nname: {name}\nsex: {sex}\nliving: false\ntier: stub\n{extra}---\n\n'
        f'# {name}\n\n## Biography\n\nx\n', encoding='utf-8')


def _source(root: Path, sid: str, title: str, claims: str = '',
            people: list[str] = ()) -> None:
    listed = ''.join(f'  - "[[{p}]]"\n' for p in people)
    head = f'---\nid: {sid}\ntitle: {title}\nsource_type: other\n'
    if listed:
        head += f'people:\n{listed}'
    body = f'## Claims\n```yaml\n{claims}```\n' if claims else ''
    (root / 'sources' / 'notes' / f'{sid.lower()}.md').write_text(
        head + '---\n\n' + body, encoding='utf-8')


def _archive(census: str | None = None, census_people: list[str] = (),
             bible_size: int = 0, merged_ida: bool = False) -> Path:
    """Ethel's father is Thomas; Ida married Harold. The census, when given,
    names people together; a Bible register of `bible_size` names lists
    Ethel and Harold among others."""
    root = Path(tempfile.mkdtemp())
    (root / 'people' / 'stubs').mkdir(parents=True)
    (root / 'sources' / 'notes').mkdir(parents=True)
    (root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
    for pid, (name, sex) in _PEOPLE.items():
        _person(root, pid, name, sex)
    if merged_ida:
        _person(root, OLD_IDA, 'Ida Castle', 'F', f'status: merged\nmerged_into: {IDA}\n')
    # One record per family tie, so no record names Ethel and Harold together.
    _source(root, BIRTH, "Ethel Hartley's birth certificate",
            _child_of('C-famaaaaaa1', ETHEL, THOMAS))
    _source(root, MARRIAGE, 'Castle and Lindqvist marriage record',
            _married('C-famaaaaaa2', IDA, HAROLD))
    if census is not None or census_people:
        _source(root, CENSUS, '1900 census, Fairview', census or '', census_people)
    if bible_size:
        others = []
        for n in range(bible_size - 2):
            pid = f'P-bb{"0123456789abcdefghjkmnpqrstvwxyz"[n]}aaaaaaa'
            _person(root, pid, f'Easton Cole {n + 1}', 'M')
            others.append(pid)
        _source(root, BIBLE, 'Castle family Bible register', '', [ETHEL, HAROLD, *others])
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index_mod.build_index(root, load_fha_yaml(root))
    return root


def _relate(root: Path, *args: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = fha.main(['relate', *args, '--root', str(root)])
    return code, out.getvalue()


def _connected(text: str) -> list[str]:
    """The `Connected:` line and the lines indented under it."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith('Connected:'):
            block = [line]
            block += [x for x in lines[i + 1:] if x.startswith(' ' * 14)]
            return [x.rstrip() for x in block]
    return []


THOMAS_AND_IDA = _household('C-cenaaaaaa1', [THOMAS, IDA])


class FourPeopleTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.root = _archive(THOMAS_AND_IDA)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def test_the_chain_is_named_step_by_step(self):
        code, out = _relate(self.root, ETHEL, HAROLD)
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('Path:         no recorded connection between them', out)
        self.assertEqual(_connected(out), [
            'Connected:    3 steps, 1 through a record',
            "              Ethel Hartley's father Thomas Edward Hartley",
            '              Thomas Edward Hartley is named with Ida Mae Castle in '
            '1900 census, Fairview (s-cens5saaaa)',
            "              Ida Mae Castle's husband Harold Lindqvist",
        ])

    def test_json_carries_the_steps(self):
        code, out = _relate(self.root, ETHEL, HAROLD, '--json')
        self.assertEqual(code, EXIT_CLEAN)
        got = json.loads(out)['data']['connected']
        self.assertEqual((got['steps'], got['record_steps'], got['tie_steps']), (3, 1, 0))
        self.assertEqual([(h['from'], h['to'], h['kind'], h['rel'], h['source'])
                          for h in got['path']],
                         [(ETHEL.lower(), THOMAS.lower(), 'family', 'parent', None),
                          (THOMAS.lower(), IDA.lower(), 'record', None, CENSUS.lower()),
                          (IDA.lower(), HAROLD.lower(), 'family', 'spouse', None)])
        self.assertEqual(got['path'][1]['title'], '1900 census, Fairview')
        self.assertIsNone(got['skipped_wide'])
        self.assertEqual(got['max_named'], 15)

    def test_a_family_path_keeps_the_answer_as_it_was(self):
        _code, out = _relate(self.root, ETHEL, THOMAS)
        self.assertNotIn('Connected:', out)
        _code, js = _relate(self.root, ETHEL, THOMAS, '--json')
        self.assertNotIn('connected', json.loads(js)['data'])

    def test_connections_asks_for_the_chain_anyway(self):
        _code, out = _relate(self.root, ETHEL, THOMAS, '--connections')
        self.assertEqual(_connected(out), [
            'Connected:    1 step',
            "              Ethel Hartley's father Thomas Edward Hartley",
        ])

    def test_suggested_or_max_named_asks_for_the_chain_too(self):
        # They only mean something for the Connected answer, so asking for
        # either shows it even for a married couple.
        for flag in (['--suggested'], ['--max-named', '0']):
            _code, out = _relate(self.root, IDA, HAROLD, *flag)
            self.assertEqual(_connected(out), [
                'Connected:    1 step',
                "              Ida Mae Castle's husband Harold Lindqvist",
            ], flag)

    def test_the_flags_go_with_two_people_only(self):
        code, out = _relate(self.root, ETHEL, '--all', '--connections')
        self.assertEqual(code, EXIT_ERRORS)
        self.assertIn('two people', out)
        code, out = _relate(self.root, ETHEL, HAROLD, '--max-named', '-1')
        self.assertEqual(code, EXIT_ERRORS)
        self.assertIn('--max-named', out)


class RecordOverTheCapTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.root = _archive(THOMAS_AND_IDA, bible_size=16)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def test_a_wide_record_is_not_used_and_says_so(self):
        _code, out = _relate(self.root, ETHEL, HAROLD)
        block = _connected(out)
        self.assertEqual(block[0], 'Connected:    3 steps, 1 through a record')
        self.assertEqual(block[-1],
                         '              Not used: 1 record that names more than 15 people '
                         '(Castle family Bible register, s-b1b1eaaaaa) would give a chain '
                         'of 1 step. Add --max-named 0 to use it.')

    def test_max_named_0_uses_it(self):
        _code, out = _relate(self.root, ETHEL, HAROLD, '--max-named', '0')
        self.assertEqual(_connected(out), [
            'Connected:    1 step, 1 through a record',
            '              Ethel Hartley is named with Harold Lindqvist in '
            'Castle family Bible register (s-b1b1eaaaaa)',
        ])

    def test_a_higher_cap_uses_it_too(self):
        _code, out = _relate(self.root, ETHEL, HAROLD, '--max-named', '16')
        self.assertEqual(_connected(out)[0], 'Connected:    1 step, 1 through a record')

    def test_json_names_the_wide_record(self):
        _code, out = _relate(self.root, ETHEL, HAROLD, '--json')
        wide = json.loads(out)['data']['connected']['skipped_wide']
        self.assertEqual(wide, {'steps': 1, 'sources': [
            {'source': BIBLE.lower(), 'title': 'Castle family Bible register', 'named': 16}]})

    def test_only_a_wide_record_joins_them(self):
        root = _archive(bible_size=16)
        try:
            _code, out = _relate(root, ETHEL, HAROLD)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        block = _connected(out)
        self.assertEqual(block[0],
                         'Connected:    no chain through records that name 15 people or fewer')
        self.assertTrue(block[1].startswith('              Not used: 1 record'))


class SuggestedClaimTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.root = _archive(_household('C-cenaaaaaa1', [THOMAS, IDA], status='suggested'))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def test_left_out_by_default(self):
        _code, out = _relate(self.root, ETHEL, HAROLD)
        self.assertEqual(_connected(out), ['Connected:    nothing in the records joins them'])

    def test_suggested_takes_it_and_marks_the_step(self):
        _code, out = _relate(self.root, ETHEL, HAROLD, '--suggested')
        self.assertEqual(_connected(out)[2],
                         '              Thomas Edward Hartley is named with Ida Mae Castle in '
                         '1900 census, Fairview (s-cens5saaaa) (from a claim not yet reviewed)')
        _code, js = _relate(self.root, ETHEL, HAROLD, '--suggested', '--json')
        path = json.loads(js)['data']['connected']['path']
        self.assertEqual([h['unreviewed'] for h in path], [False, True, False])


class NegatedClaimTests(unittest.TestCase):

    def test_a_negated_claim_gives_no_link(self):
        root = _archive(_household('C-cenaaaaaa1', [THOMAS, IDA], negated=True))
        try:
            _code, out = _relate(root, ETHEL, HAROLD)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(_connected(out), ['Connected:    nothing in the records joins them'])


class MergedIdTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        # The census lists Ida's duplicate record, merged into her since.
        cls.root = _archive(census_people=[THOMAS, OLD_IDA], merged_ida=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def test_the_chain_runs_through_the_survivor(self):
        _code, out = _relate(self.root, ETHEL, HAROLD)
        block = _connected(out)
        self.assertEqual(block[0], 'Connected:    3 steps, 1 through a record')
        self.assertIn('Thomas Edward Hartley is named with Ida Mae Castle', block[2])
        _code, js = _relate(self.root, ETHEL, HAROLD, '--json')
        path = json.loads(js)['data']['connected']['path']
        self.assertNotIn(OLD_IDA.lower(), [h['to'] for h in path])

    def test_asking_by_the_merged_id_reaches_the_survivor(self):
        _code, js = _relate(self.root, ETHEL, OLD_IDA, '--json')
        path = json.loads(js)['data']['connected']['path']
        self.assertEqual(path[-1]['to'], IDA.lower())

    def test_the_merged_id_first_still_names_the_first_step(self):
        # Asking by Ida's old record first: the chain starts at the survivor,
        # and that first step reads with her name, not a bare id.
        _code, out = _relate(self.root, OLD_IDA, ETHEL)
        block = _connected(out)
        self.assertTrue(any('Ida Mae Castle' in line for line in block[1:]), block)
        self.assertFalse(any(IDA.lower() in line.lower() for line in block[1:]), block)
        _code, js = _relate(self.root, OLD_IDA, ETHEL, '--json')
        data = json.loads(js)['data']
        first = data['connected']['path'][0]['from']
        self.assertEqual(data['names'].get(first), 'Ida Mae Castle')

    def test_a_merged_record_and_its_survivor_are_one_person(self):
        _code, out = _relate(self.root, OLD_IDA, IDA)
        self.assertEqual(_connected(out),
                         ['Connected:    the same person: one record is merged into the other'])



FRANK = 'P-frankaaaaa'
WORK = 'S-w0rkaaaaaa'


def _power_archive(roles: str) -> Path:
    """Ethel and Frank Odell, joined only by one relationship claim with
    the power-tie `roles` given ("employer: [...]" and so on)."""
    root = _archive()
    _person(root, FRANK, 'Frank Odell', 'M')
    _source(root, WORK, 'Ledger of the Fairview mill', (
        f'- value: "Frank Odell and Ethel Hartley"\n  id: C-w0rkaaaaa1\n  type: relationship\n'
        f'  persons: [{FRANK}, {ETHEL}]\n  roles:\n{roles}' + _TAIL.format(status='accepted')))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index_mod.build_index(root, load_fha_yaml(root))
    return root


class PowerTieTests(unittest.TestCase):
    """An employer and employee, or an enslaver and the person enslaved:
    each step names the other person by their part, read from the person
    the step starts at."""

    def _both_ways(self, roles: str) -> tuple[str, str]:
        root = _power_archive(roles)
        try:
            return (_relate(root, ETHEL, FRANK, '--connections')[1],
                    _relate(root, FRANK, ETHEL, '--connections')[1])
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_an_employer_is_named_as_the_employer(self):
        ethel, frank = self._both_ways(f'    employer: [{FRANK}]\n    employee: [{ETHEL}]\n')
        self.assertEqual(_connected(ethel), [
            'Connected:    1 step', "              Ethel Hartley's employer Frank Odell"])
        self.assertIn('Path:         your employer', ethel)
        self.assertEqual(_connected(frank), [
            'Connected:    1 step', "              Frank Odell's employee Ethel Hartley"])
        self.assertIn('Path:         your employee', frank)

    def test_enslavement_reads_as_who_enslaved_whom(self):
        ethel, frank = self._both_ways(f'    enslaver: [{FRANK}]\n    enslaved: [{ETHEL}]\n')
        self.assertEqual(_connected(ethel), [
            'Connected:    1 step', '              Ethel Hartley was enslaved by Frank Odell'])
        self.assertIn('Path:         your enslaver', ethel)
        self.assertEqual(_connected(frank), [
            'Connected:    1 step', '              Frank Odell enslaved Ethel Hartley'])
        self.assertIn('Path:         your enslaved person', frank)


if __name__ == '__main__':
    unittest.main()
