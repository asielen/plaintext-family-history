"""Tests for `fha person split --to P-ID --apply`: the facts go to somebody who
has a record already.

All that `test_person_split_apply` asks of a split into a new record holds here
too, by the same check (`ApplyCase.split`): what is written is the plan, every
file or none, and one `fha undo` takes it back. What is new is the receiver's own
record, which he wrote, and the facts they have already.
"""

import contextlib
import datetime
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index  # noqa: E402
import lint  # noqa: E402
import person_split  # noqa: E402
from _lib import EXIT_WARNINGS, claims_in_text, link_field_refs  # noqa: E402
from test_person_split_apply import (  # noqa: E402
    CENSUS_FILE, ETHEL_FILE, EVENT_FILE, FATHER, NOT_SAME, NOTICE_FILE, ApplyCase)
from test_person_split_plan import (  # noqa: E402
    BIRTH, CENSUS, CHILD, DEATH, ETHEL, FILES, HOME, JR_MEMBER, KIT, MARGARET, MEMBER,
    NOTICE, ROSTER, THOMAS, THOMAS_JR, WED, WORK, claim, tree)

SON = 'people/stubs/hartley__thomas_p-bbbbbbbbbb.md'
ROSTER_FILE = 'sources/other/roster_s-eeeeeeeeee.md'


class ToCase(ApplyCase):
    def give(self, *claims, **asked):
        return self.split(claims=list(claims), to=THOMAS_JR, **asked)

    def fact(self, rel, cid):
        return next(c for c in claims_in_text(self.text(rel)) if c['id'] == cid)

    def lint(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            lint._standalone_main(['--root', str(self.root)])
        return {(m[1], m[0]) for m in re.finditer(r'\b([EW]\d{3})\b.*', out.getvalue())}


class TestTheReceiversRecord(ToCase):
    def test_every_shape_of_split_is_the_plan(self):
        for asked in ({'claims': [BIRTH]}, {'claims': [WED, WORK]}, {'claims': [CHILD, DEATH]}, {'sources': [CENSUS]},
                      {'sources': [NOTICE]}, {'claims': [KIT]}, {'claims': [MEMBER]}, {'sources': [ROSTER]},
                      {'sources': [CENSUS, NOTICE, ROSTER], 'claims': [DEATH, CHILD, KIT]}):
            with self.subTest(asked):
                self.setUp()
                self.split(to=THOMAS_JR, **asked)

    def test_the_ties_the_mark_and_the_note(self):
        self.write(SON, FILES[SON].replace('living: unknown', 'living: unknown   # nobody could say')
                   + '\n## Biography\nHe kept bees.\n\n## Research Notes\nMy own note.\n')
        self.index()
        self.give(CHILD, DEATH, WED)
        text, meta = self.text(SON), self.meta(SON)
        self.assertIn('living: false   # nobody could say\n', text)
        self.assertEqual({ref for tie in meta['relationships'] for ref in link_field_refs(tie['to'])}, {ETHEL, MARGARET})
        self.assertIn('He kept bees.', text)
        self.assertIn('My own note.', text)
        self.assertRegex(text, r'<!-- private -->\nSplit on [\d-]+: the record of \[\[p-aaaaaaaaaa\|Thomas Hartley\]\] held '
                               r'two people\. These facts came from it: .*Reason: Two men of one name\n<!-- /private -->')

    def test_his_own_links_to_the_receiver_stay_as_he_wrote_them(self):
        mine = f'\n## Biography\nSee [[{THOMAS_JR}|Thomas Hartley]] and [[{THOMAS_JR}]].\n'
        self.write(SON, FILES[SON] + mine)
        self.write(CENSUS_FILE, FILES[CENSUS_FILE] + f'\n## Notes\nNot [[{THOMAS_JR}|Thomas Hartley]].\n')
        self.index()
        self.give(BIRTH, HOME, WED)
        self.assertIn(mine, self.text(SON))
        self.assertIn(f'Not [[{THOMAS_JR}|Thomas Hartley]].', self.text(CENSUS_FILE))

    def test_the_line_endings_of_his_record(self):
        (self.root / SON).write_bytes(FILES[SON].encode().replace(b'\n', b'\r\n'))
        self.index()
        self.give(CHILD, DEATH)
        data = (self.root / SON).read_bytes()
        self.assertEqual(data.count(b'\n'), data.count(b'\r\n'))

    def test_a_list_both_are_on_loses_the_first(self):
        """In each way a list is written, whoever stands first."""
        both, turned = ([a, b] for a, b in ((THOMAS, THOMAS_JR), (THOMAS_JR, THOMAS)))
        for one, two in both, turned:
            for people in (f'people:\n  - "[[{one}]]"\n  - "[[{MARGARET}]]"\n  - "[[{two}]]"\n',
                           f'people: ["[[{one}]]", "[[{MARGARET}]]", "[[{two}]]"]\n'):
                with self.subTest(people):
                    self.setUp()
                    old = f'people:\n  - "[[{THOMAS}]]"\n  - "[[{MARGARET}]]"\n'
                    self.change(CENSUS_FILE, old, people)
                    self.split(sources=[CENSUS], to=THOMAS_JR)
                    self.assertEqual(sorted(link_field_refs(self.meta(CENSUS_FILE)['people'])), [THOMAS_JR, MARGARET])
                    self.change(EVENT_FILE, old, people)
                    self.split(sources=[NOTICE], to=THOMAS_JR)
                    self.assertEqual(sorted(link_field_refs(self.meta(EVENT_FILE)['people'])), [THOMAS_JR, MARGARET])

    def test_a_pair_noted_as_two_people_is_not_noted_again(self):
        noted = json.dumps({'not_same_person': [{'persons': [THOMAS, THOMAS_JR], 'date': '2026-06-12'}]})
        self.write(NOT_SAME, noted)
        done = self.give(BIRTH)
        self.assertEqual(self.text(NOT_SAME), noted)
        self.assertIn('already noted as two different people. Your reason is on both', person_split.render(done.data))

    def test_obsidian_links(self):
        self.write('fha.yaml', FILES['fha.yaml'] + 'links: obsidian\n')
        self.index()
        self.give(WED, CHILD)
        self.assertIn('hartley__thomas_p-bbbbbbbbbb', self.text(ETHEL_FILE) + self.text(NOTICE_FILE) + self.text(FATHER))


class TestAFactTheyHaveAlready(ToCase):
    def test_it_is_put_aside_and_names_the_other(self):
        done = self.give(MEMBER)
        fact = self.fact(ROSTER_FILE, MEMBER)
        self.assertEqual((fact['status'], fact['notes']),
                         ('superseded', f'Superseded by {JR_MEMBER}, the same fact from this record.'))
        self.assertEqual(self.fact(ROSTER_FILE, JR_MEMBER)['status'], 'accepted')
        self.assertIn('This one is kept as superseded', person_split.render(done.data))

    def test_the_plan_shows_the_pair_first(self):
        said = self.page(claims=[MEMBER], to=THOMAS_JR)
        self.assertIn('This one would be kept as superseded', said)
        self.assertIn(f'This one: event: Member of the Fairview lodge (1882) [{MEMBER}]', said)
        self.assertIn(f'Theirs:   event: Member of the Fairview Lodge. (1882) [{JR_MEMBER}]', said)

    def test_his_own_notes_on_the_fact_stay(self):
        said = f'Superseded by {JR_MEMBER}, the same fact from this record.'
        old = 'He paid: "two dollars" # in cash.'
        for notes in ("notes: 'He paid: \"two dollars\" # in cash.'", "notes: |\n    He paid: \"two dollars\" # in cash.",
                      "notes: >-\n    He paid: \"two dollars\"\n    # in cash.\n", 'notes: "He paid: \\"two dollars\\"\n    # in cash."'):
            for last in (True, False):
                with self.subTest(notes, last=last):
                    self.setUp()
                    line = '  date: 1882\n'
                    new = (line + '  ' + notes.rstrip('\n') + '\n') if last else ('  ' + notes.rstrip('\n') + '\n' + line)
                    text = self.text(ROSTER_FILE)
                    self.write(ROSTER_FILE, text.replace(line, new, 1))
                    self.index()
                    self.give(MEMBER)
                    self.assertEqual(' '.join(self.fact(ROSTER_FILE, MEMBER)['notes'].split()), f'{old} {said}')

    def test_it_is_set_aside_today_and_by_him(self):
        """The shared site prints this day as the one it was set aside on."""
        today = datetime.date.today().isoformat()
        for line, now in (('  reviewed: 2026-06-12\n', f'  reviewed: {today}\n  reviewed_by: human\n'),
                          ('  reviewed: 2026-06-12  # at the table\n  reviewed_by: Rose Tillman\n',
                           f'  reviewed: {today}  # at the table\n  reviewed_by: human\n'), ('', f'  reviewed: {today}\n')):
            with self.subTest(line):
                self.setUp()
                head = f'  persons: ["[[{THOMAS}]]"]\n  status: accepted\n'
                text = self.text(ROSTER_FILE)
                self.write(ROSTER_FILE, text.replace(f'{head}  reviewed: 2026-06-12\n', f'{head}{line}', 1))
                self.index()
                self.give(MEMBER)
                self.assertIn(now, self.text(ROSTER_FILE))
                fact = self.fact(ROSTER_FILE, MEMBER)
                self.assertEqual((str(fact['reviewed']), fact['reviewed_by']), (today, 'human'))
                self.assertEqual(str(self.fact(ROSTER_FILE, JR_MEMBER)['reviewed']), '2026-06-12')

    def test_paragraphs_in_quotes_stay_apart(self):
        """Also when the notes stand above the status."""
        for before in '  status: accepted\n', '  date: 1882\n':
            with self.subTest(before):
                self.setUp()
                self.write(ROSTER_FILE, self.text(ROSTER_FILE).replace(
                    before, f'  notes: "He paid.\n\n    She signed: it"\n{before}', 1))
                self.index()
                self.give(MEMBER)
                self.assertEqual(self.fact(ROSTER_FILE, MEMBER)['notes'].strip(), (
                    f'He paid.\nShe signed: it\nSuperseded by {JR_MEMBER}, the same fact from this record.'))

    def test_a_comment_beside_the_status(self):
        self.change(ROSTER_FILE, f'  persons: ["[[{THOMAS}]]"]\n  status: accepted\n',
                    f'  persons: ["[[{THOMAS}]]"]\n  status: accepted  # read twice\n')
        self.give(MEMBER)
        self.assertIn('  status: superseded  # read twice\n', self.text(ROSTER_FILE))

    def test_a_looser_match_moves_as_it_is(self):
        self.give(WORK)
        self.assertEqual(self.fact(NOTICE_FILE, WORK)['status'], 'accepted')
        self.assertNotIn('Superseded', self.text(NOTICE_FILE))

    def test_a_tie_theirs_makes_already_is_not_doubled(self):
        self.change(NOTICE_FILE, '- value: Clerk',
                    claim('c-c000000000', 'marriage', 'Thomas Jr married Margaret', [THOMAS_JR, MARGARET],
                          extra=f'  roles: {{spouse: [{THOMAS_JR}, {MARGARET}]}}\n  date: 1871\n') + '- value: Clerk')
        self.give(WED)
        self.assertEqual(self.meta(SON)['relationships'], [])
        self.assertNotIn(WED, self.text('people/stubs/cole__margaret_p-dddddddddd.md'))


class TestAllOfItOrNothing(ToCase):
    asked = {'claims': [WED, MEMBER, DEATH, CHILD], 'to': THOMAS_JR}

    def test_a_file_that_cannot_be_written(self):
        before, save, wrote = tree(self.root), person_split.write_text_exact_atomic, []
        self.plan(**self.asked)
        for stop in range(1, 9):
            count = iter(range(1, 99))

            def write(path, text, stop=stop, count=count):
                if next(count) == stop:
                    raise PermissionError(f'{path} is open in another program')
                wrote.append(path)
                save(path, text)
            with self.subTest(stop), mock.patch.object(person_split, 'write_text_exact_atomic', write):
                self.refused('Every file was put back', **self.asked)
                self.assertEqual(tree(self.root), before)
        self.assertTrue(wrote)

    def test_the_same_split_again(self):
        self.split(**self.asked)
        self.index()
        self.refused(THOMAS_JR, **self.asked)

    def test_photos_are_not_there_yet(self):
        self.refused('--photos', 'without', photos=True, **self.asked)

    def test_one_undo_and_no_rebuild(self):
        before = self.records()
        with mock.patch.object(index, 'build_index', side_effect=AssertionError('a full rebuild')):
            said = self.command('person', 'split', THOMAS, '--to', THOMAS_JR, '--claims', f'{WED},{MEMBER},{DEATH}',
                                '--reason', 'Two men', '--apply', code=EXIT_WARNINGS)
            self.assertNotIn('run `fha index`', said.lower())
            self.plan(EXIT_WARNINGS, claims=[BIRTH], to=THOMAS_JR)
        self.assertNotRegex(said, r'<new id>|\bwould\b|only the plan')
        self.command('undo', '--yes', code=0)
        self.assertEqual(self.records(), before)

    def test_lint_finds_nothing_the_plan_did_not_say(self):
        for asked in ({'claims': [WED, WORK]}, {'claims': [MEMBER]}, {'sources': [ROSTER, NOTICE], 'claims': [DEATH]}):
            with self.subTest(asked):
                self.setUp()
                codes = {code for code, _line in self.lint()}
                self.split(to=THOMAS_JR, **asked)
                self.index()
                self.assertEqual({(c, line) for c, line in self.lint() if c not in codes}, set())


class TestLivingAndShared(ToCase):
    def test_a_death_for_somebody_marked_living_needs_his_word(self):
        self.change(SON, 'living: unknown', 'living: true')
        self.refused('--confirm-deceased', claims=[DEATH], to=THOMAS_JR)
        self.give(DEATH, confirm_deceased=True)
        self.assertIs(self.meta(SON)['living'], False)

    def test_no_death_leaves_the_mark_alone(self):
        self.give(BIRTH, confirm_deceased=True)
        self.assertEqual(self.meta(SON)['living'], 'unknown')

    def test_a_death_that_leaves_the_mark_as_it_is_says_so(self):
        """A widow and nobody named as the one who died; then nobody named at all."""
        cert = 'sources/vital/1915-death_s-cccccccccc.md'
        line = f'  type: death\n  persons: ["[[{THOMAS}]]"]\n'
        self.assertIn(line, FILES[cert])

        def doubt(roles, **asked):
            self.write(cert, FILES[cert].replace(line, (
                f'  type: death\n  persons: ["[[{THOMAS}]]", "[[{MARGARET}]]"]\n{roles}')))
            self.index()
            return [x for x in self.plan(claims=[DEATH], **asked)['look_first'] if x['about'] == 'death']
        widow = f'  roles: {{spouse: {MARGARET}}}\n'
        said, = doubt(widow, to=THOMAS_JR)
        self.assertIn('Thomas Hartley Jr would still be marked `living: unknown`, because this fact does not say outright '
                      'who died', said['text'])
        self.assertEqual(said['command'], f'fha person set-living {THOMAS_JR} false')
        self.assertEqual(doubt(widow, to=THOMAS_JR, confirm_deceased=True), [])
        self.assertEqual(len(doubt('', to=THOMAS_JR, confirm_deceased=True)), 1)
        self.assertEqual(doubt(f'  roles: {{spouse: {THOMAS}, deceased: {MARGARET}}}\n', to=THOMAS_JR), [])
        self.assertEqual(len(doubt('', as_name='Tom Hartley')), 1)
        self.assertNotIn('Nothing here says that', self.page(claims=[DEATH], as_name='Tom Hartley'))
        done = self.give(DEATH)
        self.assertEqual(self.meta(SON)['living'], 'unknown')
        self.assertIn('Thomas Hartley Jr is still marked', person_split.render(done.data))

    def about(self, **asked):
        return [x['text'] for x in self.plan(to=THOMAS_JR, **asked)['look_first'] if x['about'] == 'shared']

    def test_facts_that_leave_a_record_kept_out_of_what_he_shares(self):
        self.assertEqual(self.about(claims=[WORK]), [])
        self.change(FATHER, 'living: false\n', 'living: false\nrestricted: by-request\n')
        self.assertIn('once they are no longer taken to be living', self.about(claims=[WORK])[0])
        self.assertTrue(self.about(claims=[DEATH])[0].endswith(
            'Thomas Hartley Jr is not, so these facts will show in what you share, as Thomas Hartley Jr\'s.'))
        done = self.give(DEATH)
        self.assertIn('will show in what you share', person_split.render(done.data))
        self.assertNotIn('restricted', self.meta(SON))

    def test_the_receivers_own_mark_is_never_changed(self):
        self.change(FATHER, 'living: false\n', 'living: false\nrestricted: by-request\n')
        self.change(SON, 'living: unknown\n', 'living: unknown\nrestricted: true\n')
        self.assertEqual(self.about(claims=[WORK]), [])
        self.give(WORK)
        self.assertIs(self.meta(SON)['restricted'], True)


class TestTheLinesAtTheTopOfTheReceiversPage(ToCase):
    def page_of(self, rel, lines):
        self.write(rel, FILES[rel].replace('tier: stub', 'tier: curated') + f'\n{lines}')
        self.index()

    def listed(self, data):
        return [(x['line'], x['text'], x['lint']) for x in data['stays']['summary_lines'] if x['path'] == SON]

    def test_what_they_get_that_is_not_on_the_line(self):
        self.page_of(SON, f'**Died:** not known\n**Married:** Margaret Cole\n**Children:** [[{MARGARET}|A daughter]]\n')
        plan = self.plan(claims=[CHILD, DEATH, WED], to=THOMAS_JR)
        first = self.text(SON).splitlines().index('**Died:** not known') + 1
        self.assertEqual(self.listed(plan), [
            (first, 'Died: does not cite Death certificate, 1915 [s-cccccccccc]', False),
            (first + 2, 'Children: does not list Ethel Hartley', False)])
        done = self.give(CHILD, DEATH, WED)
        for line, text, _lint in self.listed(done):
            self.assertTrue(self.text(SON).splitlines()[line - 1].startswith(f'**{text.split(":")[0]}:**'))

    def test_a_line_that_has_it_already(self):
        self.page_of(SON, f'**Children:** [[{ETHEL}|Ethel]]\n')
        self.assertEqual(self.listed(self.plan(claims=[CHILD], to=THOMAS_JR)), [])

    def test_the_folder_of_the_receiver(self):
        (self.root / SON).unlink()
        self.write(f'people/020 Thomas Hartley Jr [Dora]/{SON.rsplit("/", 1)[1]}', FILES[SON])
        self.index()
        said = [x['text'] for x in self.plan(claims=[CHILD], to=THOMAS_JR)['look_first'] if x['about'] == 'folder']
        self.assertIn('020 Thomas Hartley Jr [Dora]', said[0])


if __name__ == '__main__':
    unittest.main()
