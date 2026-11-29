"""
test_crlf_no_final_newline.py - a Notepad-saved record stays uniformly CRLF (#448).

He saves a profile, a source or an event in Notepad: CRLF line endings and,
by Notepad's default, no newline at the end of the file. When a tool then
adds to (or rewrites part of) the last section, the file must keep one kind
of line ending and still end without a newline, so his next diff or git
commit shows only the lines that really changed. Before #448 the old last
line was left with a bare LF after it and the file ended in a lone CR.

Covers every bounded prose writer that can reach the end of the file:
`fha person note|edit|edit-note`, `fha source note|edit-note`, `fha event
note|edit|edit-note`, and the `_lib` section engines behind them (and behind
the AI-DRAFT inserts, which go through `edit --append`). Each LF twin must
come out exactly as it did before.

Fixtures only (AGENTS_TOOLING §5): temp trees; the real archive is never touched.

Run: python -m unittest tests.test_crlf_no_final_newline -v   (from the repo root)
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import event  # noqa: E402
import person  # noqa: E402
import source  # noqa: E402
from _lib import (  # noqa: E402
    EXIT_CLEAN,
    _insert_block_at_line,
    append_block_at_eof,
    append_paragraph_to_section,
    append_research_log_entry,
    create_section_at_eof,
    replace_paragraph_in_section,
    replace_section_content,
    write_summary_region,
)

PID = 'P-cccccccccc'
SID = 'S-aaaaaaaaaa'
EID = 'e-aaaaaaaaaa'

PROFILE = (
    '---\n'
    f'id: {PID}\n'
    'name: Thomas Hartley\n'
    f'aliases: [{PID}, Thomas Hartley]\n'
    'living: false\n'
    'tier: curated\n'
    '---\n'
    '\n'
    '# Thomas Hartley\n'
    '\n'
    '## Biography\n'
    'He farmed outside Fairview.\n'
    '\n'
    '## Stories\n'
    'Found in the attic, 1962.'          # Notepad: no final newline
)

SOURCE = (
    '---\n'
    f'id: {SID}\n'
    f'aliases: [{SID}]\n'
    'title: Hartley Family Bible\n'
    'source_type: other\n'
    'created: 2026-01-01\n'
    '---\n'
    '\n'
    '## Claims\n'
    '```yaml\n'
    '```\n'
    '\n'
    '## Notes\n'
    'Found in the attic, 1962.'
)

EVENT = (
    '---\n'
    f'id: {EID}\n'
    'aliases:\n'
    f'  - {EID}\n'
    'title: Hartley wedding\n'
    'kind: wedding\n'
    'created: 2026-11-29\n'
    '---\n'
    '\n'
    '## Story\n'
    'They married in the spring.\n'
    '\n'
    '## Notes\n'
    'Found in the attic, 1962.'
)


def _crlf(text: str) -> str:
    return text.replace('\n', '\r\n')


class _Checks(unittest.TestCase):
    def assert_notepad_shape(self, text: str) -> None:
        """Every line ends CRLF, and the file still ends without a newline."""
        rest = text.replace('\r\n', '')
        self.assertNotIn('\n', rest, f'bare LF in {text[-80:]!r}')
        self.assertNotIn('\r', rest, f'lone CR in {text[-80:]!r}')
        self.assertFalse(text.endswith('\n'), f'gained a final newline: {text[-80:]!r}')


class EngineTests(_Checks):
    """The `_lib` section helpers: a CRLF file with no final newline comes
    out uniformly CRLF, and LF in gives exactly the CRLF result's LF twin."""

    def _both(self, text: str, run) -> str:
        crlf_out = '\n'.join(run(_crlf(text).split('\n'), '\r'))
        lf_out = '\n'.join(run(text.split('\n'), ''))
        self.assert_notepad_shape(crlf_out)
        self.assertEqual(crlf_out.replace('\r\n', '\n'), lf_out)
        return lf_out

    def test_append_paragraph_to_existing_last_section(self) -> None:
        out = self._both(PROFILE, lambda ls, cr: append_paragraph_to_section(
            ls, 7, 'Stories', 'NEW NOTE.', cr)[0])
        self.assertTrue(out.endswith('Found in the attic, 1962.\n\nNEW NOTE.'))

    def test_append_paragraph_creates_a_missing_section(self) -> None:
        out = self._both(PROFILE, lambda ls, cr: append_paragraph_to_section(
            ls, 7, 'Research Notes', 'NEW NOTE.', cr)[0])
        self.assertTrue(out.endswith('1962.\n\n## Research Notes\nNEW NOTE.'))

    def test_append_paragraph_replaces_a_last_placeholder(self) -> None:
        text = PROFILE.replace('Found in the attic, 1962.', '*(none yet)*')
        out = self._both(text, lambda ls, cr: append_paragraph_to_section(
            ls, 7, 'Stories', 'NEW NOTE.', cr)[0])
        self.assertTrue(out.endswith('## Stories\nNEW NOTE.'))

    def test_replace_last_section(self) -> None:
        out = self._both(PROFILE, lambda ls, cr: replace_section_content(
            ls, 7, 'Stories', 'All new.', cr)[0])
        self.assertTrue(out.endswith('## Stories\nAll new.'))

    def test_replace_creates_a_missing_section(self) -> None:
        out = self._both(PROFILE, lambda ls, cr: replace_section_content(
            ls, 7, 'Research Notes', 'All new.', cr)[0])
        self.assertTrue(out.endswith('1962.\n\n## Research Notes\nAll new.'))

    def test_replace_the_last_paragraph(self) -> None:
        out = self._both(PROFILE, lambda ls, cr: replace_paragraph_in_section(
            ls, 7, 'Stories', 'Found in the attic, 1962.', 'Found in the attic, 1963.', cr)[0])
        self.assertTrue(out.endswith('## Stories\nFound in the attic, 1963.'))

    def test_create_section_at_eof(self) -> None:
        out = self._both(PROFILE, lambda ls, cr: create_section_at_eof(
            ls, 'Research Notes', 'One.\nTwo.', cr))
        self.assertTrue(out.endswith('1962.\n\n## Research Notes\nOne.\nTwo.'))

    def test_append_block_at_eof(self) -> None:
        out = self._both(PROFILE, lambda ls, cr: append_block_at_eof(ls, '> A block.', cr))
        self.assertTrue(out.endswith('1962.\n\n> A block.'))

    def test_insert_block_at_the_very_end(self) -> None:
        out = self._both(PROFILE, lambda ls, cr: _insert_block_at_line(
            ls, len(ls), '> A block.', cr))
        self.assertTrue(out.endswith('1962.\n\n> A block.'))

    def test_summary_region_written_and_rewritten_at_the_end(self) -> None:
        title_only = PROFILE.split('\n\n## Biography')[0]   # ends in '# Thomas Hartley'
        for text in (title_only, _crlf(title_only)):
            with self.subTest(crlf='\r' in text):
                first, status = write_summary_region(text, '**Born:** 1850')
                self.assertEqual(status, 'written')
                again, status = write_summary_region(first, '**Born:** 1851')
                self.assertEqual(status, 'written')
                self.assertIn('1851', again)
                if '\r' in text:
                    self.assert_notepad_shape(first)
                    self.assert_notepad_shape(again)
                else:
                    self.assertFalse(again.endswith('\n'))

    def test_lf_and_newline_ended_files_are_untouched_by_the_fix(self) -> None:
        # The same appends on files that DO end in a newline: unchanged shape.
        for text in (PROFILE + '\n', _crlf(PROFILE + '\n')):
            cr = '\r' if '\r' in text else ''
            out = '\n'.join(append_paragraph_to_section(
                text.split('\n'), 7, 'Stories', 'NEW NOTE.', cr)[0])
            nl = '\r\n' if cr else '\n'
            self.assertTrue(out.endswith(f'1962.{nl}{nl}NEW NOTE.{nl}'), repr(out[-40:]))


class CommandTests(_Checks):
    """The commands he runs, on a Notepad-saved record."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'arc'
        for folder in ('people', 'sources/other', 'events'):
            (self.root / folder).mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        self.profile = self.root / 'people' / f'hartley__thomas_{PID}.md'
        self.source = self.root / 'sources' / 'other' / f'hartley-bible_{SID}.md'
        self.event = self.root / 'events' / f'hartley-wedding_{EID}.md'

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, path: Path, text: str, call, *, crlf: bool = True) -> str:
        path.write_bytes((_crlf(text) if crlf else text).encode('utf-8'))
        result = call()
        self.assertEqual(result.exit_code, EXIT_CLEAN, [m.text for m in result.messages])
        self.assertEqual(result.data['status'], 'ok')
        return path.read_bytes().decode('utf-8')

    def test_person_note(self) -> None:
        after = self._run(self.profile, PROFILE, lambda: person.run_note(
            self.root, PID, 'stories', 'NEW NOTE.'))
        self.assert_notepad_shape(after)
        self.assertTrue(after.endswith('Found in the attic, 1962.\r\n\r\nNEW NOTE.'))

    def test_person_note_lf_file_unchanged_behaviour(self) -> None:
        after = self._run(self.profile, PROFILE, lambda: person.run_note(
            self.root, PID, 'stories', 'NEW NOTE.'), crlf=False)
        self.assertEqual(after, PROFILE + '\n\nNEW NOTE.')

    def test_person_edit_append_and_replace(self) -> None:
        after = self._run(self.profile, PROFILE, lambda: person.run_edit(
            self.root, PID, 'stories', text='<!-- AI-DRAFT 2026-11-29 model -->\nDrafted.',
            append=True))
        self.assert_notepad_shape(after)
        after = self._run(self.profile, PROFILE, lambda: person.run_edit(
            self.root, PID, 'stories', text='All new.'))
        self.assert_notepad_shape(after)
        self.assertTrue(after.endswith('## Stories\r\nAll new.'))

    def test_person_edit_note(self) -> None:
        after = self._run(self.profile, PROFILE, lambda: person.run_edit_note(
            self.root, PID, 'stories', 'Found in the attic, 1962.', 'Found in the attic, 1963.'))
        self.assert_notepad_shape(after)
        self.assertTrue(after.endswith('## Stories\r\nFound in the attic, 1963.'))

    def test_source_note(self) -> None:
        after = self._run(self.source, SOURCE, lambda: source.run_source_note(
            self.root, SID, text='NEW NOTE.'))
        self.assert_notepad_shape(after)
        self.assertTrue(after.endswith('Found in the attic, 1962.\r\n\r\nNEW NOTE.'))

    def test_source_note_lf_file_unchanged_behaviour(self) -> None:
        after = self._run(self.source, SOURCE, lambda: source.run_source_note(
            self.root, SID, text='NEW NOTE.'), crlf=False)
        self.assertEqual(after, SOURCE + '\n\nNEW NOTE.')

    def test_source_edit_note(self) -> None:
        after = self._run(self.source, SOURCE, lambda: source.run_source_edit_note(
            self.root, SID, old_text='Found in the attic, 1962.',
            text='Found in the attic, 1963.'))
        self.assert_notepad_shape(after)
        self.assertTrue(after.endswith('## Notes\r\nFound in the attic, 1963.'))

    def test_event_note(self) -> None:
        after = self._run(self.event, EVENT, lambda: event.run_event_note(
            self.root, EID, 'notes', 'NEW NOTE.'))
        self.assert_notepad_shape(after)
        self.assertTrue(after.endswith('Found in the attic, 1962.\r\n\r\nNEW NOTE.'))

    def test_event_edit_append_and_replace(self) -> None:
        after = self._run(self.event, EVENT, lambda: event.run_event_edit(
            self.root, EID, 'notes', text='More.', append=True))
        self.assert_notepad_shape(after)
        after = self._run(self.event, EVENT, lambda: event.run_event_edit(
            self.root, EID, 'notes', text='All new.'))
        self.assert_notepad_shape(after)
        self.assertTrue(after.endswith('## Notes\r\nAll new.'))

    def test_event_edit_note(self) -> None:
        after = self._run(self.event, EVENT, lambda: event.run_event_edit_note(
            self.root, EID, 'notes', 'Found in the attic, 1962.', 'Found in the attic, 1963.'))
        self.assert_notepad_shape(after)
        self.assertTrue(after.endswith('## Notes\r\nFound in the attic, 1963.'))


class ResearchLogTests(_Checks):
    """A search logged into a research log he saved in Notepad keeps the log
    CRLF; an LF log gets exactly the bytes it always did."""

    LOG = ('# Research log\n'
           '\n'
           '- date: 2026-01-01\n'
           '  question: "Where was Thomas born?"\n'
           '  repository: FamilySearch\n'
           '  result: nothing')

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'arc'
        (self.root / 'notes').mkdir(parents=True)
        self.log = self.root / 'notes' / 'research-log.md'

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _log(self, text: str) -> str:
        self.log.write_bytes(text.encode('utf-8'))
        append_research_log_entry(
            self.root, date='2026-02-02', question='Where was Mary born?',
            repository='Ancestry', result='nothing')
        return self.log.read_bytes().decode('utf-8')

    def test_notepad_log_stays_crlf_without_a_final_newline(self) -> None:
        after = self._log(_crlf(self.LOG))
        self.assert_notepad_shape(after)
        self.assertTrue(after.startswith(_crlf(self.LOG) + '\r\n\r\n- date: 2026-02-02\r\n'))
        self.assertTrue(after.endswith('  result: nothing'))
        # A second search still lands as its own entry.
        self.assertEqual(self._log(after).count('- date: '), 3)

    def test_crlf_log_ending_in_a_newline_stays_crlf(self) -> None:
        after = self._log(_crlf(self.LOG + '\n'))
        self.assertNotIn('\n', after.replace('\r\n', ''))
        self.assertTrue(after.endswith('\r\n\r\n- date: 2026-02-02\r\n'
                                       '  question: "Where was Mary born?"\r\n'
                                       '  repository: Ancestry\r\n'
                                       '  result: nothing\r\n'))

    def test_lf_logs_unchanged(self) -> None:
        entry = ('- date: 2026-02-02\n  question: "Where was Mary born?"\n'
                 '  repository: Ancestry\n  result: nothing\n')
        self.assertEqual(self._log(self.LOG), self.LOG + '\n\n' + entry)
        self.assertEqual(self._log(self.LOG + '\n'), self.LOG + '\n\n' + entry)


if __name__ == '__main__':
    unittest.main()
