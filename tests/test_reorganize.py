"""
test_reorganize.py - fha reorganize, the documents-root bulk-tidy tool (#107).

The engine reads source records and the documents tree directly (no index
needed), so the fixture here is a tiny on-disk archive: one or more source
records with `files:` inventories, plus documents-root files placed flat,
one level down in a type folder, or nested inside a hand-made folder - the
three shapes the eligibility rule (`_plan`) has to tell apart. Photos are
out of scope for this tool by design (see `reorganize.py`'s module
docstring), so no photos fixture is needed here.

Run: py -3.14 -m unittest tests.test_reorganize -v   (from the repo root)
"""

import contextlib
import io
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import reconcile
import reorganize
from _lib import (
    EXIT_CLEAN, EXIT_FAILURE, EXIT_WARNINGS, Result, load_fha_yaml, read_record,
    source_documents_layout, source_documents_type_folder,
)

SID_A = 'S-2b3c4d5e6f'
SID_B = 'S-3c4d5e6f7g'
SID_C = 'S-4d5e6f7g8h'
SID_D = 'S-5e6f7g8h9j'


def _make_archive(tmp: Path) -> Path:
    """A minimal archive root: internal documents/ and photos/ roots."""
    archive = tmp / 'archive'
    (archive / 'documents').mkdir(parents=True)
    (archive / 'sources').mkdir(parents=True)
    (archive / 'fha.yaml').write_text(
        'roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
    return archive


def _records_subdir(source_type: str) -> str:
    """The `sources/{type}/` folder a record of this type lives in (SPEC §14)."""
    return {'photo': 'photos', 'proof-argument': 'proofs'}.get(source_type, source_type)


def _write_record(archive: Path, sid: str, source_type: str, aliases: list[str],
                   *, slug: str = 'thing', record_dir: str | None = None,
                   copies: list[str | None] | None = None) -> Path:
    """A minimal but complete source record naming the given documents-root
    aliases. `copies` (one per alias, or None) sets each `files:` entry's
    `copy:` field."""
    subdir = record_dir if record_dir is not None else _records_subdir(source_type)
    rec_dir = archive / 'sources' / subdir
    rec_dir.mkdir(parents=True, exist_ok=True)
    copies = copies if copies is not None else [None] * len(aliases)
    lines = ''
    for a, c in zip(aliases, copies):
        lines += f'  - file: {a}\n    is_primary: true\n'
        if c:
            lines += f'    copy: {c}\n'
    text = (
        '---\n'
        f'id: {sid}\n'
        f'title: Title for {sid}\n'
        f'source_type: {source_type}\n'
        f'files:\n{lines}'
        '---\n\n## Claims\n```yaml\n[]\n```\n'
    )
    rec = rec_dir / f'{slug}_{sid}.md'
    rec.write_text(text, encoding='utf-8')
    return rec


def _write_file(archive: Path, rel: str, content: bytes = b'bytes') -> Path:
    p = archive / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return p


class ReorganizeSurveyTests(unittest.TestCase):
    """Dry-run / plan correctness - nothing is ever written by these tests."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.archive = _make_archive(self.tmp)
        self.config = load_fha_yaml(self.archive)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, **kw):
        return reorganize.run_reorganize(self.archive, self.config, **kw)

    def _snapshot(self) -> set:
        return {p.relative_to(self.archive).as_posix()
                for p in (self.archive / 'documents').rglob('*') if p.is_file()}

    def test_flat_at_root_is_eligible_and_planned(self) -> None:
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        before = self._snapshot()

        result = self._run()

        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(result.data['planned'], 1)
        self.assertEqual(result.data['moved'], 0)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(f'documents/thing_{SID_A}.pdf -> documents/census/thing_{SID_A}.pdf', text)
        self.assertEqual(self._snapshot(), before, 'dry-run must not touch the filesystem')
        self.assertEqual(read_record(self.archive / 'sources' / 'census' / f'thing_{SID_A}.md')
                          ['meta']['files'][0]['file'], f'documents/thing_{SID_A}.pdf',
                          'dry-run must not touch the record either')

    def test_already_in_type_folder_is_eligible(self) -> None:
        """One level down, matching the record's OWN source_type folder, is
        still "where fha process put it" - eligible, not human-organized."""
        _write_file(self.archive, f'documents/census/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/census/thing_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.data['no_op'], 1)
        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.data['excluded_human'], 0)

    def test_nested_two_levels_is_excluded_as_human_organized(self) -> None:
        _write_file(self.archive, f'documents/letters/1890s/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'letter',
                       [f'documents/letters/1890s/thing_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.data['excluded_human'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('already organized by hand', text)
        self.assertIn(f'documents/letters/1890s/thing_{SID_A}.pdf', text)

    def test_one_level_in_a_differently_named_folder_is_excluded(self) -> None:
        """One level down, but NOT the type folder - a human named it something
        else on purpose, so it is excluded exactly like a deeper nesting."""
        _write_file(self.archive, f'documents/my-own-box/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'letter', [f'documents/my-own-box/thing_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.data['excluded_human'], 1)

    def test_group_threshold_gives_a_busy_source_its_own_subfolder(self) -> None:
        # Each file needs its OWN machine-shaped basename (#188 P1 audit: a
        # `copy:` value distinguishes them) - four files all wearing the
        # bare `thing_{sid}` primary name never happens for one real
        # record, and the eligibility check would (rightly) treat any that
        # don't match as hand-renamed.
        copies = [f'p{i}' for i in range(4)]
        aliases = [f'documents/thing-{c}_{SID_A}.pdf' for c in copies]
        for a in aliases:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_A, 'census', aliases, copies=copies)

        result = self._run(group_threshold=3)

        self.assertEqual(result.data['planned'], 4)
        text = ' '.join(m.text for m in result.messages)
        # The new folder takes the one lowercase id form (SPEC §10); the file an
        # older tool named `_S-…` keeps its own name.
        self.assertIn(f'documents/census/thing_{SID_A.lower()}/thing-{copies[0]}_{SID_A}.pdf', text)

    def test_group_threshold_not_reached_stays_in_shared_type_folder(self) -> None:
        copies = [f'p{i}' for i in range(3)]
        aliases = [f'documents/thing-{c}_{SID_A}.pdf' for c in copies]
        for a in aliases:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_A, 'census', aliases, copies=copies)

        result = self._run(group_threshold=4)

        text = ' '.join(m.text for m in result.messages)
        self.assertIn(f'documents/census/thing-{copies[0]}_{SID_A}.pdf', text)
        self.assertNotIn(f'documents/census/thing_{SID_A}/', text)

    def test_a_file_two_records_list_is_shared_and_stays(self) -> None:
        """SPEC §12.1 (#569): a file several records list (one DNA inventory
        for several kits) belongs to none of them alone. It stays where it
        is, said once, and it is not a problem for either record."""
        shared = f'documents/thing_{SID_A}.pdf'
        _write_file(self.archive, shared)
        _write_record(self.archive, SID_A, 'census', [shared], slug='thing')
        _write_record(self.archive, SID_B, 'letter', [shared], slug='thing-dup')

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.data['problems'], 0)
        self.assertEqual(result.exit_code, EXIT_CLEAN)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('more than one source record', text)
        self.assertEqual(text.count(f'Left in place: {shared}'), 1)

    def test_destination_collision_refuses_that_file_not_overwrite(self) -> None:
        """Adversarial: something unrelated already sits at the computed
        destination path - refuse that one move, do not silently clobber it
        or merge into it."""
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        # An unrelated file already occupying the exact destination path.
        blocker = _write_file(self.archive, f'documents/census/thing_{SID_A}.pdf', b'unrelated')

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertGreaterEqual(result.data['problems'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('already', text)
        self.assertEqual(blocker.read_bytes(), b'unrelated')

    def test_filename_sid_drift_is_refused_not_moved(self) -> None:
        """Adversarial: the files: entry resolves to a real file, but that
        file's OWN name carries a DIFFERENT (or no) source id - inventory
        drift, not a plain reorganize candidate (mirrors process_refile's
        own identity-drift guard)."""
        # This file's name carries SID_B, but SID_A's record lists it.
        _write_file(self.archive, f'documents/thing_{SID_B}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_B}.pdf'])

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertGreaterEqual(result.data['problems'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('inventory drift', text)

    def test_missing_on_disk_is_reported_not_moved(self) -> None:
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertGreaterEqual(result.data['problems'], 1)

    def test_missing_fixture_status_entry_is_skipped_silently(self) -> None:
        rec = _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        text = rec.read_text(encoding='utf-8').replace(
            '    is_primary: true\n', '    is_primary: true\n    status: missing-fixture\n')
        rec.write_text(text, encoding='utf-8')

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.data['problems'], 0)

    def test_empty_archive_reports_nothing_to_do(self) -> None:
        result = self._run()

        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(result.data['planned'], 0)
        self.assertIn('Nothing to reorganize', ' '.join(m.text for m in result.messages))

    def test_limit_caps_files_planned_this_run(self) -> None:
        for sid in (SID_A, SID_B, SID_C):
            _write_file(self.archive, f'documents/thing_{sid}.pdf')
            _write_record(self.archive, sid, 'census', [f'documents/thing_{sid}.pdf'], slug='thing')

        result = self._run(limit=1)

        self.assertEqual(result.data['planned'], 1)

    def test_working_copy_is_a_clean_noop(self) -> None:
        (self.archive / 'WORKING_COPY').write_text('', encoding='utf-8')
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(result.data['status'], 'working-copy')
        self.assertEqual(result.data['planned'], 0)

    def test_unreachable_documents_root_warns_and_plans_nothing(self) -> None:
        import shutil
        shutil.rmtree(self.archive / 'documents')

        result = self._run()

        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        self.assertIn('not reachable', ' '.join(m.text for m in result.messages))

    def test_missing_sources_dir_refuses_not_false_success(self) -> None:
        """P2 audit finding (PR #188): a MISSING sources/ folder used to
        fall all the way through to "nothing to reorganize - already
        tidy" (exit 0), because `walk_files`/`_iter_source_records` both
        silently yield nothing for a root that will not even list. Must
        refuse plainly instead, mirroring the documents-root check above."""
        import shutil
        shutil.rmtree(self.archive / 'sources')

        result = self._run()

        self.assertNotEqual(result.exit_code, EXIT_CLEAN)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('sources', text.lower())
        self.assertNotIn('Nothing to reorganize', text)

    def test_unparseable_record_refuses_the_whole_survey(self) -> None:
        """P1 audit finding (PR #188, third pass): a record with malformed
        frontmatter/Claims YAML used to be warned about and SKIPPED,
        letting the survey continue planning moves for every OTHER
        record - but that means the malformed record's OWN files:
        ownership claims never enter `canonical_owners`, so the duplicate-
        ownership guard is working from an incomplete picture. Fix: fail
        the WHOLE survey closed - a perfectly clean, unrelated record's
        move must not be planned either while ANY record in the archive
        cannot be parsed."""
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        # A second, unrelated record with malformed frontmatter (an
        # unterminated quote breaks the YAML block) - same shape
        # `reconcile.py`'s own malformed-record tests use.
        rec_b = _write_record(self.archive, SID_B, 'letter',
                               [f'documents/other_{SID_B}.pdf'], slug='other')
        text_b = rec_b.read_text(encoding='utf-8').replace(
            f'title: Title for {SID_B}', 'title: "unterminated')
        rec_b.write_text(text_b, encoding='utf-8')

        result = self._run()

        # Fail closed: NOTHING is planned, including for the clean record.
        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(rec_b.name, text)
        self.assertNotIn(f'documents/thing_{SID_A}.pdf ->', text,
                          "the clean record's move must not sneak through either")

    def test_unparseable_record_blocks_a_different_records_move_of_a_shared_file(self) -> None:
        """The literal failure mode the audit finding names: a malformed
        record and a DIFFERENT, parseable record both (in reality) list
        the SAME physical file. Before this fix, skipping the malformed
        record silently dropped its ownership claim from
        `canonical_owners`, so the parseable record's move went ahead as
        if there were no conflict at all - leaving the malformed record's
        own `files:` entry pointing at a file that had just moved out from
        under it. Now: fail closed, the shared file is never touched."""
        shared = f'documents/thing_{SID_A}.pdf'
        asset = _write_file(self.archive, shared)
        _write_record(self.archive, SID_A, 'census', [shared], slug='thing')
        rec_b = _write_record(self.archive, SID_B, 'letter', [shared], slug='thing-dup')
        text_b = rec_b.read_text(encoding='utf-8').replace(
            f'title: Title for {SID_B}', 'title: "unterminated')
        rec_b.write_text(text_b, encoding='utf-8')

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        self.assertTrue(asset.exists(), 'the shared file must never have been moved')

    def test_malformed_files_mapping_refuses_the_whole_survey(self) -> None:
        """Codex review round 5 (PR #188, P1): syntactically valid YAML
        where `files:` is a MAPPING (not a list) used to reach the
        ownership-building loop and have every "entry" (really a dict key)
        silently skipped one at a time by the existing `if not
        isinstance(entry, dict): continue` guards, rather than refusing
        the whole record the way an outright-unparseable record already
        does. This record's own (mis-shaped) ownership claim over
        `documents/other_{SID_B}.pdf` must still block the whole survey
        closed - a perfectly clean, unrelated record's move must not be
        planned either while this record's files: cannot be trusted."""
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        rec_b_dir = self.archive / 'sources' / 'letter'
        rec_b_dir.mkdir(parents=True, exist_ok=True)
        rec_b = rec_b_dir / f'other_{SID_B}.md'
        rec_b.write_text(
            '---\n'
            f'id: {SID_B}\n'
            f'title: Title for {SID_B}\n'
            'source_type: letter\n'
            'files:\n'
            f'  documents/other_{SID_B}.pdf: primary\n'  # a MAPPING, not a list
            '---\n\n## Claims\n```yaml\n[]\n```\n',
            encoding='utf-8')

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(rec_b.name, text)
        self.assertNotIn(f'documents/thing_{SID_A}.pdf ->', text,
                          "the clean record's move must not sneak through either")

    def test_malformed_files_scalar_list_blocks_a_different_records_move_of_a_shared_file(
        self,
    ) -> None:
        """The literal hazard the finding names, reproduced with the OTHER
        malformed shape: a `files:` LIST whose members are bare SCALARS,
        not `{file: ...}` mappings. Before this fix, each scalar entry was
        silently skipped one at a time rather than refusing the record, so
        this record's own ownership claim over the SHARED physical file
        never entered `canonical_owners` - letting the other, well-formed
        record's move of that same file go ahead unrefused, and stranding
        this record's own reference at the file's now-stale old path. Now:
        fail closed, the shared file is never touched."""
        shared = f'documents/thing_{SID_A}.pdf'
        asset = _write_file(self.archive, shared)
        _write_record(self.archive, SID_A, 'census', [shared], slug='thing')
        rec_b_dir = self.archive / 'sources' / 'letter'
        rec_b_dir.mkdir(parents=True, exist_ok=True)
        rec_b = rec_b_dir / f'thing-dup_{SID_B}.md'
        rec_b.write_text(
            '---\n'
            f'id: {SID_B}\n'
            f'title: Title for {SID_B}\n'
            'source_type: letter\n'
            'files:\n'
            f'  - {shared}\n'  # a bare scalar, not a {file: ...} mapping
            '---\n\n## Claims\n```yaml\n[]\n```\n',
            encoding='utf-8')

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(rec_b.name, text)
        self.assertTrue(asset.exists(), 'the shared file must never have been moved')

    def test_invalid_source_type_refuses_the_whole_record(self) -> None:
        """P1 audit finding (PR #188): a hand-edited record's source_type
        must be validated against `_lib.SOURCE_TYPES` before it is trusted
        as a path component - refuse planning ANY move for the record
        rather than building a destination from an unknown value."""
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        rec = _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        text = rec.read_text(encoding='utf-8').replace(
            'source_type: census', 'source_type: not-a-real-type')
        rec.write_text(text, encoding='utf-8')

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertGreaterEqual(result.data['problems'], 1)
        msg = ' '.join(m.text for m in result.messages)
        self.assertIn('not-a-real-type', msg)

    def test_malicious_source_type_cannot_escape_documents_root(self) -> None:
        """Adversarial (P1 audit finding, PR #188): a source_type crafted
        to read as a path-traversal segment must never compute a
        destination outside the documents root - the file must stay
        exactly where it was, nothing outside documents/ must appear."""
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        rec = _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        text = rec.read_text(encoding='utf-8').replace(
            'source_type: census', 'source_type: ../../escaped')
        rec.write_text(text, encoding='utf-8')

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertGreaterEqual(result.data['problems'], 1)
        self.assertTrue(asset.exists())
        self.assertFalse((self.archive.parent / 'escaped').exists())

    def test_frontmatter_id_filename_mismatch_refuses_the_record(self) -> None:
        """P1 audit finding (PR #188): the S-id used to plan a record's
        moves must not be trusted from the record's FILENAME alone - a
        record whose frontmatter `id:` disagrees (a real, lint-flagged
        E003 drift) must be refused, never silently treated as whichever
        identity the filename happens to imply (mirrors `site.py`'s
        `_origin_frontmatter_id_mismatches`, #117 audit)."""
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        rec = _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        text = rec.read_text(encoding='utf-8').replace(f'id: {SID_A}', f'id: {SID_B}')
        rec.write_text(text, encoding='utf-8')

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertGreaterEqual(result.data['problems'], 1)
        msg = ' '.join(m.text for m in result.messages)
        self.assertIn('E003', msg)

    def test_flat_file_renamed_after_filing_still_moves(self) -> None:
        """#569: a record renamed after filing leaves its file's name no
        longer matching what `fha process` would produce today. A file
        loose at the top, or directly in a type folder, is never hand
        organization, so it still moves."""
        _write_file(self.archive, f'documents/my-own-name_{SID_A}.pdf')
        _write_file(self.archive, f'documents/census/older-title-b_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census',
                       [f'documents/my-own-name_{SID_A}.pdf',
                        f'documents/census/older-title-b_{SID_A}.pdf'], slug='thing')

        result = self._run()

        self.assertEqual(result.data['planned'], 2)
        self.assertEqual(result.data['excluded_human'], 0)
        text = ' '.join(m.text for m in result.messages)
        folder = f'documents/census/thing_{SID_A.lower()}'
        self.assertIn(f'-> {folder}/my-own-name_{SID_A}.pdf', text)
        self.assertIn(f'-> {folder}/older-title-b_{SID_A}.pdf', text)

    def test_single_flat_file_in_its_own_type_folder_stays_whatever_its_name(self) -> None:
        _write_file(self.archive, f'documents/census/older-title_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census',
                       [f'documents/census/older-title_{SID_A}.pdf'], slug='thing')

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.data['no_op'], 1)
        self.assertEqual(result.data['excluded_human'], 0)

    def test_default_threshold_gives_two_files_their_own_folder(self) -> None:
        """SPEC §12.1: a source with more than one documents-root file has
        its own folder - two files are enough by default."""
        aliases = [f'documents/census/thing_{SID_A}.pdf', f'documents/census/thing-back_{SID_A}.pdf']
        for a in aliases:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_A, 'census', aliases)

        result = self._run()

        self.assertEqual(result.data['planned'], 2)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(f'-> documents/census/thing_{SID_A.lower()}/thing-back_{SID_A}.pdf', text)

    def test_retyped_record_files_move_to_the_new_type_folder(self) -> None:
        """#569: when a record's source_type changes, its files stay in the
        old type's folder. A flat file there carrying the record's s-id is
        drift, not hand organization: it moves to the record's current
        type folder (or its source folder there)."""
        _write_file(self.archive, f'documents/census/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'letter', [f'documents/census/thing_{SID_A}.pdf'])
        both = [f'documents/census/other_{SID_B}.pdf', f'documents/other-back_{SID_B}.pdf']
        for a in both:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_B, 'military-record', both, slug='other')

        result = self._run()

        self.assertEqual(result.data['planned'], 3)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(f'documents/census/thing_{SID_A}.pdf -> documents/letter/thing_{SID_A}.pdf', text)
        self.assertIn(f'-> documents/military-record/other_{SID_B.lower()}/other_{SID_B}.pdf', text)

    def test_interview_files_go_to_documents_interviews(self) -> None:
        """SPEC §12.1: the documents side of an interview is `interviews/`,
        even though the record stays in `sources/interview/`. An older tool's
        `documents/interview/` counts as a type folder too."""
        _write_file(self.archive, f'documents/interview/talk_{SID_A}.txt')
        _write_record(self.archive, SID_A, 'interview', [f'documents/interview/talk_{SID_A}.txt'],
                       slug='talk')

        result = self._run()

        self.assertEqual(result.data['planned'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(f'-> documents/interviews/talk_{SID_A}.txt', text)

    def test_interview_session_folder_is_reused(self) -> None:
        session = f'documents/interviews/margaret-hartley-1987-06-14/talk_{SID_A}.m4a'
        _write_file(self.archive, session)
        _write_file(self.archive, f'documents/interviews/talk-transcript_{SID_A}.txt')
        _write_record(self.archive, SID_A, 'interview',
                       [session, f'documents/interviews/talk-transcript_{SID_A}.txt'], slug='talk')

        result = self._run()

        self.assertEqual(result.data['planned'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('-> documents/interviews/margaret-hartley-1987-06-14/'
                      f'talk-transcript_{SID_A}.txt', text)

    def test_existing_source_folder_is_reused_after_a_rename(self) -> None:
        """A source folder made before the record was renamed keeps serving:
        the flat file joins it rather than starting a second folder."""
        old = f'documents/census/old-title_{SID_A.lower()}/old-title_{SID_A}.pdf'
        _write_file(self.archive, old)
        _write_file(self.archive, f'documents/thing-b_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [old, f'documents/thing-b_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.data['planned'], 1)
        self.assertEqual(result.data['excluded_human'], 0)
        self.assertEqual(result.data['no_op'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(f'-> documents/census/old-title_{SID_A.lower()}/thing-b_{SID_A}.pdf', text)

    def test_retype_after_the_source_folder_exists_moves_the_folder_files(self) -> None:
        """Review finding (PR #571): a two-page booklet already in its own
        folder under `letter/` is retyped to military-record. Its pages must
        follow it to the new type's folder, not stay behind as "organized by
        hand" while page 3 starts a second folder for the same record."""
        old_dir = f'documents/letter/booklet_{SID_A.lower()}'
        pages = [f'{old_dir}/booklet-p1_{SID_A}.jpg', f'{old_dir}/booklet-p2_{SID_A}.jpg']
        for p in pages:
            _write_file(self.archive, p)
        _write_record(self.archive, SID_A, 'military-record', pages, slug='booklet')

        result = self._run()

        self.assertEqual(result.data['planned'], 2)
        self.assertEqual(result.data['excluded_human'], 0)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(f'-> documents/military-record/booklet_{SID_A.lower()}/booklet-p1_{SID_A}.jpg',
                      text)

    def test_files_already_in_their_source_folder_are_not_called_hand_organized(self) -> None:
        """Review finding (PR #571): a re-run after a tidy-up must not print
        "already organized by hand" for every file the tool itself filed."""
        folder = f'documents/census/thing_{SID_A.lower()}'
        both = [f'{folder}/thing_{SID_A}.pdf', f'{folder}/thing-b_{SID_A}.pdf']
        for a in both:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_A, 'census', both)

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertEqual(result.data['excluded_human'], 0)
        self.assertEqual(result.data['no_op'], 2)
        text = ' '.join(m.text for m in result.messages)
        self.assertNotIn('organized by hand', text)

    def test_interview_folder_holding_other_records_files_is_not_reused(self) -> None:
        """Review finding (PR #571): a folder he keeps under interviews/ for
        everyone's transcripts is not grandma's session folder; her recording
        must not be moved in beside Uncle Joe's transcript."""
        shared_dir = 'documents/interviews/transcripts'
        _write_file(self.archive, f'{shared_dir}/grandma-transcript_{SID_A}.md')
        _write_file(self.archive, f'documents/interview/grandma_{SID_A}.mp3')
        _write_record(self.archive, SID_A, 'interview',
                       [f'{shared_dir}/grandma-transcript_{SID_A}.md',
                        f'documents/interview/grandma_{SID_A}.mp3'], slug='grandma')
        _write_file(self.archive, f'{shared_dir}/joe-transcript_{SID_B}.md')
        _write_record(self.archive, SID_B, 'interview',
                       [f'{shared_dir}/joe-transcript_{SID_B}.md'], slug='joe')

        result = self._run()

        text = ' '.join(m.text for m in result.messages)
        self.assertNotIn(f'-> {shared_dir}/grandma_{SID_A}.mp3', text)
        self.assertIn(f'-> documents/interviews/grandma_{SID_A.lower()}/grandma_{SID_A}.mp3', text)

    def test_missing_file_already_in_place_is_reported_not_called_tidy(self) -> None:
        """Codex P2 (PR #571): a file listed exactly where it belongs but gone
        from the drive must be reported, not counted as already tidy."""
        _write_record(self.archive, SID_A, 'census', [f'documents/census/thing_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.data['no_op'], 0)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('not on disk', text)
        self.assertNotEqual(result.exit_code, EXIT_CLEAN)

    def test_dna_record_moves_its_own_files_and_leaves_the_rest(self) -> None:
        """#569: a DNA kit that also lists the inventory every kit shares and
        a per-person transcript whose name carries no s-id used to be refused
        whole. Now only those two files stay; the kit's own files group."""
        inventory = 'documents/dna/dna-inventory.csv'
        transcript = 'documents/dna/margaret-hartley-notes.txt'
        _write_file(self.archive, inventory)
        _write_file(self.archive, transcript)
        own = [f'documents/dna/kit_{SID_A}.csv', f'documents/dna/kit-matches_{SID_A}.csv']
        for a in own:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_A, 'dna', own + [inventory, transcript], slug='kit')
        _write_file(self.archive, f'documents/dna/kit2_{SID_B}.csv')
        _write_record(self.archive, SID_B, 'dna',
                       [f'documents/dna/kit2_{SID_B}.csv', inventory], slug='kit2')

        result = self._run()

        self.assertEqual(result.data['planned'], 2)
        self.assertEqual(result.data['problems'], 0)
        self.assertEqual(result.exit_code, EXIT_CLEAN)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(f'-> documents/dna/kit_{SID_A.lower()}/kit-matches_{SID_A}.csv', text)
        self.assertIn(f'Left in place: {transcript}', text)
        self.assertIn(f'Left in place: {inventory} is listed by more than one', text)

    def test_hand_made_subfolder_file_of_a_multi_file_source_is_kept(self) -> None:
        nested = f'documents/census/1880 Ohio/thing_{SID_A}.pdf'
        _write_file(self.archive, nested)
        _write_file(self.archive, f'documents/thing-b_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [nested, f'documents/thing-b_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.data['planned'], 1)
        self.assertEqual(result.data['excluded_human'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(f'-> documents/census/thing_{SID_A.lower()}/thing-b_{SID_A}.pdf', text)
        self.assertNotIn(f'{nested} ->', text)

    def test_same_name_already_in_the_source_folder_is_skipped_not_overwritten(self) -> None:
        """#569's real clash: two different images with the same file name,
        one flat and one already in the folder. The flat one is skipped and
        named; the record's other file still moves."""
        blocker = _write_file(self.archive, f'documents/census/thing_{SID_A.lower()}/thing_{SID_A}.pdf',
                              b'the other image')
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf', b'flat image')
        _write_file(self.archive, f'documents/thing-b_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census',
                       [f'documents/thing_{SID_A}.pdf', f'documents/thing-b_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.data['planned'], 1)
        self.assertEqual(result.data['problems'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('already there', text)
        self.assertIn(f'documents/thing-b_{SID_A}.pdf ->', text)
        self.assertEqual(blocker.read_bytes(), b'the other image')

    def test_bundle_attachment_original_filename_still_makes_it_eligible(self) -> None:
        """A bundle-dissolved attachment is machine-named off ITS OWN
        original filename (`process_bundle`'s per-asset `base =
        _slugify(asset.stem)`, stored back as `original_filename` since
        #59), not the record's shared slug - the eligibility check must
        accept THAT convention too, not just the lone-file one, or a real
        archived bundle attachment would be wrongly excluded as
        "hand-renamed" (P1 audit finding, PR #188)."""
        _write_file(self.archive, f'documents/scan0007_{SID_A}.pdf')
        rec = _write_record(self.archive, SID_A, 'census',
                             [f'documents/scan0007_{SID_A}.pdf'], slug='wedding-portrait')
        text = rec.read_text(encoding='utf-8').replace(
            '    is_primary: true\n', '    is_primary: true\n    original_filename: scan0007.pdf\n')
        rec.write_text(text, encoding='utf-8')

        result = self._run()

        self.assertEqual(result.data['planned'], 1)
        self.assertEqual(result.data['excluded_human'], 0)

    def test_two_aliases_resolving_to_the_same_file_in_one_record_refuses_both(self) -> None:
        """Adversarial (P1 audit finding, PR #188 second pass): the SAME
        record lists the SAME physical file twice under two lexically
        different aliases (a redundant './' segment) - canonicalization
        must catch this as duplicate ownership too, not just the
        cross-record case above, or applying the plan would move the
        shared file for one alias while leaving the other pointing at a
        now-missing original."""
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census',
                       [f'documents/thing_{SID_A}.pdf', f'documents/./thing_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.data['planned'], 0)
        self.assertGreaterEqual(result.data['problems'], 1)

    def test_limit_skips_an_oversized_record_but_still_plans_a_smaller_one(self) -> None:
        """P2 audit finding (PR #188, third pass): the trimming loop used to
        `break` the instant ONE record did not fit under --limit, stopping
        the scan entirely instead of skipping that record and checking
        whether a LATER, smaller record would fit. Concrete failure this
        reproduces: a three-file record first, a one-file record second,
        --limit 1 - the old code broke on the first (3 > 1) and planned
        NOTHING, even though the second record (1 file) fits the cap
        exactly. The whole record is still skipped (never split) - only
        the "stop scanning entirely" part was the bug."""
        aliases = [f'documents/thing-{c}_{SID_A}.pdf' for c in ('a', 'b', 'c')]
        for a in aliases:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_A, 'census', aliases, copies=['a', 'b', 'c'])
        _write_file(self.archive, f'documents/other_{SID_B}.pdf')
        _write_record(self.archive, SID_B, 'letter', [f'documents/other_{SID_B}.pdf'], slug='other')

        result = self._run(limit=1)

        # The 3-file record (first in record order, 'census' < 'letters')
        # is skipped whole - it would cross the cap on its own - but the
        # scan continues past it and the 1-file record that follows still
        # fits and IS planned.
        self.assertEqual(result.data['planned'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn(f'documents/other_{SID_B}.pdf', text)
        self.assertNotIn(f'documents/thing-a_{SID_A}.pdf', text)
        self.assertIn('--limit 1', text)

    def test_limit_too_small_for_every_record_plans_nothing(self) -> None:
        """The genuinely-nothing-fits case must still come back empty and
        say so by name - continuing past an oversized record must not
        paper over a --limit that is too small for every remaining record
        too (distinct from the case above, where a LATER record fits)."""
        aliases = [f'documents/thing-{c}_{SID_A}.pdf' for c in ('a', 'b', 'c')]
        for a in aliases:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_A, 'census', aliases, copies=['a', 'b', 'c'])
        other_aliases = [f'documents/other-{c}_{SID_B}.pdf' for c in ('a', 'b')]
        for a in other_aliases:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_B, 'letter', other_aliases, slug='other', copies=['a', 'b'])

        result = self._run(limit=1)

        self.assertEqual(result.data['planned'], 0)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('smaller than the smallest remaining', text)

    def test_limit_includes_multiple_records_when_they_fit_together(self) -> None:
        """The hard-cap fix must not become OVER-conservative: several
        whole records that together still fit under --limit are all
        planned, not just the first one."""
        aliases = [f'documents/thing-{c}_{SID_A}.pdf' for c in ('a', 'b')]
        for a in aliases:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_A, 'census', aliases, copies=['a', 'b'])
        _write_file(self.archive, f'documents/other_{SID_B}.pdf')
        _write_record(self.archive, SID_B, 'letter', [f'documents/other_{SID_B}.pdf'], slug='other')

        result = self._run(limit=3)

        self.assertEqual(result.data['planned'], 3)


class ReorganizeApplyTests(unittest.TestCase):
    """Atomic apply, rollback-on-failure, and batch-boundary re-verification."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.archive = _make_archive(self.tmp)
        self.config = load_fha_yaml(self.archive)
        self._orig_move_file = reorganize._move_file
        self._orig_write_text_exact = reorganize.write_text_exact_atomic
        self._orig_run_reconcile = reconcile.run_reconcile

    def tearDown(self) -> None:
        reorganize._move_file = self._orig_move_file
        reorganize.write_text_exact_atomic = self._orig_write_text_exact
        reconcile.run_reconcile = self._orig_run_reconcile
        self._tmp.cleanup()

    def _run(self, **kw):
        kw.setdefault('apply', True)
        kw.setdefault('assume_yes', True)
        return reorganize.run_reorganize(self.archive, self.config, **kw)

    def test_apply_moves_file_and_updates_record_atomically(self) -> None:
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf', b'hello')
        record = _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        result = self._run()

        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(result.data['moved'], 1)
        self.assertFalse(asset.exists())
        new_asset = self.archive / 'documents' / 'census' / f'thing_{SID_A}.pdf'
        self.assertTrue(new_asset.exists())
        self.assertEqual(new_asset.read_bytes(), b'hello')
        meta = read_record(record)['meta']
        self.assertEqual(meta['files'][0]['file'], f'documents/census/thing_{SID_A}.pdf')
        # P2 audit finding (PR #188, third pass): `Result.changed` is this
        # codebase's established "what did this operation create/write/
        # rename/embed into" contract (see e.g. `confirm.py`'s dismiss-pair
        # rename, `source.py extract`'s asset+record pair) - a headless
        # caller reading `as_dict()` must be able to see the MOVED DOCUMENT
        # itself, not just the rewritten record.
        changed = [str(p) for p in result.changed]
        self.assertIn(str(record), changed)
        self.assertIn(str(new_asset), changed)

    def test_apply_reports_every_moved_document_in_result_changed(self) -> None:
        """The multi-file case: every document a record moves must show up
        in `Result.changed`, not just the record it belongs to."""
        a1 = _write_file(self.archive, f'documents/thing_{SID_A}.pdf', b'aaa')
        a2 = _write_file(self.archive, f'documents/thing-b_{SID_A}.pdf', b'bbb')
        record = _write_record(
            self.archive, SID_A, 'census',
            [f'documents/thing_{SID_A}.pdf', f'documents/thing-b_{SID_A}.pdf'],
            copies=[None, 'b'])

        result = self._run()

        self.assertEqual(result.data['moved'], 2)
        folder = self.archive / 'documents' / 'census' / f'thing_{SID_A.lower()}'
        new_a1 = folder / f'thing_{SID_A}.pdf'
        new_a2 = folder / f'thing-b_{SID_A}.pdf'
        self.assertTrue(new_a1.exists())
        self.assertTrue(new_a2.exists())
        changed = [str(p) for p in result.changed]
        self.assertIn(str(record), changed)
        self.assertIn(str(new_a1), changed)
        self.assertIn(str(new_a2), changed)

    def test_apply_is_a_noop_without_apply_flag(self) -> None:
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        result = reorganize.run_reorganize(self.archive, self.config, apply=False)

        self.assertEqual(result.data['moved'], 0)
        self.assertTrue(asset.exists())

    def test_dry_run_overrides_apply_true(self) -> None:
        """The CLI layer's own dry-run-wins rule, exercised at the engine
        boundary too: `apply=True` alone is what the CLI passes only when
        --dry-run was NOT given (see `_cmd_reorganize`)."""
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        rc, out, err = self._cli(['--apply', '--dry-run', '--yes'])

        self.assertTrue(asset.exists())
        self.assertIn('dry-run', out)

    def test_oversized_record_is_skipped_never_exceeding_the_batch_size_bound(self) -> None:
        """P2 audit finding (Codex review round 5, PR #188): a single
        source record that owns MORE eligible files than --batch-size used
        to be put into one batch anyway - silently exceeding the bound
        --batch-size's own CLI help text and TOOLING §9a both promise
        ("files per batch"), and delaying the post-batch fha reconcile
        safety re-check until more files than the requested bound had
        already moved. A record's files always move together (never split
        across batches - `_chunk_records`'s own per-record atomicity), so
        the fix is to skip the oversized record entirely rather than
        exceed the bound: this 4-file record must not move at all under
        --batch-size 2, while a separate, smaller record that fits still
        does."""
        aliases = [f'documents/thing-{c}_{SID_A}.pdf' for c in ('a', 'b', 'c', 'd')]
        for a in aliases:
            _write_file(self.archive, a)
        _write_record(self.archive, SID_A, 'census', aliases, slug='thing',
                       copies=['a', 'b', 'c', 'd'])
        _write_file(self.archive, f'documents/other_{SID_B}.pdf')
        _write_record(self.archive, SID_B, 'letter', [f'documents/other_{SID_B}.pdf'], slug='other')

        result = self._run(batch_size=2)

        self.assertEqual(result.data['moved'], 1, 'only the small, non-oversized record moves')
        for a in aliases:
            self.assertTrue((self.archive / a).exists(),
                             f'{a} must not have moved - its record exceeds --batch-size')
        type_dir = source_documents_type_folder('letter')
        new_small = self.archive / 'documents' / type_dir / f'other_{SID_B}.pdf'
        self.assertTrue(new_small.exists())
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('--batch-size 2', text)

    def _cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = reorganize._standalone_main(argv + ['--root', str(self.archive)])
        return rc, out.getvalue(), err.getvalue()

    def test_apply_one_record_refuses_when_destination_appeared_after_planning(self) -> None:
        """TOCTOU guard (P1 audit finding, PR #188): `_apply_one_record`
        must re-check the destination is still free immediately before
        each move, not just trust `_plan`'s one-time check - real time
        passes (the [y/N] prompt, earlier batches, `fha reconcile` shelling
        out between them) before a batch actually runs, and something else
        can create a file at the planned destination in that window. This
        must be refused - never silently clobbered by `Path.rename`."""
        src = _write_file(self.archive, f'documents/thing_{SID_A}.pdf', b'original')
        record = _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        dest = self.archive / 'documents' / 'census' / f'thing_{SID_A}.pdf'
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b'unrelated, appeared after planning')
        before_text = record.read_text(encoding='utf-8')

        pairs = [(f'documents/thing_{SID_A}.pdf', f'documents/census/thing_{SID_A}.pdf', src, dest)]
        ok, msg, unrecoverable = reorganize._apply_one_record(record, pairs)

        self.assertFalse(ok)
        self.assertFalse(unrecoverable)
        self.assertIn('rolled back', msg)
        self.assertTrue(src.exists())
        self.assertEqual(src.read_bytes(), b'original')
        self.assertEqual(dest.read_bytes(), b'unrelated, appeared after planning')
        self.assertEqual(record.read_text(encoding='utf-8'), before_text)

    def test_unrecoverable_rollback_failure_halts_the_whole_run(self) -> None:
        """P1 audit finding (PR #188): an UNRECOVERABLE rollback (the
        move-back itself fails too, leaving a record's files/text
        genuinely inconsistent) must stop the ENTIRE run right there - not
        be folded into an ordinary clean failure that lets the run keep
        changing OTHER records. Exit code 3 (the documented "left
        inconsistent" contract) must actually be reachable."""
        a1 = _write_file(self.archive, f'documents/thing-a_{SID_A}.pdf', b'aaa')
        a2 = _write_file(self.archive, f'documents/thing-a-b_{SID_A}.pdf', b'bbb')
        _write_record(
            self.archive, SID_A, 'census',
            [f'documents/thing-a_{SID_A}.pdf', f'documents/thing-a-b_{SID_A}.pdf'],
            slug='thing-a', copies=[None, 'b'])
        b1 = _write_file(self.archive, f'documents/thing-b_{SID_B}.pdf')
        _write_record(self.archive, SID_B, 'letter', [f'documents/thing-b_{SID_B}.pdf'], slug='thing-b')

        real_move = reorganize._move_file
        calls = {'n': 0}

        def flaky_move(src, dest):
            calls['n'] += 1
            if calls['n'] == 2:
                raise OSError('simulated failure moving the second file')
            if calls['n'] == 3:
                raise OSError('simulated failure UNDOING the first move too')
            return real_move(src, dest)

        reorganize._move_file = flaky_move

        result = self._run()

        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertTrue(result.data['halted'])
        # The undo itself failed, so a1 never made it home - it is
        # stranded at its half-moved destination instead. This is exactly
        # the "genuinely inconsistent" state the whole run must halt for.
        self.assertFalse(a1.exists())
        stranded = (self.archive / 'documents' / 'census' / f'thing-a_{SID_A.lower()}'
                    / f'thing-a_{SID_A}.pdf')
        self.assertTrue(stranded.exists())
        self.assertTrue(b1.exists(), 'the second record must never have been attempted')
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('INCONSISTENT', text)
        self.assertIn('fha doctor', text)
        self.assertIn('fha lint after reorganizing', text,
                       'the promised final lint pass must still run after a halt')

    def test_reindex_reminder_shown_after_unrecoverable_rollback_halt_with_prior_moves(
        self,
    ) -> None:
        """The SAME reminder (Codex review round 5, PR #188) must also
        reach the unrecoverable-rollback halt - a different code path,
        still inside one batch - when an EARLIER record in that batch
        already moved cleanly before a LATER record's rollback fails.
        Record order sorts SID_D's single-file record before SID_A's
        two-file record, so SID_D's file has already moved (and counts
        toward moved_total) by the time SID_A's second move fails and its
        own rollback also fails, halting the whole run."""
        c1 = _write_file(self.archive, f'documents/aaa-lead_{SID_D}.pdf')
        _write_record(self.archive, SID_D, 'census', [f'documents/aaa-lead_{SID_D}.pdf'],
                       slug='aaa-lead')
        a1 = _write_file(self.archive, f'documents/thing-a_{SID_A}.pdf', b'aaa')
        a2 = _write_file(self.archive, f'documents/thing-a-b_{SID_A}.pdf', b'bbb')
        _write_record(
            self.archive, SID_A, 'census',
            [f'documents/thing-a_{SID_A}.pdf', f'documents/thing-a-b_{SID_A}.pdf'],
            slug='thing-a', copies=[None, 'b'])

        real_move = reorganize._move_file
        calls = {'n': 0}

        def flaky_move(src, dest):
            calls['n'] += 1
            if calls['n'] == 3:
                raise OSError('simulated failure moving the second file')
            if calls['n'] == 4:
                raise OSError('simulated failure UNDOING the first move too')
            return real_move(src, dest)

        reorganize._move_file = flaky_move

        result = self._run()

        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertTrue(result.data['halted'])
        self.assertEqual(result.data['moved'], 1, "SID_D's own file moved cleanly before the halt")
        self.assertFalse(c1.exists())
        new_c1 = self.archive / 'documents' / 'census' / f'aaa-lead_{SID_D}.pdf'
        self.assertTrue(new_c1.exists())
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('fha index', text,
                       'moved_total is nonzero at this halt too - the reminder must still show')

    def test_final_lint_crash_preserves_the_apply_report(self) -> None:
        """P2 audit finding (Codex review round 5, PR #188): `_finish_apply`'s
        own promised final `fha lint` pass used to call `lint.run_lint`
        uncaught - if lint itself crashed (e.g. reading a record that
        turned unreadable partway through this very run) AFTER a batch had
        already moved real files, the exception escaped `_finish_apply`
        (and therefore `run_reorganize` and `_cmd_reorganize`) entirely, so
        the CLI showed only a generic top-level traceback and the
        accumulated moved-file report this run had already collected was
        lost. The crash must be caught and folded into the SAME
        accumulated Result instead."""
        _write_file(self.archive, f'documents/thing-a_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing-a_{SID_A}.pdf'], slug='thing-a')

        def crashing_lint(archive_root, fha_config, **kw):
            raise RuntimeError('simulated crash linting an unreadable record')

        with unittest.mock.patch.object(reorganize.lint, 'run_lint', crashing_lint):
            result = self._run()

        self.assertEqual(result.data['moved'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('crashed', text)
        self.assertIn(f'documents/thing-a_{SID_A}.pdf', text,
                       "the accumulated apply report (what moved) must survive a lint crash")

    def test_reconcile_baseline_crash_refuses_to_start(self) -> None:
        """Symmetric with the post-batch case above: a baseline `fha
        reconcile` crash (before any batch runs) must also be caught
        cleanly rather than escape as a raw traceback."""
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        def crashing_reconcile(archive_root, fha_config, **kw):
            raise RuntimeError('simulated crash establishing baseline')
        reconcile.run_reconcile = crashing_reconcile

        result = self._run()

        self.assertEqual(result.data['moved'], 0)
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('crashed', text)

    def test_rollback_on_mid_record_move_failure(self) -> None:
        """A record with two files where the SECOND move fails: the first
        one, already moved, must be moved straight back, and the record's
        text must never be touched - true per-record atomicity."""
        a1 = _write_file(self.archive, f'documents/thing_{SID_A}.pdf', b'aaa')
        a2 = _write_file(self.archive, f'documents/thing-b_{SID_A}.pdf', b'bbb')
        record = _write_record(
            self.archive, SID_A, 'census',
            [f'documents/thing_{SID_A}.pdf', f'documents/thing-b_{SID_A}.pdf'],
            copies=[None, 'b'])
        before_text = record.read_text(encoding='utf-8')

        real_move = reorganize._move_file
        calls = {'n': 0}

        def flaky_move(src, dest):
            calls['n'] += 1
            if calls['n'] == 2:
                raise OSError('simulated permission denied')
            return real_move(src, dest)

        reorganize._move_file = flaky_move

        result = self._run()

        self.assertEqual(result.data['moved'], 0)
        self.assertEqual(result.data['failed'], 1)
        self.assertTrue(a1.exists(), 'the first file must be moved back')
        self.assertTrue(a2.exists())
        self.assertEqual(record.read_text(encoding='utf-8'), before_text)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('rolled back', text)
        self.assertFalse((self.archive / 'documents' / 'census').exists(),
                         'a rolled-back record must not leave an empty type folder behind')

    def test_retype_removes_the_emptied_old_source_folder(self) -> None:
        """Review finding (PR #571): after a retype moves a booklet's pages
        out of `documents/letter/booklet_s-.../`, an empty folder named for
        the record must not stay behind looking as if the booklet was lost.
        A folder still holding something of his is kept."""
        old_dir = f'documents/letter/booklet_{SID_A.lower()}'
        pages = [f'{old_dir}/booklet-p1_{SID_A}.jpg', f'{old_dir}/booklet-p2_{SID_A}.jpg']
        for p in pages:
            _write_file(self.archive, p)
        _write_record(self.archive, SID_A, 'military-record', pages, slug='booklet')
        kept_dir = f'documents/letter/other_{SID_B.lower()}'
        kept = [f'{kept_dir}/other-p1_{SID_B}.jpg', f'{kept_dir}/other-p2_{SID_B}.jpg']
        for p in kept:
            _write_file(self.archive, p)
        _write_file(self.archive, f'{kept_dir}/my-notes.txt')
        _write_record(self.archive, SID_B, 'census', kept, slug='other')

        result = self._run()

        self.assertEqual(result.data['moved'], 4)
        self.assertFalse((self.archive / old_dir).exists(),
                         'the emptied old source folder must be removed')
        self.assertTrue((self.archive / kept_dir / 'my-notes.txt').exists())
        self.assertTrue((self.archive / f'documents/military-record/booklet_{SID_A.lower()}'
                         f'/booklet-p1_{SID_A}.jpg').exists())

    def test_rollback_on_record_write_failure(self) -> None:
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf', b'hello')
        record = _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        before_text = record.read_text(encoding='utf-8')

        real_write = reorganize.write_text_exact_atomic
        calls = {'n': 0}

        def flaky_write(path, text):
            calls['n'] += 1
            if calls['n'] == 1:
                raise OSError('simulated disk full')
            return real_write(path, text)

        reorganize.write_text_exact_atomic = flaky_write

        result = self._run()

        self.assertEqual(result.data['moved'], 0)
        self.assertEqual(result.data['failed'], 1)
        self.assertTrue(asset.exists(), 'the file must be moved back')
        self.assertFalse((self.archive / 'documents' / 'census' / f'thing_{SID_A}.pdf').exists())
        self.assertEqual(record.read_text(encoding='utf-8'), before_text)
        self.assertFalse((self.archive / 'documents' / 'census').exists(),
                          'a folder this run created is removed again on full rollback')

    def test_other_records_still_apply_after_one_record_fails(self) -> None:
        """A clean, contained per-record failure must not stop the rest of
        the SAME batch - only a reconcile regression halts forward progress."""
        a1 = _write_file(self.archive, f'documents/thing-a_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing-a_{SID_A}.pdf'], slug='thing-a')
        a2 = _write_file(self.archive, f'documents/thing-b_{SID_B}.pdf')
        _write_record(self.archive, SID_B, 'letter', [f'documents/thing-b_{SID_B}.pdf'], slug='thing-b')

        real_move = reorganize._move_file
        def failing_for_a(src, dest):
            if SID_A in src.name:
                raise OSError('simulated failure for A only')
            return real_move(src, dest)
        reorganize._move_file = failing_for_a

        result = self._run()

        self.assertEqual(result.data['moved'], 1)
        self.assertEqual(result.data['failed'], 1)
        self.assertTrue(a1.exists())
        self.assertFalse(a2.exists())
        # P2 audit finding (PR #188): the summary must count only records
        # that actually SUCCEEDED - `len(record_order)` used to include the
        # failed-and-rolled-back one too, overstating what happened.
        self.assertEqual(result.data['moved_records'], 1)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('Moved 1 file(s) across 1 record(s)', text)

    def _two_single_file_records(self):
        _write_file(self.archive, f'documents/thing-a_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing-a_{SID_A}.pdf'], slug='thing-a')
        a2 = _write_file(self.archive, f'documents/thing-b_{SID_B}.pdf')
        _write_record(self.archive, SID_B, 'letter', [f'documents/thing-b_{SID_B}.pdf'], slug='thing-b')
        return a2

    def test_full_reconcile_runs_once_before_and_once_after_not_per_batch(self) -> None:
        """#569: a full `fha reconcile` after every batch took minutes each on
        a 25,000-file archive. It now runs twice for the whole run, however
        many batches there are."""
        self._two_single_file_records()
        _write_file(self.archive, f'documents/thing-c_{SID_C}.pdf')
        _write_record(self.archive, SID_C, 'census', [f'documents/thing-c_{SID_C}.pdf'], slug='thing-c')
        calls = {'n': 0}

        def counting_reconcile(archive_root, fha_config, **kw):
            calls['n'] += 1
            return Result(data={})
        reconcile.run_reconcile = counting_reconcile

        result = self._run(batch_size=1)

        self.assertEqual(result.data['moved'], 3)
        self.assertEqual(calls['n'], 2)

    def test_final_reconcile_crash_is_reported_after_everything_moved(self) -> None:
        """A crash in the one closing `fha reconcile` must not lose the report
        of what moved: every batch already passed its own check, so it is a
        warning (exit 1), never exit 3."""
        self._two_single_file_records()
        calls = {'n': 0}

        def crashing_reconcile(archive_root, fha_config, **kw):
            calls['n'] += 1
            if calls['n'] == 1:
                return Result(data={})
            raise RuntimeError('simulated sqlite error reading the photo catalog')
        reconcile.run_reconcile = crashing_reconcile

        result = self._run(batch_size=1)

        self.assertFalse(result.data['halted'])
        self.assertEqual(result.data['moved'], 2)
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('crashed', text)
        self.assertIn('fha index', text)
        self.assertIn('fha lint after reorganizing', text)

    def test_final_reconcile_error_is_a_warning_not_exit_three(self) -> None:
        self._two_single_file_records()
        broken = Result(data={}, ok=False)
        broken.add('error', 'photos: the photo catalog is unreadable')
        calls = {'n': 0}

        def flaky_reconcile(archive_root, fha_config, **kw):
            calls['n'] += 1
            return Result(data={}) if calls['n'] == 1 else broken
        reconcile.run_reconcile = flaky_reconcile

        result = self._run(batch_size=1)

        self.assertEqual(result.data['moved'], 2)
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('could not run cleanly after the last batch', text)

    def test_final_reconcile_new_issues_are_reported(self) -> None:
        self._two_single_file_records()
        dirty = Result(data={})
        dirty.add('warning', 'a brand-new problem')
        calls = {'n': 0}

        def fake_reconcile(archive_root, fha_config, **kw):
            calls['n'] += 1
            return Result(data={}) if calls['n'] == 1 else dirty
        reconcile.run_reconcile = fake_reconcile

        result = self._run()

        self.assertEqual(result.data['moved'], 2)
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        self.assertIn('found 1 new issue(s) after reorganizing',
                      ' '.join(m.text for m in result.messages))

    def test_batch_check_halts_when_a_moved_file_is_not_on_disk(self) -> None:
        """The cheap check between batches: the records a batch touched are
        re-read and every files: entry looked up. A moved file that is not
        where its record now says halts the run before batch 2, with the
        reindex reminder and the closing lint pass."""
        a2 = self._two_single_file_records()
        real_move = reorganize._move_file

        def vanishing_move(src, dest):
            real_move(src, dest)
            if SID_A in dest.name:
                dest.unlink()   # something outside this run took it
        reorganize._move_file = vanishing_move

        result = self._run(batch_size=1)

        self.assertTrue(result.data['halted'])
        self.assertEqual(result.data['moved'], 1)
        self.assertTrue(a2.exists(), 'batch 2 must never have been attempted')
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('halting', text)
        self.assertIn(f'documents/census/thing-a_{SID_A}.pdf, which is not on disk', text)
        self.assertIn('fha index', text)
        self.assertIn('fha lint after reorganizing', text)

    def test_batch_check_ignores_an_entry_already_missing_before_the_batch(self) -> None:
        """An entry that was missing before the batch is not this run's doing
        and does not halt it."""
        _write_file(self.archive, f'documents/thing-a_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census',
                       [f'documents/thing-a_{SID_A}.pdf', 'photos/lost-photo.jpg'], slug='thing-a')

        result = self._run()

        self.assertFalse(result.data['halted'])
        self.assertEqual(result.data['moved'], 1)

    def test_preexisting_reconcile_issue_does_not_halt_or_get_fixed(self) -> None:
        """Adversarial: fha reconcile already has something to complain about
        BEFORE this run starts (pre-existing corruption elsewhere in the
        archive, unrelated to anything reorganize touches). The count must
        stay flat across every call in this fixture - reorganize must not
        treat that as a reason to halt, and must not try to fix it either
        (it never calls anything but reconcile's own --dry-run report)."""
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        stable = Result(data={})
        stable.add('warning', 'some unrelated pre-existing problem')

        def fake_reconcile(archive_root, fha_config, **kw):
            return stable
        reconcile.run_reconcile = fake_reconcile

        result = self._run()

        self.assertFalse(result.data['halted'])
        self.assertEqual(result.data['moved'], 1)

    def test_reconcile_error_before_first_batch_refuses_to_start(self) -> None:
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        broken = Result(data={}, ok=False)
        broken.add('error', 'photos: the photo catalog is unreadable')

        def fake_reconcile(archive_root, fha_config, **kw):
            return broken
        reconcile.run_reconcile = fake_reconcile

        result = self._run()

        self.assertEqual(result.data['moved'], 0)
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        # P2 audit finding (PR #188): the refusal used to point at reconcile's
        # "own messages" without ever rendering any of them, and named no
        # concrete next command - both must be present now.
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('the photo catalog is unreadable', text)
        self.assertIn('fha reconcile', text)


class ReorganizeCliTests(unittest.TestCase):
    """CLI-layer confirmation gate and the dry-run-is-default posture."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.archive = _make_archive(self.tmp)
        self._orig_prompt = reorganize._prompt
        self._orig_interactive = reorganize._stdin_is_interactive

    def tearDown(self) -> None:
        reorganize._prompt = self._orig_prompt
        reorganize._stdin_is_interactive = self._orig_interactive
        self._tmp.cleanup()

    def _cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = reorganize._standalone_main(argv + ['--root', str(self.archive)])
        return rc, out.getvalue(), err.getvalue()

    def test_no_flags_previews_only(self) -> None:
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        rc, out, err = self._cli([])

        self.assertEqual(rc, EXIT_CLEAN)
        self.assertIn('dry-run', out)
        self.assertTrue(asset.exists())

    def test_apply_refuses_without_yes_when_noninteractive(self) -> None:
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        reorganize._stdin_is_interactive = lambda: False

        rc, out, err = self._cli(['--apply'])

        self.assertEqual(rc, EXIT_FAILURE)
        self.assertIn('--yes', err)

    def test_apply_prompts_and_honors_no_answer(self) -> None:
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])
        reorganize._stdin_is_interactive = lambda: True
        reorganize._prompt = lambda msg: 'n'

        rc, out, err = self._cli(['--apply'])

        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue(asset.exists())
        self.assertIn('Not reorganized', out)

    def test_apply_with_yes_applies_without_prompting(self) -> None:
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        rc, out, err = self._cli(['--apply', '--yes'])

        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse(asset.exists())
        self.assertTrue((self.archive / 'documents' / 'census' / f'thing_{SID_A}.pdf').exists())

    def test_negative_limit_is_rejected_at_the_cli(self) -> None:
        """P2 audit finding (PR #188, second pass): a mistyped `--limit -1`
        used to exit cleanly and claim "every eligible document is already
        tidy" - the trimming loop's own boundary check made a negative
        limit look like zero files fit. Reject it plainly instead."""
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        rc, out, err = self._cli(['--limit', '-1'])

        self.assertEqual(rc, EXIT_FAILURE)
        self.assertIn('--limit', err)
        self.assertNotIn('already tidy', out)
        self.assertTrue(asset.exists())

    def test_batch_size_zero_is_rejected_not_silently_defaulted(self) -> None:
        """P2 audit finding (PR #188, third pass): `--batch-size 0` used to
        be silently rewritten to the default (25) rather than validated -
        a human who typed 0 got a completely different batch size with no
        warning. Reject it plainly at the CLI boundary instead."""
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        rc, out, err = self._cli(['--batch-size', '0'])

        self.assertEqual(rc, EXIT_FAILURE)
        self.assertIn('--batch-size', err)
        self.assertTrue(asset.exists())

    def test_batch_size_negative_is_rejected_not_silently_clamped(self) -> None:
        """Same finding as above: a negative --batch-size used to be
        silently clamped to 1 rather than refused."""
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        rc, out, err = self._cli(['--batch-size', '-5'])

        self.assertEqual(rc, EXIT_FAILURE)
        self.assertIn('--batch-size', err)
        self.assertTrue(asset.exists())

    def test_group_threshold_negative_is_rejected(self) -> None:
        """P2 audit finding (PR #188, third pass): a negative
        --group-threshold has no coherent meaning of its own (it would
        behave identically to 0) - reject it rather than silently
        substituting the default."""
        asset = _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        rc, out, err = self._cli(['--group-threshold', '-1'])

        self.assertEqual(rc, EXIT_FAILURE)
        self.assertIn('--group-threshold', err)
        self.assertTrue(asset.exists())

    def test_group_threshold_zero_is_honored_as_always_subfolder(self) -> None:
        """P2 audit finding (PR #188, third pass): `--group-threshold 0`
        used to be silently rewritten to the default (3), even though 0
        has its own coherent, DIFFERENT meaning - every non-empty source
        group exceeds the threshold, i.e. always give a source its own
        subfolder, never leave a couple of files loose in the shared type
        folder. A record with exactly ONE eligible file would normally
        stay in the shared type folder (1 is not > the default 3 - see
        `test_group_threshold_not_exceeded_stays_in_shared_type_folder`);
        with --group-threshold 0 it must get its own subfolder instead,
        proving 0 was actually honored rather than silently replaced."""
        _write_file(self.archive, f'documents/thing_{SID_A}.pdf')
        _write_record(self.archive, SID_A, 'census', [f'documents/thing_{SID_A}.pdf'])

        rc, out, err = self._cli(['--group-threshold', '0'])

        self.assertEqual(rc, EXIT_CLEAN)
        self.assertIn(f'documents/census/thing_{SID_A.lower()}/thing_{SID_A}.pdf', out)


class SourceDocumentsLayoutTests(unittest.TestCase):
    """`_lib.source_documents_layout`: the SPEC §12.1 rule `fha reorganize`
    moves by and `fha lint` warns from. Pure: no disk."""

    def _layout(self, records, **kw):
        return source_documents_layout(
            [(f'{slug}_{sid}', t, [{'file': a} for a in aliases])
             for slug, sid, t, aliases in records], **kw)

    def test_type_folder_names(self) -> None:
        self.assertEqual(source_documents_type_folder('interview'), 'interviews')
        self.assertEqual(source_documents_type_folder('proof-argument'), 'proofs')
        self.assertEqual(source_documents_type_folder('census'), 'census')

    def test_one_file_stays_flat_two_get_a_folder(self) -> None:
        sid = SID_A.lower()
        one = self._layout([('a', sid, 'census', [f'documents/census/a_{sid}.pdf'])])
        self.assertIsNone(one[f'a_{sid}'].source_folder)
        self.assertEqual(one[f'a_{sid}'].in_place, (f'documents/census/a_{sid}.pdf',))
        two = self._layout([('a', sid, 'census',
                             [f'documents/census/a_{sid}.pdf', f'documents/a-back_{sid}.pdf'])])
        lay = two[f'a_{sid}']
        self.assertEqual(lay.source_folder, f'documents/census/a_{sid}')
        self.assertEqual(dict(lay.moves)[f'documents/a-back_{sid}.pdf'],
                         f'documents/census/a_{sid}/a-back_{sid}.pdf')

    def test_shared_files_do_not_count_toward_either_record(self) -> None:
        a, b = SID_A.lower(), SID_B.lower()
        lay = self._layout([
            ('a', a, 'dna', [f'documents/dna/a_{a}.csv', 'documents/dna/Inventory.csv']),
            ('b', b, 'dna', ['documents/dna/inventory.csv']),
        ])[f'a_{a}']
        self.assertEqual(lay.shared, ('documents/dna/Inventory.csv',))
        self.assertIsNone(lay.source_folder)

    def test_unknown_type_or_no_sid_gives_no_layout_but_still_shares(self) -> None:
        a = SID_A.lower()
        layouts = source_documents_layout([
            (f'a_{a}', 'census', [{'file': 'documents/x_s-3c4d5e6f7g.pdf'}]),
            ('no-id-here', 'census', [{'file': 'documents/x_s-3c4d5e6f7g.pdf'}]),
            (f'b_{SID_B.lower()}', 'not-a-type', []),
        ])
        self.assertEqual(set(layouts), {f'a_{a}'})
        self.assertEqual(layouts[f'a_{a}'].shared, ('documents/x_s-3c4d5e6f7g.pdf',))

    def test_quick_enough_for_a_big_archive(self) -> None:
        """One real archive: ~5,800 sources, ~25,000 files."""
        import time
        records = []
        for i in range(6000):
            sid = f's-{i:010d}'.replace('0', 'a').replace('1', 'b').replace('i', 'j')
            records.append((f'r{i}_{sid}', 'census',
                            [{'file': f'documents/census/r{i}-{p}_{sid}.jpg'} for p in range(4)]))
        start = time.perf_counter()
        layouts = source_documents_layout(records)
        self.assertLess(time.perf_counter() - start, 5.0)
        self.assertEqual(len(layouts), 6000)


class LintSourceFolderTests(unittest.TestCase):
    """`fha lint` W183/W184 (#569): he is told when his documents folder has
    drifted from SPEC §12.1, and the warning names `fha reorganize`. Lint reads
    the same rule reorganize moves by, so it names a source exactly when
    reorganize would move one of its files."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive = _make_archive(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _lint(self):
        import lint
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            findings, registry = lint._run_lint_core(self.archive, load_fha_yaml(self.archive))
        return ([f for f in findings if f.code in ('W183', 'W184')], registry)

    def _source(self, sid: str, source_type: str, aliases: list[str], **kw) -> Path:
        for alias in aliases:
            _write_file(self.archive, alias)
        return _write_record(self.archive, sid, source_type, aliases, **kw)

    def test_a_tidy_archive_says_nothing(self) -> None:
        a, b = SID_A.lower(), SID_B.lower()
        self._source(SID_A, 'census', [f'documents/census/thing_{a}/p1_{a}.jpg',
                                       f'documents/census/thing_{a}/p2_{a}.jpg'])
        self._source(SID_B, 'census', [f'documents/census/one_{b}.jpg'])
        found, _registry = self._lint()
        self.assertEqual(found, [], [f.message for f in found])

    def test_a_loose_multi_file_source_is_one_warning_naming_reorganize(self) -> None:
        a = SID_A.lower()
        self._source(SID_A, 'census', [f'documents/census/p1_{a}.jpg',
                                       f'documents/census/p2_{a}.jpg'])
        found, _registry = self._lint()
        self.assertEqual([f.code for f in found], ['W183'])
        self.assertEqual(found[0].severity, 'W')
        msg = found[0].message
        self.assertIn('1 source(s)', msg)
        self.assertIn(f'thing_{SID_A}', msg)
        self.assertIn(f'documents/census/thing_{a}/p1_{a}.jpg', msg)
        self.assertIn('`fha reorganize`', msg)

    def test_files_left_in_the_old_type_folder_after_a_retype(self) -> None:
        b = SID_B.lower()
        self._source(SID_B, 'census', [f'documents/other/one_{b}.jpg'])
        found, _registry = self._lint()
        self.assertEqual([f.code for f in found], ['W184'])
        self.assertIn(f'documents/other/one_{b}.jpg -> documents/census/one_{b}.jpg',
                      found[0].message)
        self.assertIn('`fha reorganize`', found[0].message)

    def test_thousands_of_sources_are_one_summary_line(self) -> None:
        sids = ['s-' + ''.join('abcdefghjk'[int(d)] for d in f'{i:010d}') for i in range(40)]
        for sid in sids:
            self._source(sid, 'census', [f'documents/census/p1_{sid}.jpg',
                                         f'documents/census/p2_{sid}.jpg'])
        found, _registry = self._lint()
        self.assertEqual(len(found), 1)
        self.assertIn('40 source(s)', found[0].message)
        self.assertIn('80 of them', found[0].message)
        self.assertIn('and 37 more source(s)', found[0].message)

    def test_lint_names_exactly_the_sources_reorganize_would_move(self) -> None:
        a, b, c, d = (s.lower() for s in (SID_A, SID_B, SID_C, SID_D))
        # Loose multi-file, retyped single-file, tidy, and a shared inventory
        # two kits list (stays flat, so neither kit moves for it).
        self._source(SID_A, 'census', [f'documents/census/p1_{a}.jpg',
                                       f'documents/census/p2_{a}.jpg'])
        self._source(SID_B, 'census', [f'documents/other/one_{b}.jpg'])
        self._source(SID_C, 'census', [f'documents/census/thing_{c}/p1_{c}.jpg',
                                       f'documents/census/thing_{c}/p2_{c}.jpg'])
        _write_file(self.archive, 'documents/dna/inventory.csv')
        _write_record(self.archive, SID_D, 'dna', ['documents/dna/inventory.csv'], slug='kit')
        _write_record(self.archive, 'S-6f7g8h9j0k', 'dna', ['documents/dna/inventory.csv'],
                      slug='kit2')
        import lint
        _found, registry = self._lint()
        drift = lint._source_folder_drift(registry)
        linted = {stem for entries in drift.values() for _p, stem, _m in entries}
        plan = reorganize._plan(self.archive, load_fha_yaml(self.archive),
                                self.archive / 'documents', Result(),
                                group_threshold=reorganize._DEFAULT_GROUP_THRESHOLD)
        self.assertEqual(linted, {p.stem for p in plan['moves']})
        self.assertEqual(linted, {f'thing_{SID_A}', f'thing_{SID_B}'})

    def _linted_and_planned(self):
        import lint
        _found, registry = self._lint()
        drift = lint._source_folder_drift(registry)
        linted = {stem for entries in drift.values() for _p, stem, _m in entries}
        plan = reorganize._plan(self.archive, load_fha_yaml(self.archive),
                                self.archive / 'documents', Result(),
                                group_threshold=reorganize._DEFAULT_GROUP_THRESHOLD)
        return linted, {p.stem for p in plan['moves']}

    def test_a_scan_an_id_less_note_also_lists_is_shared_for_lint_too(self) -> None:
        # He wrote sources/census/hartley-notes.md by hand (no id yet) and
        # listed page 1 of the census in it. Reorganize leaves page 1 flat as
        # shared, so page 2 alone stays flat too; lint must not tell him to
        # run a reorganize that then moves nothing.
        a = SID_A.lower()
        self._source(SID_A, 'census', [f'documents/census/p1_{a}.jpg',
                                       f'documents/census/p2_{a}.jpg'])
        (self.archive / 'sources' / 'census' / 'hartley-notes.md').write_text(
            '---\ntitle: Hartley notes\nsource_type: census\nfiles:\n'
            f'  - file: documents/census/p1_{a}.jpg\n'
            '---\n\n## Claims\n```yaml\n[]\n```\n', encoding='utf-8')
        linted, planned = self._linted_and_planned()
        self.assertEqual(planned, set())
        self.assertEqual(linted, planned)

    def test_a_copied_record_keeping_its_id_shares_the_scans_for_lint_too(self) -> None:
        # He copied the census record to start a new one and the copy kept
        # the id (lint's E001). Both list the same scans, so they are shared.
        a = SID_A.lower()
        self._source(SID_A, 'census', [f'documents/census/p1_{a}.jpg',
                                       f'documents/census/p2_{a}.jpg'])
        _write_record(self.archive, SID_A, 'census',
                      [f'documents/census/p1_{a}.jpg', f'documents/census/p2_{a}.jpg'],
                      slug='copy')
        linted, planned = self._linted_and_planned()
        self.assertEqual(planned, set())
        self.assertEqual(linted, planned)


if __name__ == '__main__':
    unittest.main()
