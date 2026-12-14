"""
test_lib_text.py - the _lib text helpers shared by export/publication tools.

Covers the round-2 consolidation wave (private/plans/review-round2-fixes.md):

  - read_text_exact / write_text_exact - the newline-exact IO pair (finding 3c):
    a read/modify/write round-trip must not translate CRLF/LF line endings.
  - strip_unaccepted_drafts - THE one draft-strip implementation (cleanup K1),
    with the fail-closed damaged-marker contract (finding 18/X1: a marker the
    grammar cannot account for returns ('', problem), never the draft) and the
    `[ \t]` heading-boundary fix (finding 17/X2: a bare `##` line no longer
    swallows the next line into the "heading").
  - transcript_review_state / transcript_text_is_unchecked - the same marker
    pair read from the other end: has a human checked this transcript against
    the picture it was read from? Four states (unreviewed / verified / unmarked
    / damaged), with damaged failing closed like the stripper above, per the
    transcribe-source skill's marker contract.
  - is_generated_text / is_generated_file - first-non-blank-line GENERATED
    ownership, BOM tolerated (finding 12/K3).
  - resolve_typed_ref - the shared typed resolver (K4); index/lint/confirm
    re-point their local copies in the next wave, so these tests pin the
    contract those owners will inherit.
  - resolve_root_arg - the --root chokepoint (finding 10): an explicit --root
    without fha.yaml refuses at the ONE shared site, so report/capture/
    photoindex and every other caller inherit the guard instead of hand-copying
    it (the three copies in index/find/id-check had already diverged).
  - _read_unfenced_claims (via read_record) - strict-first parsing: a ```
    quoted inside an unfenced claim's `value: |` is evidence, not a fence,
    and must survive the read; the drop retry stays for half-typed fences.
  - read_text_or_report / undecodable_file_recorder (#68) - the shared fix for
    `UnicodeDecodeError` (a ValueError, not an OSError) crashing a read the
    codebase guarded only with `except OSError`: a bad decode returns `None`
    like a missing file always did, optionally reporting the path through a
    caller-supplied callback instead of raising. `tools/lint.py`'s six sites
    are the first consumer (tests/test_lint.py); this file pins the shared
    primitive itself.

The site/wikitree integration halves of the draft-strip contract live in
tests/test_site.py (withhold + warn) and tests/test_wikitree.py (refusal).
"""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402 - attribute access, so a missing helper fails per test
from _lib import (
    apply_private_fence,
    is_generated_file,
    is_generated_text,
    read_record,
    read_text_exact,
    read_text_or_report,
    reapply_newline,
    resolve_root_arg,
    resolve_typed_ref,
    strip_unaccepted_drafts,
    transcript_review_state,
    transcript_text_is_unchecked,
    undecodable_file_recorder,
    write_text_exact,
)


class ExactNewlineIOTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_crlf_file_round_trips_byte_identical(self):
        p = self.dir / 'crlf.md'
        original = b'---\r\nid: S-aaaaaaaaaa\r\n---\r\nline one\r\nline two\r\n'
        p.write_bytes(original)
        text = read_text_exact(p)
        self.assertIn('\r\n', text)          # CRLF survived the read
        write_text_exact(p, text)
        self.assertEqual(p.read_bytes(), original)

    def test_lf_write_not_crlf_translated(self):
        # The write half of the hazard: on Windows the default text mode
        # would turn every \n into \r\n.
        p = self.dir / 'lf.md'
        write_text_exact(p, 'a\nb\n')
        self.assertEqual(p.read_bytes(), b'a\nb\n')

    def test_reapply_newline_restores_crlf(self):
        # The surgical editors splitlines()+'\n'.join() to LF; reapply_newline
        # restores the record's own convention so a one-line edit doesn't churn
        # every ending.
        self.assertEqual(reapply_newline('a\nb\n', 'x\r\ny\r\n'), 'a\r\nb\r\n')

    def test_reapply_newline_lf_is_noop(self):
        self.assertEqual(reapply_newline('a\nb\n', 'x\ny\n'), 'a\nb\n')

    def test_reapply_newline_does_not_double_crlf(self):
        # An edit path that already preserved CRLF (a regex sub over exact text)
        # must not be turned into \r\r\n.
        self.assertEqual(reapply_newline('a\r\nb\r\n', 'x\r\ny'), 'a\r\nb\r\n')


class StripUnacceptedDraftsTests(unittest.TestCase):
    """The marker grammar mirrors confirm.py's _AI_DRAFT_RE (`<!--` + optional
    whitespace + word + lazy body + `-->`, DOTALL); these tests pin that
    grammar's edges plus the fail-closed signaling for damaged markers."""

    # - well-formed input: same behavior the per-tool copies had -

    def test_end_marker_style_draft_cut_human_kept(self):
        out, problem = strip_unaccepted_drafts(
            '## Biography\n'
            'Drafted paragraph one.\n\n'
            'Drafted paragraph two.\n\n'
            '<!-- AI-DRAFT 2026-07-01 claude-x - drafted from census -->\n\n'
            'A human-written paragraph that stays.\n')
        self.assertIsNone(problem)
        self.assertIn('A human-written paragraph that stays.', out)
        self.assertNotIn('Drafted paragraph', out)
        self.assertNotIn('AI-DRAFT', out)

    def test_accepted_publishes_with_marker_removed(self):
        out, problem = strip_unaccepted_drafts(
            'An accepted paragraph.\n\n'
            '<!-- AI-ACCEPTED 2026-06-01 claude-x - v1 (accepted 2026-06-20) -->\n')
        self.assertIsNone(problem)
        self.assertIn('An accepted paragraph.', out)
        self.assertNotIn('AI-ACCEPTED', out)

    def test_emptied_section_heading_dropped(self):
        out, problem = strip_unaccepted_drafts(
            '## Stories\nA drafted tale.\n\n<!-- AI-DRAFT 2026-07-01 m - s -->\n')
        self.assertIsNone(problem)
        self.assertNotIn('## Stories', out)
        self.assertNotIn('A drafted tale.', out)

    def test_nospace_multiline_marker(self):
        # `<!--AI-DRAFT` (no space) and a marker body spanning lines are both
        # inside the grammar.
        out, problem = strip_unaccepted_drafts(
            'X.\n\n<!--AI-DRAFT 2026-07-01 m\n - long note -->\n\nKept.')
        self.assertIsNone(problem)
        self.assertNotIn('X.', out)
        self.assertIn('Kept.', out)

    def test_subheading_inside_draft_is_excluded(self):
        # A ###+ subheading is draft content, not a boundary - otherwise the
        # top of an unaccepted draft would publish.
        out, problem = strip_unaccepted_drafts(
            '## Biography\n\nHuman intro.\n\n<!-- AI-ACCEPTED 1 m - n -->\n\n'
            '### Early life\n\nDraft para.\n\n<!-- AI-DRAFT 2 m - n -->\n')
        self.assertIsNone(problem)
        self.assertIn('Human intro.', out)
        self.assertNotIn('Early life', out)
        self.assertNotIn('Draft para.', out)
        self.assertNotIn('AI-', out)

    def test_text_without_markers_untouched(self):
        text = 'Plain.\n\n\n\nText with <!-- an ordinary comment -->.\n'
        self.assertEqual(strip_unaccepted_drafts(text), (text, None))

    # - X2: the [ \t] heading boundary -

    def test_bare_heading_line_no_longer_swallows_next_line(self):
        # With `\s` in the heading regex, `##\n` matched as a heading whose
        # text was the ENTIRE next line, making that line a boundary survivor:
        # one line of unaccepted draft published. `[ \t]` closes it - a bare
        # `##` is not a boundary, so the cut runs up to the accepted marker.
        out, problem = strip_unaccepted_drafts(
            '## Biography\n\nIntro.\n\n<!-- AI-ACCEPTED 1 m - n -->\n\n'
            '##\nLeaked draft line.\n\nMore draft.\n\n<!-- AI-DRAFT 2 m - n -->\n')
        self.assertIsNone(problem)
        self.assertIn('Intro.', out)
        self.assertNotIn('Leaked draft line.', out)
        self.assertNotIn('More draft.', out)

    # - X1: damaged markers fail closed -

    def test_unterminated_draft_marker_signals_and_returns_nothing(self):
        out, problem = strip_unaccepted_drafts(
            'Human text.\n\nDraft text.\n\n<!-- AI-DRAFT 2026-07-01 m - no arrow\n')
        self.assertEqual(out, '')            # NOTHING publishes, not even human text
        self.assertIsNotNone(problem)
        self.assertIn('AI-DRAFT', problem)
        self.assertIn('-->', problem)

    def test_wrap_style_signals_instead_of_leaking_below(self):
        # Wrap-style authoring (the natural reading of "goes inside markers"):
        # the leading marker is complete, so the old code cut the HUMAN text
        # above it and published the draft below. The orphan closer now trips
        # the residue check and everything is withheld.
        out, problem = strip_unaccepted_drafts(
            'Human text above.\n\n'
            '<!-- AI-DRAFT 2026-07-01 claude-x - wrap -->\n'
            'Wrapped draft paragraph.\n'
            '<!-- /AI-DRAFT -->\n')
        self.assertEqual(out, '')
        self.assertIsNotNone(problem)

    def test_orphan_closer_alone_signals(self):
        out, problem = strip_unaccepted_drafts('Text.\n<!-- /AI-DRAFT -->\n')
        self.assertEqual(out, '')
        self.assertIsNotNone(problem)

    def test_unterminated_accepted_marker_signals(self):
        # Same hazard family: a broken AI-ACCEPTED marker would ship its
        # dangling comment text as visible output, and it corrupts the
        # boundary scan for any draft below it.
        out, problem = strip_unaccepted_drafts(
            'Para.\n\n<!-- AI-ACCEPTED 2026-06-01 m - no arrow\n')
        self.assertEqual(out, '')
        self.assertIn('AI-ACCEPTED', problem)

    def test_prose_mention_of_marker_word_signals(self):
        # Deliberate over-withholding: a bare textual 'AI-DRAFT' cannot be
        # told from a mangled marker without guessing, and guessing is what
        # this function exists to never do. The problem message sends the
        # human to the file either way.
        out, problem = strip_unaccepted_drafts('The AI-DRAFT workflow is neat.\n')
        self.assertEqual(out, '')
        self.assertIsNotNone(problem)

    def test_damaged_marker_beside_valid_marker_still_signals(self):
        # One complete marker must not launder a second, damaged one.
        out, problem = strip_unaccepted_drafts(
            'Draft A.\n\n<!-- AI-DRAFT 1 m - ok -->\n\n'
            'Draft B.\n\n<!-- AI-DRAFT 2 m - broken\n')
        self.assertEqual(out, '')
        self.assertIsNotNone(problem)


class PrivateFenceTests(unittest.TestCase):
    """`<!-- private -->…<!-- /private -->` hides prose from a public/standalone
    build (drop=True) but is kept, marker-stripped, in the linked preview."""

    def test_closed_block_dropped_on_publish(self):
        t = 'A\n\n<!-- private -->\nSECRET\n<!-- /private -->\n\nB'
        self.assertEqual(apply_private_fence(t, drop=True), 'A\n\nB')

    def test_closed_block_kept_but_markers_stripped_in_preview(self):
        t = 'A\n<!-- private -->\nkept\n<!-- /private -->\nB'
        out = apply_private_fence(t, drop=False)
        self.assertIn('kept', out)
        self.assertNotIn('private', out)          # both markers gone

    def test_unterminated_fence_fails_closed(self):
        # No closing marker → drop from the opener to end rather than risk a leak.
        t = 'Public.\n<!-- private -->\nSECRET no closer\nmore'
        self.assertEqual(apply_private_fence(t, drop=True), 'Public.\n')
        self.assertIn('SECRET no closer', apply_private_fence(t, drop=False))

    def test_multiple_blocks_all_dropped(self):
        t = 'one <!-- private --> SECRET1 <!-- /private --> two <!-- private --> SECRET2 <!-- /private --> three'
        out = apply_private_fence(t, drop=True)
        self.assertNotIn('SECRET1', out)
        self.assertNotIn('SECRET2', out)
        for kept in ('one', 'two', 'three'):
            self.assertIn(kept, out)

    def test_no_marker_untouched(self):
        t = 'He was a private in the 15th Kansas.'   # the word, not a fence
        self.assertEqual(apply_private_fence(t, drop=True), t)

    def test_nested_fence_holds_until_its_own_closer(self):
        # He wraps a whole section in a fence while the template's example
        # fence is still inside it: everything up to the OUTER closer is his
        # private text. Pairing on the first closer published the tail.
        t = ('Public.\n<!-- private -->\nouter\n<!-- private -->\ninner\n'
             '<!-- /private -->\nOUTER-TAIL\n<!-- /private -->\nAfter.')
        out = _lib.apply_private_fence(t, drop=True)
        self.assertNotIn('OUTER-TAIL', out)
        self.assertNotIn('inner', out)
        self.assertIn('Public.', out)
        self.assertIn('After.', out)

    def test_nested_fence_unclosed_outer_drops_to_end(self):
        t = 'Public.\n<!-- private -->\na\n<!-- private -->\nb\n<!-- /private -->\nTAIL'
        self.assertEqual(_lib.apply_private_fence(t, drop=True), 'Public.\n')

    def test_stray_closer_hides_nothing(self):
        t = 'Kept one.\n<!-- /private -->\nKept two.'
        out = _lib.apply_private_fence(t, drop=True)
        self.assertIn('Kept one.', out)
        self.assertIn('Kept two.', out)
        self.assertNotIn('private', out)

    # #827: a fence line that lost its `-->`. Read as an ordinary comment, the
    # opening line printed the fenced words on the shared site.
    BROKEN = 'words\n<!-- private\na line meant to stay home\n<!-- /private -->\nafter'

    def test_an_opening_line_missing_its_arrow_hides_everything_after_it(self):
        self.assertEqual(_lib.apply_private_fence(self.BROKEN, drop=True), 'words\n')
        out, problem = _lib.withhold_private_and_drafts(self.BROKEN, drop_private=True)
        self.assertIsNone(problem)
        self.assertEqual(out, 'words\n')

    def test_the_preview_keeps_the_words_and_drops_the_broken_line(self):
        out = _lib.apply_private_fence(self.BROKEN, drop=False)
        self.assertIn('a line meant to stay home', out)
        self.assertIn('after', out)
        self.assertNotIn('<!--', out)

    def test_a_broken_opener_inside_a_fence_hides_to_the_end_too(self):
        t = 'A\n<!-- private -->\nx\n<!-- private\ny\n<!-- /private -->\n<!-- /private -->\nTAIL'
        self.assertEqual(_lib.apply_private_fence(t, drop=True), 'A\n')

    def test_a_closing_line_missing_its_arrow_hides_to_the_end(self):
        t = 'A\n<!-- private -->\nSECRET\n<!-- /private\nTAIL'
        self.assertEqual(_lib.apply_private_fence(t, drop=True), 'A\n')

    def test_a_broken_closing_line_with_no_fence_open_hides_nothing(self):
        t = 'Kept one.\n<!-- /private\nKept two.'
        out = _lib.apply_private_fence(t, drop=True)
        self.assertIn('Kept one.', out)
        self.assertIn('Kept two.', out)
        self.assertNotIn('<!--', out)

    def test_well_formed_forms_and_other_comments_are_unchanged(self):
        for t in ('A\n<!-- private\n-->\nSECRET\n<!-- /private -->\nB',
                  'A\n<!--private-->SECRET<!--/private-->B'):
            with self.subTest(text=t):
                self.assertNotIn('SECRET', _lib.apply_private_fence(t, drop=True))
                self.assertEqual(_lib.private_fence_problems(t), [])
        for t in ('A <!-- private: ask Rose --> B', 'A <!-- keep this private --> B',
                  'He was a private in the 15th Kansas.', 'A <!-- privately held --> B',
                  'Public.\n<!-- private -->\nnever closed'):
            with self.subTest(text=t):
                if 'never closed' not in t:
                    self.assertEqual(_lib.apply_private_fence(t, drop=True), t)
                self.assertEqual(_lib.private_fence_problems(t), [])

    def test_problems_name_the_line_and_the_fix(self):
        found = _lib.private_fence_problems(self.BROKEN)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][0], 2)
        self.assertIn('Add " -->" at the end of that line', found[0][1])
        found = _lib.private_fence_problems('A\n<!-- private -->\nB\n<!-- /private\nC')
        self.assertEqual([n for n, _s in found], [4])
        self.assertIn('missing', found[0][1])

    def test_a_closer_with_no_opener_is_a_problem_but_hides_nothing(self):
        t = 'Kept one.\n\n<!-- /private -->\nKept two.'
        self.assertIn('Kept one.', _lib.apply_private_fence(t, drop=True))
        found = _lib.private_fence_problems(t)
        self.assertEqual([n for n, _s in found], [3])
        self.assertIn('closes no fence', found[0][1])
        self.assertEqual(_lib.private_fence_problems(
            'A\n<!-- private -->\nB\n<!-- /private -->\n<!-- /private -->\n'), [(5, found[0][1])])

    def test_a_comment_that_reaches_its_arrow_is_an_ordinary_comment(self):
        # A note to himself that starts with the word and closes a line or two
        # later hides nothing: blanking the rest of a long person file for it
        # would be the opposite mistake.
        for t in ('<!-- private\nnote to self\n-->\nafter',
                  '<!-- private: remember\nthe deed\n-->\nafter',
                  '<!-- private-collection\nx\n-->\nafter'):
            with self.subTest(text=t):
                self.assertIn('after', _lib.apply_private_fence(t, drop=True))
                self.assertEqual(_lib.withhold_private_and_drafts(t, drop_private=True)[0], t)
                self.assertEqual(_lib.private_fence_problems(t), [])

    def test_an_opener_that_runs_into_the_next_comment_on_one_line_hides_the_rest(self):
        t = 'words <!-- private SECRET <!-- /private --> after'
        self.assertEqual(_lib.apply_private_fence(t, drop=True), 'words ')
        self.assertEqual([n for n, _s in _lib.private_fence_problems(t)], [1])

    def test_an_opener_missing_only_its_last_character_still_hides(self):
        for t in ('A\n<!-- private --\nSECRET\n<!-- /private -->\nB',
                  'A\n<!-- private -- >\nSECRET\n<!-- /private -->\nB'):
            with self.subTest(text=t):
                self.assertEqual(_lib.apply_private_fence(t, drop=True), 'A\n')

    def test_many_broken_openers_on_one_line_are_read_quickly(self):
        import time
        t = 'x ' + '<!-- private a ' * 20000
        started = time.perf_counter()
        _lib.apply_private_fence(t, drop=True)
        _lib.private_fence_problems(t)
        _lib.withhold_private_and_drafts(t, drop_private=True)
        self.assertLess(time.perf_counter() - started, 2.0)

    def test_many_markers_are_counted_into_lines_quickly(self):
        import time
        t = '<!-- /private -->\nword\n' * 20000
        started = time.perf_counter()
        found = _lib.private_fence_problems(t)
        self.assertLess(time.perf_counter() - started, 2.0)
        self.assertEqual(found[-1][0], 39999)

    def test_a_new_section_is_not_slipped_in_below_a_broken_opener(self):
        # Everything after the broken line is hidden from shared copies, so a
        # section added there would be too: refuse, as for an open fence.
        lines = ['## Biography\n', 'x\n', '<!-- private\n', 'y\n', '<!-- /private -->\n',
                 '## Friends & Family\n']
        with self.assertRaises(ValueError):
            _lib.ensure_section_in_order(lines, 0, 'Open Questions', '\n')
        ok = ['## Biography\n', '<!-- private -->\n', 'y\n', '<!-- /private -->\n',
              '## Friends & Family\n']
        self.assertTrue(_lib.ensure_section_in_order(ok, 0, 'Open Questions', '\n')[1])

    def test_count_counts_outer_fences_and_skips_the_ignored_example(self):
        t = ('<!-- private -->\nA\n<!-- private -->\nB\n<!-- /private -->\n<!-- /private -->\n'
             '<!-- private -->\n  The   example.\n<!-- /private -->\n')
        self.assertEqual(_lib.count_private_fences(t), 2)
        self.assertEqual(_lib.count_private_fences(t, ignore='The example.'), 1)


class WithholdPrivateAndDraftsTests(unittest.TestCase):
    """The two publication-time exclusions together. Each order on its own
    leaks; the combined pass must withhold the union of both."""

    def test_fence_around_a_drafts_last_paragraph_still_withholds_the_draft(self):
        # Fencing the marker must not turn the draft's first paragraph into
        # accepted prose.
        t = ('## Biography\nHuman text.\n<!-- AI-ACCEPTED 2026-06-01 -->\n\n'
             'DRAFT-P1.\n\n<!-- private -->\nDRAFT-P2.\n'
             '<!-- AI-DRAFT 2026-07-01 claude-x -->\n<!-- /private -->\n')
        out, problem = _lib.withhold_private_and_drafts(t, drop_private=True)
        self.assertIsNone(problem)
        self.assertNotIn('DRAFT-P1', out)
        self.assertNotIn('DRAFT-P2', out)
        self.assertIn('Human text.', out)
        self.assertNotIn('AI-', out)

    def test_fence_opened_above_a_draft_still_withholds_text_after_it(self):
        t = ('## Biography\nPublic.\n\n<!-- private -->\nSECRET-A\n\nDraft.\n'
             '<!-- AI-DRAFT 2026-07-01 -->\n\nSECRET-B\n<!-- /private -->\n\n## Stories\nTold.\n')
        out, problem = _lib.withhold_private_and_drafts(t, drop_private=True)
        self.assertIsNone(problem)
        for hidden in ('SECRET-A', 'SECRET-B', 'Draft.', 'private'):
            self.assertNotIn(hidden, out)
        self.assertIn('Told.', out)

    def test_damaged_marker_inside_a_fence_still_refuses(self):
        # Without the fence this is a damaged marker; the fence must not hide
        # the damage and let an earlier draft paragraph through.
        t = ('## Biography\nDRAFT-P1.\n\n<!-- private -->\nhunch\n'
             '<!-- /AI-DRAFT -->\n<!-- /private -->\n')
        out, problem = _lib.withhold_private_and_drafts(t, drop_private=True)
        self.assertIsNotNone(problem)
        self.assertEqual(out, '')

    def test_fence_opened_above_a_heading_cuts_exactly_the_union(self):
        # Round 2: the cut is the union of the draft ranges and the fence
        # ranges, both read from the original text - nothing outside either
        # is touched, however the two overlap.
        t = ('## Biography\nHUMAN-LAST.\n\n<!-- private -->\n## Research Notes\n'
             'Draft hunch.\n<!-- AI-DRAFT 2026-07-01 -->\n<!-- /private -->\n\n'
             '## Stories\nTold.\n')
        out, problem = _lib.withhold_private_and_drafts(t, drop_private=True)
        self.assertIsNone(problem)
        self.assertIn('HUMAN-LAST.', out)
        self.assertIn('## Stories\nTold.', out)
        self.assertNotIn('Draft hunch', out)
        self.assertNotIn('Research Notes', out)

    def test_without_a_fence_it_is_exactly_the_draft_stripper(self):
        t = ('## Biography\nHuman.\n<!-- AI-ACCEPTED 2026-06-01 -->\n\nDraft.\n'
             '<!-- AI-DRAFT 2026-07-01 -->\n')
        self.assertEqual(_lib.withhold_private_and_drafts(t, drop_private=True),
                         _lib.strip_unaccepted_drafts(t))

    def test_unfenced_draft_text_detection(self):
        inside = '## L\n<!-- private -->\nh\n<!-- AI-DRAFT x -->\n<!-- /private -->\n'
        straddle = '## L\nP1.\n\n<!-- private -->\nP2\n<!-- AI-DRAFT x -->\n<!-- /private -->\n'
        self.assertFalse(_lib.has_unfenced_draft_text(inside))
        self.assertTrue(_lib.has_unfenced_draft_text(straddle))
        self.assertFalse(_lib.has_unfenced_draft_text('## L\nNo drafts.\n'))

    def test_linked_preview_keeps_fenced_text(self):
        t = 'A\n<!-- private -->\nkept\n<!-- /private -->\nB'
        out, problem = _lib.withhold_private_and_drafts(t, drop_private=False)
        self.assertIsNone(problem)
        self.assertIn('kept', out)
        self.assertNotIn('private', out)


class GeneratedOwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_header_at_start(self):
        self.assertTrue(is_generated_text(
            '<!-- GENERATED by fha views timeline on 2026-01-01 - do not edit -->\nbody'))

    def test_leading_blank_lines_tolerated(self):
        # The finding-12 shape: normalize-links' byte-0 check treated this as
        # a hand-written record and rewrote inside it.
        self.assertTrue(is_generated_text('\n\n<!-- GENERATED by fha views x -->\n'))

    def test_bom_tolerated(self):
        self.assertTrue(is_generated_text('﻿<!-- GENERATED by fha views x -->'))

    def test_prose_file_is_not_generated(self):
        self.assertFalse(is_generated_text('# A profile\n\n<!-- GENERATED --> later'))

    def test_marker_later_in_body_does_not_count(self):
        self.assertFalse(is_generated_text('text\n<!-- GENERATED by fha views -->'))

    def test_empty_text_is_not_generated(self):
        self.assertFalse(is_generated_text(''))
        self.assertFalse(is_generated_text('\n \n\t\n'))

    def test_narrower_prefix_scopes_to_one_tool(self):
        views_prefix = '<!-- GENERATED by fha views'
        views_file = '<!-- GENERATED by fha views timeline on 2026-01-01 -->'
        other_file = '<!-- GENERATED by fha lint report on 2026-01-01 -->'
        self.assertTrue(is_generated_text(views_file, prefix=views_prefix))
        self.assertFalse(is_generated_text(other_file, prefix=views_prefix))
        self.assertTrue(is_generated_text(other_file))     # generic prefix: any tool

    def test_file_variants(self):
        gen = self.dir / 'gen.md'
        gen.write_text('\n<!-- GENERATED by fha views x -->\n', encoding='utf-8')
        self.assertTrue(is_generated_file(gen))
        bom = self.dir / 'bom.md'
        bom.write_bytes('﻿<!-- GENERATED by fha views x -->\n'.encode('utf-8'))
        self.assertTrue(is_generated_file(bom))
        hand = self.dir / 'hand.md'
        hand.write_text('# My notes\n', encoding='utf-8')
        self.assertFalse(is_generated_file(hand))

    def test_unreadable_path_is_not_generated(self):
        # A directory raises OSError on read: "cannot read" must mean
        # "treat as human-owned, never touch" for the deleters/overwriters.
        self.assertFalse(is_generated_file(self.dir))
        self.assertFalse(is_generated_file(self.dir / 'missing.md'))


class ResolveTypedRefTests(unittest.TestCase):
    ALIASES = {
        'sam rivera': 'p-aaaaaaaaaa',
        'fairview': 'l-bbbbbbbbbb',
    }

    def test_wikilinked_name_resolves_through_aliases(self):
        self.assertEqual(
            resolve_typed_ref('[[Sam Rivera]]', self.ALIASES, 'P'), 'p-aaaaaaaaaa')

    def test_type_filter_blocks_cross_type_edges(self):
        self.assertIsNone(resolve_typed_ref('[[Sam Rivera]]', self.ALIASES, 'L'))
        self.assertEqual(
            resolve_typed_ref('Fairview', self.ALIASES, 'L'), 'l-bbbbbbbbbb')

    def test_id_shaped_target_kept_even_when_dangling(self):
        # Integrity is lint's job (E005); the resolver keeps a real ID as-is.
        self.assertEqual(
            resolve_typed_ref('[[P-cccccccccc|Sam]]', self.ALIASES, 'P'),
            'p-cccccccccc')

    def test_bare_id_normalized_without_alias_map(self):
        self.assertEqual(resolve_typed_ref('P-CCCCCCCCCC', None, 'P'), 'p-cccccccccc')

    def test_near_miss_id_is_inert(self):
        # 9 chars / bad letter: not ID-shaped-valid, not an alias -> None.
        # Lint speaks about these separately (round-2 finding 7, its owner's
        # wave); the resolver's contract is only "never store garbage".
        self.assertIsNone(resolve_typed_ref('P-de957bcda', self.ALIASES, 'P'))
        self.assertIsNone(resolve_typed_ref('P-de957bcdal', self.ALIASES, 'P'))

    def test_unknown_and_empty_inputs_are_inert(self):
        self.assertIsNone(resolve_typed_ref('[[Nobody Known]]', self.ALIASES, 'P'))
        self.assertIsNone(resolve_typed_ref('', self.ALIASES, 'P'))
        self.assertIsNone(resolve_typed_ref(None, self.ALIASES, 'P'))
        self.assertIsNone(resolve_typed_ref('[[Sam Rivera]]', None, 'P'))

    def test_want_none_accepts_any_type(self):
        self.assertEqual(
            resolve_typed_ref('[[Fairview]]', self.ALIASES), 'l-bbbbbbbbbb')


class ResolveRootArgTests(unittest.TestCase):
    """The one chokepoint for --root validation (round-2 finding 10). Every
    tool that calls resolve_root_arg inherits the refusal; the per-tool guard
    copies in index/find/id-check were deleted in its favor, so these unit
    tests now pin the shared behavior every CLI-level guard test rides on."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _resolve(self, root, command=None):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            got = resolve_root_arg(SimpleNamespace(root=root), command=command)
        return got, err.getvalue()

    def test_explicit_root_without_fha_yaml_refused(self):
        got, err = self._resolve(str(self.dir))
        self.assertIsNone(got)
        self.assertIn('does not look like an archive', err)
        self.assertIn('fha.yaml', err)
        self.assertIn('--root', err)
        # The fabrication guarantee the message makes must be checkable.
        self.assertIn('Nothing was changed or created', err)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_explicit_root_with_fha_yaml_resolves(self):
        (self.dir / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        got, err = self._resolve(str(self.dir))
        self.assertEqual(got, self.dir.resolve())
        self.assertEqual(err, '')

    def test_fha_yaml_directory_is_not_an_archive_marker(self):
        # .is_file(), not .exists(): a folder named fha.yaml is not a config
        # (this is exactly where the hand copies had diverged).
        (self.dir / 'fha.yaml').mkdir()
        got, err = self._resolve(str(self.dir))
        self.assertIsNone(got)
        self.assertIn('does not look like an archive', err)

    def test_command_parameter_names_the_command(self):
        got, err = self._resolve(str(self.dir), command='fha id check')
        self.assertIsNone(got)
        self.assertIn('Run `fha id check` from inside your archive', err)

    def test_command_derived_from_dispatcher_namespace(self):
        # fha.py's add_subparsers(dest='command') stamps the subcommand name
        # on every dispatched namespace - tools that don't pass the parameter
        # still get an exact message through the fha front door.
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            got = resolve_root_arg(
                SimpleNamespace(root=str(self.dir), command='photoindex'))
        self.assertIsNone(got)
        self.assertIn('Run `fha photoindex` from inside your archive', err.getvalue())

    def test_generic_wording_when_no_command_known(self):
        # A tool's standalone parser namespace has neither hint.
        got, err = self._resolve(str(self.dir))
        self.assertIsNone(got)
        self.assertIn('Run the command from inside your archive', err)

    def test_no_root_and_no_archive_above_cwd_refused(self):
        # Auto-detect path unchanged: from a folder with no fha.yaml anywhere
        # above, the established missing-root message still fires. (A tempdir
        # is outside the repo tree, so nothing above it carries fha.yaml.)
        cwd = os.getcwd()
        os.chdir(self.dir)
        try:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                got = resolve_root_arg(SimpleNamespace(root=None))
        finally:
            os.chdir(cwd)
        self.assertIsNone(got)
        self.assertIn('cannot find archive root', err.getvalue())


_UNFENCED_QUOTED_FENCE = '''---
id: S-aaaaaaaaaa
title: Letter with a code block
source_type: letter
---

## Claims

- id: C-aaaaaaaaaa
  type: note
  persons: [P-aaaaaaaaaa]
  status: suggested
  value: |
    The letter includes a snippet:
    ```
    do not lose me
    ```
    and continues after it.

## Notes
'''

_UNFENCED_HALF_TYPED_FENCE = '''---
id: S-bbbbbbbbbb
title: Half-typed fence
source_type: letter
---

## Claims

```yaml
- id: C-bbbbbbbbbb
  type: note
  persons: [P-aaaaaaaaaa]
  status: suggested
  value: plain enough

## Notes
'''


class ReadUnfencedClaimsStrictFirstTests(unittest.TestCase):
    """`_read_unfenced_claims` must not mutate evidence as it reads (the
    review-fixes flag on finding 4's reader half): lint's --fix-claims-fence
    already REFUSES to drop ```-lookalike lines on disk, so the in-memory
    reader silently dropping the same lines meant every consumer saw
    different evidence than the file holds. Strict-first keeps the author's
    bytes when they parse; the drop retry keeps a half-typed fence readable."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _claims(self, text):
        p = self.dir / 'src.md'
        p.write_text(text, encoding='utf-8')
        return read_record(p)

    def test_quoted_fence_inside_value_survives_the_read(self):
        rec = self._claims(_UNFENCED_QUOTED_FENCE)
        self.assertTrue(rec['unfenced_claims'])
        self.assertEqual(len(rec['claims']), 1)
        value = rec['claims'][0]['value']
        self.assertIn('```', value)                    # the evidence bytes are intact
        self.assertIn('do not lose me', value)
        self.assertIn('and continues after it.', value)

    def test_half_typed_fence_still_parses_via_retry(self):
        # An opening ```yaml with no close breaks the strict parse; the
        # forgiving retry (drop fence lines) recovers the claims exactly as
        # the old reader did.
        rec = self._claims(_UNFENCED_HALF_TYPED_FENCE)
        self.assertTrue(rec['unfenced_claims'])
        self.assertEqual(len(rec['claims']), 1)
        self.assertEqual(rec['claims'][0]['id'], 'C-bbbbbbbbbb')

    def test_prose_under_claims_heading_still_never_claims(self):
        rec = self._claims(
            '---\nid: S-cccccccccc\ntitle: T\nsource_type: other\n---\n\n'
            '## Claims\n\nJust a sentence about claims, not YAML.\n')
        self.assertEqual(rec['claims'], [])
        self.assertFalse(rec['unfenced_claims'])

    def test_fence_only_section_is_empty(self):
        rec = self._claims(
            '---\nid: S-dddddddddd\ntitle: T\nsource_type: other\n---\n\n'
            '## Claims\n\n```\n')
        self.assertEqual(rec['claims'], [])
        self.assertFalse(rec['unfenced_claims'])


class TranscriptReviewStateTests(unittest.TestCase):
    """The transcribe-source contract, "The marker - how a consumer tells an
    unreviewed transcript from a checked one", walked row by row.

    A transcript a model read off a scan is searchable and, once indexed, looks
    exactly like evidence. Unlike the hole #46 closed, it does not return
    silence - it returns confident hits, and a misread word then travels as a
    fact nobody re-examines. So the file states its own status and this pair of
    functions reads it. Expected values come from the contract's table, not from
    what the implementation happens to return.
    """

    def test_a_draft_marker_means_nobody_has_checked_it(self):
        text = ('[Page 1]\nAged 57 years.\n\n'
                '<!-- AI-DRAFT 2026-08-16 some-model - transcript of '
                'probate.jpg, pages 1-1; not yet checked against the image by a '
                'human -->\n')
        self.assertEqual(transcript_review_state(text), 'unreviewed')
        self.assertTrue(transcript_text_is_unchecked(text))

    def test_an_accepted_marker_means_a_human_compared_it(self):
        text = ('[Page 1]\nAged 57 years.\n\n'
                '<!-- AI-ACCEPTED 2026-08-16 some-model - transcript of '
                'probate.jpg (accepted 2026-08-20) -->\n')
        self.assertEqual(transcript_review_state(text), 'verified')
        self.assertFalse(transcript_text_is_unchecked(text))

    def test_a_transcript_with_no_marker_is_unmarked_not_unreviewed(self):
        # The common case, and the one that decides whether the flag is worth
        # anything: a human's typing and an `fha source extract` dump of a PDF's
        # own text layer both arrive with no marker. Flagging those would flag
        # nearly every transcript in the archive and teach the reader to skip
        # the flag - which is how the marked ones get read as evidence.
        typed = '[Page 1]\nAged 57 years.\n'
        dumped = '[Page 1]\nIn the matter of the estate of Caleb Hartley.\n'
        for text in (typed, dumped, ''):
            self.assertEqual(transcript_review_state(text), 'unmarked')
            self.assertFalse(transcript_text_is_unchecked(text))

    def test_a_draft_marker_outranks_an_accepted_one(self):
        # Precedence: any AI-DRAFT marker anywhere makes the whole file
        # unreviewed. The marker sits at the END of the span it covers, so a
        # file carrying both has an unchecked span somewhere inside it.
        text = ('[Page 1]\nChecked passage.\n'
                '<!-- AI-ACCEPTED 2026-08-16 m (accepted 2026-08-20) -->\n'
                '[Page 2]\nA passage added later.\n'
                '<!-- AI-DRAFT 2026-08-21 m - pages 2-2 -->\n')
        self.assertEqual(transcript_review_state(text), 'unreviewed')
        self.assertTrue(transcript_text_is_unchecked(text))

    def test_a_marker_missing_its_closer_is_damaged_and_fails_closed(self):
        text = '[Page 1]\nAged 57 years.\n<!-- AI-DRAFT 2026-08-16 m\n'
        self.assertEqual(transcript_review_state(text), 'damaged')
        self.assertTrue(transcript_text_is_unchecked(text))

    def test_an_orphan_closer_is_damaged_not_verified(self):
        # `<!-- /AI-DRAFT -->` is a wrap-style closer the complete-marker
        # grammar cannot account for. Reading it as "no draft marker, therefore
        # checked" is the one wrong direction to fail in.
        text = '[Page 1]\nAged 57 years.\n<!-- /AI-DRAFT -->\n'
        self.assertEqual(transcript_review_state(text), 'damaged')
        self.assertTrue(transcript_text_is_unchecked(text))

    def test_a_stray_word_beside_a_good_accepted_marker_is_damaged(self):
        # The accepted marker alone would read `verified`; the loose mention
        # means the file's markers can no longer be trusted to describe it, and
        # `damaged` is treated as unchecked exactly as strip_unaccepted_drafts
        # withholds rather than guesses.
        text = ('[Page 1]\nThe clerk wrote AI-DRAFT in the margin.\n'
                '<!-- AI-ACCEPTED 2026-08-16 m (accepted 2026-08-20) -->\n')
        self.assertEqual(transcript_review_state(text), 'damaged')
        self.assertTrue(transcript_text_is_unchecked(text))

    def test_a_multi_line_marker_is_complete(self):
        # Same DOTALL grammar as confirm.py's flip regex: a marker comment may
        # span lines, and one that does is not damaged.
        text = ('[Page 1]\nAged 57 years.\n'
                '<!--\n  AI-DRAFT 2026-08-16 some-model\n'
                '  transcript of probate.jpg, pages 1-1\n-->\n')
        self.assertEqual(transcript_review_state(text), 'unreviewed')


class ReadTextOrReportTests(unittest.TestCase):
    """`read_text_or_report` / `undecodable_file_recorder` (#68): the shared
    primitive `tools/lint.py`'s six fixed sites are built on.

    `Path.read_text(encoding='utf-8')` raises `UnicodeDecodeError` - a
    ValueError, not an OSError - on a file saved in another codepage. The
    near-universal `except OSError` guard in this codebase does not catch
    that, so the read used to raise straight out of whatever command was
    running. This helper folds BOTH failure modes a caller already had to
    plan for (missing/unreadable file, and now a bad decode) into one `None`
    return, so a caller's existing "skip on failure" logic keeps working
    unchanged - only a decode failure, never a plain missing file, is
    reported through `on_decode_error`.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_valid_utf8_reads_through(self) -> None:
        p = self.dir / 'good.md'
        p.write_text('Grandma in Kraków, née Müller.\n', encoding='utf-8')
        self.assertEqual(read_text_or_report(p),
                         'Grandma in Kraków, née Müller.\n')

    def test_missing_file_returns_none_and_never_calls_back(self) -> None:
        calls = []
        result = read_text_or_report(self.dir / 'nope.md',
                                     on_decode_error=calls.append)
        self.assertIsNone(result)
        self.assertEqual(calls, [], 'a missing file is ordinary, not a decode failure')

    def test_cp1252_file_returns_none_and_calls_back_with_the_path(self) -> None:
        p = self.dir / 'bad.md'
        p.write_bytes('Grandma in Kraków.\n'.encode('cp1252'))
        calls = []
        result = read_text_or_report(p, on_decode_error=calls.append)
        self.assertIsNone(result)
        self.assertEqual(calls, [p])

    def test_cp1252_file_with_no_callback_still_returns_none(self) -> None:
        # A caller that only needs the text (index.py's own per-record shape)
        # must not be forced to supply on_decode_error.
        p = self.dir / 'bad.md'
        p.write_bytes('Grandma in Kraków.\n'.encode('cp1252'))
        self.assertIsNone(read_text_or_report(p))

    def test_the_file_is_never_rewritten(self) -> None:
        p = self.dir / 'bad.md'
        original = 'Grandma in Kraków.\n'.encode('cp1252')
        p.write_bytes(original)
        read_text_or_report(p, on_decode_error=lambda _p: None)
        self.assertEqual(p.read_bytes(), original)

    def test_recorder_deduplicates_first_seen_order(self) -> None:
        into: list = []
        record = undecodable_file_recorder(into)
        p1, p2 = Path('a.md'), Path('b.md')
        record(p1)
        record(p2)
        record(p1)   # a second pass touching the same file (#68's dedup contract)
        self.assertEqual(into, [p1, p2])

    def test_recorder_wired_through_read_text_or_report_deduplicates(self) -> None:
        p = self.dir / 'bad.md'
        p.write_bytes('Grandma in Kraków.\n'.encode('cp1252'))
        into: list = []
        on_decode_error = undecodable_file_recorder(into)
        read_text_or_report(p, on_decode_error=on_decode_error)
        read_text_or_report(p, on_decode_error=on_decode_error)
        self.assertEqual(into, [p])


class ReadRecordUndecodableTests(unittest.TestCase):
    """`read_record` on a file whose BYTES are not UTF-8 (#68).

    Every record read in the suite funnels through here, so this was the site
    the crash was actually reached from - `fha lint`, `fha index`, `fha report`
    and `fha doctor` all died with a traceback on one person file saved in
    cp1252, because `UnicodeDecodeError` is a ValueError and the guard is
    `except OSError`. The read now reports and returns "nothing was read
    here", the same shape an unopenable file always produced - with one
    difference the callers need: `undecodable` distinguishes "this file was
    never read" from "this file is empty", and no E010 is invented, because
    there is nothing inside the record for the human to correct.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.path = self.dir / 'x__anne_P-1111111111.md'
        self.path.write_bytes(
            ('---\nid: P-1111111111\nname: Anne Müller\n---\n\n'
             '## Biography\n\nBorn in Kraków.\n').encode('cp1252'))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_without_a_callback_the_read_still_raises(self) -> None:
        # Deliberate, and the most important line in this class. An empty
        # record is invisible to BOTH guards this codebase uses: a caller
        # testing `parse_errors` sees none (nothing was read, so nothing is
        # malformed) and a caller wrapping the read in `except Exception`
        # never fires. Empty content is not neutral - `restricted:` reads as
        # absent, so `fha site`/`fha wikitree` would publish a person who
        # asked to be left out, and `fha process` would skip its sidecar
        # refusal and delete the stub after scaffolding from nothing. The
        # report is opt-in per caller, and a caller opts in by having
        # somewhere to put it.
        with self.assertRaises(UnicodeDecodeError):
            read_record(self.path)

    def test_with_a_callback_it_reports_instead(self) -> None:
        rec = read_record(self.path, on_decode_error=lambda _p: None)
        self.assertTrue(rec['undecodable'])

    def test_nothing_is_read_out_of_it(self) -> None:
        rec = read_record(self.path, on_decode_error=lambda _p: None)
        self.assertEqual(rec['meta'], {})
        self.assertEqual(rec['claims'], [])
        self.assertEqual(rec['body'], '')

    def test_no_parse_error_is_invented(self) -> None:
        # The record is not malformed - only its encoding is wrong - so there
        # is nothing inside it for the human to fix, and E010 would name a
        # correction that does not exist. The caller that asked for this shape
        # reads `undecodable` instead.
        rec = read_record(self.path, on_decode_error=lambda _p: None)
        self.assertEqual(rec['parse_errors'], [])

    def test_the_callback_receives_the_path(self) -> None:
        calls: list = []
        read_record(self.path, on_decode_error=calls.append)
        self.assertEqual(calls, [self.path])

    def test_the_file_is_never_rewritten(self) -> None:
        before = self.path.read_bytes()
        read_record(self.path, on_decode_error=lambda _p: None)
        self.assertEqual(before, self.path.read_bytes())

    def test_a_missing_file_is_still_an_e010_and_not_a_decode_report(self) -> None:
        calls: list = []
        rec = read_record(self.dir / 'nope.md', on_decode_error=calls.append)
        self.assertFalse(rec['undecodable'])
        self.assertEqual([code for code, _ in rec['parse_errors']], ['E010'])
        self.assertEqual(calls, [])

    def test_a_good_record_carries_the_flag_as_false(self) -> None:
        good = self.dir / 'ok__jo_P-2222222222.md'
        good.write_text('---\nid: P-2222222222\nname: Jo\n---\n\nbody\n',
                        encoding='utf-8')
        rec = read_record(good)
        self.assertFalse(rec['undecodable'])
        self.assertEqual(rec['meta']['name'], 'Jo')


if __name__ == '__main__':
    unittest.main()
