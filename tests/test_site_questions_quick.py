"""Saving the questions file must not rebuild the site.

`notes/questions.md` is a working file, saved many times a day, and on a
large archive its questions name thousands of people. A quick build writes
the Questions page again and only those people's pages that show a question
that changed (TOOLING §12, "Rebuilding only what changed").

Run: python -m unittest tests.test_site_questions_quick
"""

from __future__ import annotations

import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site_changed import JAMES, _ArchiveCase, site_changes

QUESTIONS = 'notes/questions.md'
SUSAN, CALVIN_ID = 'p-s5a8g87at3', 'p-fa7541e871'
JAMES_ID = 'p-2b3c4d5e6f'
MARRIAGE = 's-fb2345678c'
GUESS = '- guess: yes, her older sister\n'


def question(heading: str, *refs: str, extra: str = '') -> str:
    return (f'\n## Q: {heading}\n- origin: human\n- status: open\n'
            f'- refs: [{", ".join(refs)}]\n{extra}- context:\n  - 2026-06-30 (human): asked.\n')


def record_pages(result: dict) -> list[str]:
    """What a quick build rebuilt, less the event pages, which every build
    writes."""
    return [key for key in result['rebuilt'] if not key.startswith('e:')]


class _Questions(_ArchiveCase):
    def add(self, text: str) -> None:
        path = self.root / QUESTIONS
        self.write(QUESTIONS, path.read_text(encoding='utf-8').rstrip('\n') + '\n' + text)

    def page(self, pid: str) -> str:
        return (self.out / 'persons' / f'{pid}.html').read_text(encoding='utf-8')

    def showing(self, words: str) -> list[str]:
        """The pages and data files that hold these words."""
        return sorted(p.relative_to(self.out).as_posix() for p in self.out.rglob('*')
                      if p.suffix in ('.html', '.js', '.json', '.txt')
                      and words in p.read_text(encoding='utf-8'))


class TestThePreview(_Questions):
    """The linked preview names a question only beside a fact it puts in
    doubt."""

    linked = True
    DOUBT = 'Is this the same Calvin Hartley?'

    def test_an_edited_question_rebuilds_no_record_page(self) -> None:
        self.edit(QUESTIONS, GUESS, '- guess: no, a cousin\n')
        result = self.changed_build()
        self.assertEqual(record_pages(result), [])
        self.assertEqual(self.pending(), [])
        self.assert_matches_full()

    def test_a_new_question_rebuilds_no_record_page(self) -> None:
        self.add(question('Did Calvin know James?', CALVIN_ID, JAMES_ID))
        self.assertEqual(record_pages(self.changed_build()), [])
        self.assert_matches_full()

    def test_with_a_persons_edit_only_what_that_edit_reaches(self) -> None:
        self.edit(JAMES, 'name: James Robert Bradford', 'name: James Rupert Bradford')
        alone = self.changed_build()['rebuilt']
        self.assertTrue(record_pages({'rebuilt': alone}))
        self.edit(JAMES, 'name: James Rupert Bradford', 'name: James Robert Bradford')
        self.edit(QUESTIONS, GUESS, '- guess: no, a cousin\n')
        both = self.changed_build()['rebuilt']
        self.assertEqual(sorted(both), sorted(alone))
        self.assert_matches_full()

    def test_a_person_linked_in_one_question_reaches_only_its_people(self) -> None:
        """One file holds every question: James, named in the one about
        Calvin's marriage, is on Calvin's page and not on Susan's."""
        self.add(question('Is this Calvin, or [[p-2b3c4d5e6f]]?', CALVIN_ID, MARRIAGE))
        self.full_build()
        self.edit(JAMES, 'name: James Robert Bradford', 'name: James Rupert Bradford')
        result = self.changed_build()
        self.assertIn(f'p:{CALVIN_ID}', result['rebuilt'])
        self.assertNotIn(f'p:{SUSAN}', result['rebuilt'])
        self.assertIn('James Rupert Bradford', self.page(CALVIN_ID))
        self.assert_matches_full()

    def test_a_question_that_now_names_someone_left_out_goes_at_once(self) -> None:
        """Calvin's page names the question beside his marriage. Once the
        question also names James, who asked to be left out, it must not."""
        self.edit(JAMES, 'living: false', 'living: false\nrestricted: by-request')
        self.add(question(self.DOUBT, CALVIN_ID, MARRIAGE))
        self.full_build()
        self.assertIn(self.DOUBT, self.page(CALVIN_ID))
        self.edit(QUESTIONS, f'- refs: [{CALVIN_ID}, {MARRIAGE}]',
                  f'- refs: [{CALVIN_ID}, {MARRIAGE}, {JAMES_ID}]')
        self.changed_build()
        self.assertEqual(self.showing(self.DOUBT), [])
        self.assertIn('may belong to a different person', self.page(CALVIN_ID))
        self.assert_matches_full()

    def test_a_fact_moved_from_one_question_to_another(self) -> None:
        """Both questions stay beside James's facts, but his birth is now in
        the second: his page must say so."""
        self.add(question('First doubt?', JAMES_ID, 'c-fc0000004d', 'c-fd0000001a'))
        self.add(question('Second doubt?', JAMES_ID, 'c-fe0000001a'))
        self.full_build()
        before = self.page(JAMES_ID)
        self.edit(QUESTIONS, ', c-fd0000001a]', ']')
        self.edit(QUESTIONS, ', c-fe0000001a]', ', c-fe0000001a, c-fd0000001a]')
        result = self.changed_build()
        self.assertEqual(record_pages(result), [f'p:{JAMES_ID}'])
        self.assertNotEqual(self.page(JAMES_ID), before)
        self.assert_matches_full()

    def test_the_first_build_after_an_update(self) -> None:
        """The record of a build by the tools before this one holds only whom
        each file's questions name: those people's pages are all built."""
        real = site_changes.plan_changed_build

        def from_an_old_record(builder, manifest, *args, **kwargs):
            for name in ('row:identity', 'row:identity_words', 'row:question'):
                manifest['decisions'].pop(name)
            manifest['reach']['questions'] = {QUESTIONS: [CALVIN_ID]}
            return real(builder, manifest, *args, **kwargs)
        words = question(self.DOUBT, CALVIN_ID, MARRIAGE)
        self.add(words)
        self.full_build()
        self.edit(QUESTIONS, words.strip('\n'), '')
        with mock.patch.object(site_changes, 'plan_changed_build', from_an_old_record):
            result = self.changed_build()
        self.assertIn(f'p:{CALVIN_ID}', result['rebuilt'])
        self.assertEqual(self.showing(self.DOUBT), [])
        self.assert_matches_full()

    def test_somebody_who_now_asks_to_be_left_out(self) -> None:
        """The same when it is James's record that changes, far from Calvin
        in the family."""
        self.add(question(self.DOUBT, CALVIN_ID, MARRIAGE, JAMES_ID))
        self.full_build()
        self.assertIn(self.DOUBT, self.page(CALVIN_ID))
        self.edit(JAMES, 'living: false', 'living: false\nrestricted: by-request')
        self.changed_build()
        self.assertEqual(self.showing(self.DOUBT), [])

    def test_a_fact_put_in_doubt_is_marked_at_once_and_its_year_goes(self) -> None:
        """A question that says a record may be a namesake's changes what the
        family's pages date, so it does not wait."""
        words = question('Is this the same Calvin Hartley?', CALVIN_ID, MARRIAGE)
        self.add(words)
        self.changed_build()
        self.assertIn('may belong to a different person', self.page(CALVIN_ID))
        self.assert_matches_full()
        self.edit(QUESTIONS, words.strip('\n'), '')
        self.changed_build()
        self.assertNotIn('may belong to a different person', self.page(CALVIN_ID))
        self.assert_matches_full()


class TestTheSharedSite(_Questions):
    """The shared site shows only the questions marked to share, on the
    Questions page, and names one beside a fact it puts in doubt."""

    WORDS = 'Is this the same Calvin Hartley?'

    def prepare_archive(self) -> None:
        self.edit('fha.yaml', '\nsite:\n', '\nsite:\n  questions_page: true\n')
        self.add(question(self.WORDS, CALVIN_ID, MARRIAGE, extra='- share: family\n'))

    def test_an_edited_question_rebuilds_no_record_page(self) -> None:
        self.edit(QUESTIONS, GUESS, '- guess: no, a cousin\n')
        result = self.changed_build()
        self.assertEqual(record_pages(result), [])
        self.assertEqual(self.pending(), [])
        self.assert_matches_full()

    def test_a_question_no_longer_shared_is_on_no_page(self) -> None:
        self.assertIn(f'persons/{CALVIN_ID}.html', self.showing(self.WORDS))
        self.assertIn('questions.html', self.showing(self.WORDS))
        self.edit(QUESTIONS, '- share: family\n', '')
        self.changed_build()
        self.assertEqual(self.showing(self.WORDS), [])
        self.assertIn('may belong to a different person', self.page(CALVIN_ID))
        self.assert_matches_full()

    def test_a_shared_question_before_it_moves_the_link(self) -> None:
        """The mark links the question by its number on the Questions page."""
        self.add(question('A question about Calvin that comes first', CALVIN_ID,
                          extra='- share: family\n'))
        self.changed_build()
        self.assertIn('questions.html#question-2', self.page(CALVIN_ID))
        self.assert_matches_full()


if __name__ == '__main__':
    unittest.main()
