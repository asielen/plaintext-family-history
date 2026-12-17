"""
test_transcript_notes.py: a transcript's working notes stay off shared copies
(SPEC section 16c, "Transcriber's notes").

What a relative reading the family site sees: the words of the record, and
nothing of the notes the transcriber kept about the work (claim ids, a
correction history, a research remark, sometimes a living person's name). A
heading `## Transcriber's notes` or `## Notes on this transcript` ends the
words a shared copy may print; everything from it to the end of the file
stays home. The owner's own preview may show the notes, labelled.

These test the one reading of that rule in `_lib`, which the site, the packet
and lint all ask. Invented names only.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402

WORDS = '> My parents were living in Fairview, so I stayed at home.\n'
NOTES_BODY = ('Claim c-0000000001 joined two separate sentences; corrected 2026-08-16.\n'
              "The archive has no siblings for him. Same mistake as the conflation "
              "found on John Hartley's page.\n")
ISSUE_REPRO = f"{WORDS}\n## Transcriber's notes\n\n{NOTES_BODY}"


class PublicationCutTests(unittest.TestCase):
    def words(self, text: str, drop_private: bool = True) -> str:
        kept, marks = _lib.transcript_words_for_publication(text, drop_private=drop_private)
        self.assertIsNone(marks.problem)
        return kept

    def test_the_issue_repro_publishes_only_the_words(self):
        kept = self.words(ISSUE_REPRO)
        self.assertIn('My parents were living in Fairview', kept)
        self.assertNotIn('c-0000000001', kept)
        self.assertNotIn('siblings', kept)
        self.assertNotIn("Transcriber's notes", kept)

    def test_the_owner_preview_words_leave_the_notes_out_too(self):
        # The preview shows them labelled, apart from the words, never as
        # part of the record's words.
        kept = self.words(ISSUE_REPRO, drop_private=False)
        self.assertNotIn('c-0000000001', kept)
        self.assertIn('My parents were living in Fairview', kept)

    def test_heading_variants(self):
        for heading in ("## Transcriber's notes", "## Transcriber’s notes",
                        "# TRANSCRIBER'S NOTES", "### transcriber's Notes",
                        "###### Transcriber's notes", "## Notes on this transcript",
                        "## notes on this transcript", "## Transcriber's notes ##",
                        "##   Transcriber's   notes  ", "   ## Transcriber's notes",
                        "## Transcriber's notes:", "**Transcriber's notes**",
                        "**Transcriber's notes:**", "**Transcriber's notes**:",
                        "Transcriber's notes:", "Transcriber's notes",
                        "## Transcriber's notes (2025)", "[Transcriber's notes]",
                        "## Transcriber's note", "## Transcriber notes", "Transcription notes:",
                        "## Transcribers' notes", "__Notes on this transcription__",
                        "*Transcriber's notes*", "## [Transcriber's notes]:",
                        "Transcriber's Notes.", "Transcriber's notes -", "Transcriber's notes \u2013",
                        "## Transcriber's notes \u2014", "**Transcriber's notes.**  "):
            with self.subTest(heading=heading):
                kept = self.words(f'{WORDS}\n{heading}\n\n{NOTES_BODY}')
                self.assertIn('Fairview', kept)
                self.assertNotIn('c-0000000001', kept)

    def test_a_setext_heading_is_cut_with_its_underline(self):
        for rule in ('---', '==='):
            with self.subTest(rule=rule):
                text = f"{WORDS}\nTranscriber's notes\n{rule}\n\nAunt Rose Smith (living).\n"
                kept = self.words(text)
                self.assertIn('Fairview', kept)
                self.assertNotIn('Aunt Rose', kept)

    def test_a_long_run_of_spaces_reads_fast(self):
        import time
        for tail in ('', 'x', ' more words', '(2025', '**'):
            text = WORDS + "Transcriber's notes" + ' ' * 200 + tail + '\n' + 'y' * 50 + '\n'
            started = time.monotonic()
            _lib.split_transcript_notes(text)
            self.assertLess(time.monotonic() - started, 0.2, repr(tail))

    def test_crlf_line_ends(self):
        text = ISSUE_REPRO.replace('\n', '\r\n')
        self.assertNotIn('c-0000000001', self.words(text))

    def test_other_headings_are_not_the_cut(self):
        for heading in ('## Notes', "## Transcriber's notes on page 2", '####### Transcriber\'s notes',
                        "## The transcriber's notes were lost", 'Notes', '**Notes**',
                        "The transcriber's notes were lost:", "Transcriber's notes said so."):
            with self.subTest(heading=heading):
                kept = self.words(f'{WORDS}\n{heading}\n\nStill the record.\n')
                self.assertIn('Still the record.', kept)

    def test_everything_after_the_heading_is_cut_even_a_later_section(self):
        text = (f"{WORDS}\n## Transcriber's notes\n\nc-0000000001 fixed.\n\n"
                '## Page 2\n\nMore of the letter.\n')
        kept = self.words(text)
        self.assertNotIn('c-0000000001', kept)
        self.assertNotIn('More of the letter.', kept)

    def test_a_heading_inside_a_private_fence_still_ends_the_words(self):
        # Fail closed: what follows the fence is cut too on a shared copy.
        text = (f"{WORDS}\n<!-- private -->\n## Transcriber's notes\nSecret.\n<!-- /private -->\n"
                'Research remark after the fence.\n')
        kept = self.words(text)
        self.assertIn('Fairview', kept)
        self.assertNotIn('Secret.', kept)
        self.assertNotIn('Research remark', kept)
        self.assertNotIn('<!--', kept)

    def test_a_fence_opened_above_the_heading_is_still_cut(self):
        text = (f'{WORDS}<!-- private -->\nAunt owes us money.\n\n'
                "## Transcriber's notes\n\nc-0000000001\n<!-- /private -->\n")
        kept = self.words(text)
        self.assertIn('Fairview', kept)
        self.assertNotIn('owes us money', kept)
        self.assertNotIn('c-0000000001', kept)

    def test_a_draft_marker_below_the_notes_still_labels_the_words_unchecked(self):
        text = (f"{WORDS}\n## Transcriber's notes\n\nc-0000000001\n\n"
                '<!-- AI-DRAFT 2026-12-01 some-model - read from the scan -->\n')
        kept, marks = _lib.transcript_words_for_publication(text, drop_private=True)
        self.assertTrue(marks.unchecked)
        self.assertNotIn('c-0000000001', kept)
        self.assertNotIn('AI-DRAFT', kept)

    def test_no_notes_heading_gives_the_same_words_as_before(self):
        # Byte-identical to the rule before the notes cut: markers and fences only.
        text = ('# Transcript\n\n[Page 1]\nDear sister.\n<!-- private -->x<!-- /private -->\n'
                '## Notes\n\nA note that is the record\'s own.\n\n'
                '<!-- AI-DRAFT 2026-12-01 m -->\n')
        kept = self.words(text)
        self.assertEqual(kept, '# Transcript\n\n[Page 1]\nDear sister.\n\n## Notes\n\n'
                               "A note that is the record's own.\n\n\n")


class SplitTests(unittest.TestCase):
    def test_split_gives_the_words_and_the_notes(self):
        words, notes = _lib.split_transcript_notes(ISSUE_REPRO)
        self.assertEqual(words, f'{WORDS}\n')
        self.assertTrue(notes.startswith("## Transcriber's notes"))
        self.assertIn('c-0000000001', notes)

    def test_no_heading_means_no_notes(self):
        self.assertEqual(_lib.split_transcript_notes(WORDS), (WORDS, ''))
        self.assertEqual(_lib.split_transcript_notes(''), ('', ''))

    def test_the_first_heading_wins(self):
        text = f"{WORDS}## Notes on this transcript\nA.\n## Transcriber's notes\nB.\n"
        words, notes = _lib.split_transcript_notes(text)
        self.assertEqual(words, WORDS)
        self.assertIn('A.', notes)
        self.assertIn('B.', notes)

    def test_preview_notes_are_the_body_without_markers_or_the_heading(self):
        text = (f"{WORDS}\n## Transcriber's notes\n\nc-0000000001 fixed.\n"
                '<!-- private -->Owner only.<!-- /private -->\n'
                '<!-- AI-DRAFT 2026-12-01 m -->\n')
        notes = _lib.transcript_working_notes(text)
        self.assertIn('c-0000000001 fixed.', notes)
        self.assertIn('Owner only.', notes)     # the preview keeps a fence's words
        self.assertNotIn('<!--', notes)
        self.assertNotIn("Transcriber's notes", notes)
        self.assertEqual(_lib.transcript_working_notes(WORDS), '')

    def test_preview_notes_drop_a_setext_underline(self):
        notes = _lib.transcript_working_notes(f"{WORDS}Transcriber's notes\n---\nRe-read.\n")
        self.assertEqual(notes, 'Re-read.')


if __name__ == '__main__':
    unittest.main()
