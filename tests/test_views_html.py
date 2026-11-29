"""
test_views_html.py - `--format md|html` for the generated content views.

The three content views (timeline / sources-index / draft-queue) and `views
refresh` take a --format switch: 'html' writes a standalone single-file page
under generated/views/ rendered from the SAME queries and line rendering as
the .md twin.  These tests pin the single-file-HTML conventions that other
fha artifacts inherit (TOOLING §7 D11):

  - the GENERATED marker is line 1, BEFORE <!DOCTYPE html>, and satisfies
    the exact `_lib.is_generated_text` ownership test the .md views use;
  - one inline <style> block; no external requests of any kind;
  - the visible not-for-publication banner (views are private, unredacted);
  - [[ID]] tokens render as plain styled text, never links;
  - `views clean` sweeps generated/views/ marker-per-file (hand-written
    files survive);
  - writes under generated/ never stale the index (exit 0; the .md path is
    unchanged and still stales it);
  - `views tree --format html` still refuses (exit 3) with a pointer to
    `fha site` - the HTML tree ships with the site's full-tree feature.
"""

import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod
import views
from _lib import (
    EXIT_CLEAN,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    GeneratedFileParentMissing,
    is_generated_text,
    load_fha_yaml,
    open_index_db,
)

PID = 'P-aaaaaaaaaa'
STUB = 'P-bbbbbbbbbb'
SID = 'S-1111111111'
SID2 = 'S-2222222222'
COUPLE_DIR = '040 Cur Hartley + Ann Reed'

# Record text deliberately carries &, <, > so the escaping path is exercised
# end-to-end (a claim value or place with markup characters must never inject
# raw HTML into the page).
_CLAIMS = f"""- value: "Cur Hartley born about 1880 & baptized"
  id: C-1111111111
  type: birth
  persons: [{PID}]
  date: 1880~
  place_text: "Fairview <Kansas>"
  status: accepted
  reviewed: 2026-01-01
  confidence: medium
  information: primary
  evidence: direct
  notes: x.
- value: "Cur Hartley in the 1885 state census"
  id: C-2222222222
  type: census
  persons: [{PID}]
  date: 1885
  status: accepted
  reviewed: 2026-01-01
  confidence: medium
  information: primary
  evidence: direct
  notes: x.
- value: "Cur Hartley worked as a clerk"
  id: C-3333333333
  type: occupation
  persons: [{PID}]
  date: 1890
  status: suggested
  confidence: low
  information: primary
  evidence: direct
  notes: x.
"""


def _person(pid: str, name: str, tier: str) -> str:
    return (f'---\nid: {pid}\nname: {name}\nliving: false\ntier: {tier}\n---\n\n'
            f'# {name}\n\n## Biography\n\nUncited prose only.\n')


class _ViewsHtmlBase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        (self.root / 'people' / 'stubs').mkdir(parents=True)
        (self.root / 'people' / COUPLE_DIR).mkdir(parents=True)
        (self.root / 'sources' / 'census').mkdir(parents=True)
        (self.root / 'fha.yaml').write_text(
            'site:\n  archive_name: Test Archive\n'
            'roots:\n  documents: documents\n',
            encoding='utf-8')
        self.profile = (self.root / 'people' / COUPLE_DIR
                        / f'hartley__cur_{PID}.md')
        self.profile.write_text(_person(PID, 'Cur Hartley', 'curated'),
                                encoding='utf-8')
        (self.root / 'people' / 'stubs' / f'hartley__stub_{STUB}.md').write_text(
            _person(STUB, 'Stub Hartley', 'stub'), encoding='utf-8')
        (self.root / 'sources' / 'census' / f'test-census_{SID}.md').write_text(
            f'---\nid: {SID}\ntitle: Test Census & Notes\nsource_type: census\n---\n\n'
            f'## Claims\n```yaml\n{_CLAIMS}```\n',
            encoding='utf-8')
        self._reindex()

    def _reindex(self) -> None:
        index_mod.build_index(self.root, load_fha_yaml(self.root))

    def _gen_dir(self) -> Path:
        return self.root / 'generated' / 'views'

    def _runners(self):
        # #76: per-person sources-index no longer has an html twin at all (it
        # rewrites the profile's own ## Sources region, not a separate file),
        # so it is EXCLUDED from this shared md|html matrix helper - see
        # SourcesIndexHtmlTests below for its own, differently-shaped coverage
        # (the refusal).
        return (
            (views.run_timeline, 'timeline'),
            (views.run_draft_queue, 'draft-queue'),
        )


_TAG_CLAIMS = f"""- value: "Cur Hartley possibly in Topeka"
  id: C-4444444444
  type: residence
  persons: [{PID}]
  date: 1892
  status: suggested
  reviewed: 2026-03-01
  confidence: medium
  notes: x.
- value: "Cur Hartley maybe a miller"
  id: C-5555555555
  type: occupation
  persons: [{PID}]
  date: 1894
  status: accepted
  reviewed: 2026-01-01
  confidence: low
  notes: x.
"""


_OPEN_INTERVAL_CLAIMS = f"""- value: "Cur Hartley lived on Elm Street by 1895"
  id: C-6666666666
  type: residence
  persons: [{PID}]
  date: "[..1895]"
  status: accepted
  reviewed: 2026-01-01
  confidence: medium
  notes: x.
- value: "Cur Hartley owned the mill from 1883 on"
  id: C-7777777777
  type: property
  persons: [{PID}]
  date: "[1883..]"
  status: accepted
  reviewed: 2026-01-01
  confidence: medium
  notes: x.
"""


class TimelineOpenIntervalSortTests(_ViewsHtmlBase):
    """A `[..1895]` ("by 1895") or `[1883..]` ("from 1883 on") claim sorts in
    with the dated entries - by its known end and known start respectively -
    so each decade heading appears once, in order. Before, `[..1895]` sorted
    by its open start and led the timeline under a stray 1890s heading."""

    def test_open_ended_dates_sort_by_their_known_bound(self):
        (self.root / 'sources' / 'census' / f'more_{SID2}.md').write_text(
            f'---\nid: {SID2}\ntitle: More\nsource_type: census\n---\n\n'
            f'## Claims\n```yaml\n{_OPEN_INTERVAL_CLAIMS}```\n',
            encoding='utf-8')
        self._reindex()
        res = views.run_timeline(self.root, person_id=PID)
        text = Path(res.changed[0]).read_text(encoding='utf-8')
        headings = re.findall(r'^### (\d{4}s)$', text, flags=re.M)
        self.assertEqual(headings, ['1880s', '1890s'])
        dated = [ln for ln in text.splitlines() if ln.startswith('- ')
                 and 'Unreviewed' not in ln][:4]
        order = [ln.split(' - ', 1)[0][2:] for ln in dated]
        self.assertEqual(order, ['1880~', '[1883..]', '1885', '[..1895]'])


class TreeNegatedVitalsTests(_ViewsHtmlBase):
    """An accepted `--negated` birth/death records a confirmed ABSENCE, so it
    must not supply the date in a `fha views tree` node (nor overwrite the real
    vital, depending on row order). Same negated-exclusion class as the
    gedcom/index/site/lint sweep - here for `_build_nodes_bulk`."""

    def test_negated_birth_excluded_from_tree_node(self) -> None:
        neg = (f'- value: "no 1799 birth"\n'
               f'  id: C-9999999999\n'
               f'  type: birth\n'
               f'  persons: [{PID}]\n'
               f'  date: 1799\n'
               f'  status: accepted\n'
               f'  reviewed: 2026-01-01\n'
               f'  negated: true\n'
               f'  confidence: medium\n'
               f'  notes: x.\n')
        src = self.root / 'sources' / 'census' / f'test-census_{SID}.md'
        text = src.read_text(encoding='utf-8')
        src.write_text(text.replace('```\n', neg + '```\n', 1), encoding='utf-8')
        self._reindex()

        from _lib import normalize_id
        pid = normalize_id(PID)   # _build_nodes_bulk takes BFS-normalized ids
        conn = open_index_db(self.root, ('persons',))
        try:
            nodes = views._build_nodes_bulk(conn, [pid])
        finally:
            conn.close()
        # The real 1880~ birth survives; the negated 1799 never appears.
        self.assertEqual(nodes[pid]['vitals']['birth'], '1880~')
        self.assertNotEqual(nodes[pid]['vitals']['birth'], '1799')


class TimelineTagTests(_ViewsHtmlBase):
    """The 2026-07-22 status-surface decision: a not-yet-settled timeline line
    carries a plain-word tag - '[unconfirmed - parked {date}]' on a parked
    claim (suggested with a reviewed: date, SPEC §8.1),
    '[low confidence]' on accepted-low - in the .md view and its html twin."""

    def _add_tag_claims(self, claims: str = _TAG_CLAIMS) -> None:
        src = self.root / 'sources' / 'census' / f'test-census_{SID}.md'
        text = src.read_text(encoding='utf-8')
        src.write_text(text.replace('```\n', claims + '```\n', 1), encoding='utf-8')
        self._reindex()

    def test_md_timeline_tags_parked_and_low_confidence_lines(self):
        self._add_tag_claims()
        res = views.run_timeline(self.root, person_id=PID)
        text = Path(res.changed[0]).read_text(encoding='utf-8')
        self.assertIn('possibly in Topeka', text)
        self.assertIn('[unconfirmed - parked 2026-03-01]', text)
        self.assertIn('maybe a miller', text)
        self.assertIn('[low confidence]', text)
        # Settled accepted-medium lines stay untagged; the suggested claim
        # sits under Unreviewed with no tag (the header is its marking).
        for line in text.splitlines():
            if 'worked as a clerk' in line or 'born about 1880' in line:
                self.assertNotIn('[unconfirmed', line)
                self.assertNotIn('[low confidence]', line)

    def test_parked_line_stays_in_the_chronology(self):
        # A parked claim (looked at, not settled) keeps its place in the
        # decade chronology, tagged; only never-reviewed drafts go under
        # Unreviewed.
        self._add_tag_claims()
        res = views.run_timeline(self.root, person_id=PID)
        text = Path(res.changed[0]).read_text(encoding='utf-8')
        self.assertLess(text.index('possibly in Topeka'), text.index('## Unreviewed'))

    def test_html_twin_carries_the_same_tags(self):
        self._add_tag_claims()
        res = views.run_timeline(self.root, person_id=PID, fmt='html')
        text = Path(res.changed[0]).read_text(encoding='utf-8')
        self.assertIn('[unconfirmed - parked 2026-03-01]', text)
        self.assertIn('[low confidence]', text)


class TimelinePlaceHistoryViewTests(_ViewsHtmlBase):
    """The timeline view says, on one line marked `place history`, when a
    place the person lived at changed government during their stay."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / 'places').mkdir()
        (self.root / 'places' / 'places.yaml').write_text(
            '- id: L-cccccccccc\n  name: Fairview\n'
            '  hierarchy: Fairview, Breton Co., Kansas, USA\n'
            '  history:\n'
            '    - period: "1858/1861"\n'
            '      hierarchy: Fairview, Kansas Territory\n', encoding='utf-8')
        claims = ''.join(
            f'- value: "Cur Hartley lived in Fairview {y}"\n  id: C-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}\n'
            f'  type: residence\n  persons: [{PID}]\n  date: {y}\n  place: L-cccccccccc\n'
            '  status: accepted\n  reviewed: 2026-01-01\n  confidence: medium\n'
            '  information: primary\n  evidence: direct\n  notes: x.\n'
            for n, y in ((4, 1856), (5, 1875)))
        src = self.root / 'sources' / 'census' / f'test-census_{SID}.md'
        src.write_text(src.read_text(encoding='utf-8').replace('```\n', claims + '```\n', 1),
                       encoding='utf-8')
        self._reindex()

    def test_one_place_history_line_between_the_visits(self):
        res = views.run_timeline(self.root, person_id=PID)
        text = Path(res.changed[0]).read_text(encoding='utf-8')
        lines = [ln for ln in text.splitlines() if 'place history:' in ln]
        self.assertEqual(len(lines), 2, text)
        self.assertIn('From 1858, Fairview was in Kansas Territory.', lines[0])
        self.assertIn('From 1862, Fairview was in Breton Co., Kansas, USA.', lines[1])
        # A period written to the year prints the year, not a made-up day.
        self.assertIn('1858 - place history:', lines[0])
        self.assertNotIn('1858-01-01', text)
        # The two Fairview records are one span; the changes it lived
        # through follow the span's line.
        self.assertIn('- 1856 to 1875 - residence: Cur Hartley lived in Fairview 1856', text)
        self.assertLess(text.index('lived in Fairview 1856'), text.index('place history:'))

    def test_html_twin_carries_the_same_lines(self):
        res = views.run_timeline(self.root, person_id=PID, fmt='html')
        text = Path(res.changed[0]).read_text(encoding='utf-8')
        self.assertIn('place history: From 1858, Fairview was in Kansas Territory.', text)


class HtmlFormatMatrixTests(_ViewsHtmlBase):
    def test_html_lands_under_generated_views_with_marker_before_doctype(self):
        for runner, kind in self._runners():
            self._reindex()
            res = runner(self.root, person_id=PID, fmt='html')
            self.assertEqual(res.exit_code, EXIT_CLEAN, kind)
            self.assertEqual(len(res.changed), 1, kind)
            out = Path(res.changed[0])
            self.assertEqual(out.parent, self._gen_dir(), kind)
            self.assertEqual(out.name, f'hartley__cur_view_{kind}_{PID.lower()}.html', kind)
            text = out.read_text(encoding='utf-8')
            lines = text.splitlines()
            # Convention 1: marker is line 1, doctype comes after it.
            self.assertTrue(
                lines[0].startswith(f'<!-- GENERATED by fha views {kind}'), kind)
            self.assertEqual(lines[1], '<!DOCTYPE html>', kind)
            # Ownership judged by the exact predicate the .md views use.
            self.assertTrue(
                is_generated_text(text, prefix='<!-- GENERATED by fha views'), kind)

    def test_default_md_output_unchanged_and_no_generated_folder(self):
        for runner, kind in self._runners():
            self._reindex()
            res = runner(self.root, person_id=PID)
            self.assertEqual(res.exit_code, EXIT_CLEAN, kind)
            out = Path(res.changed[0])
            self.assertEqual(out.parent, self.profile.parent, kind)
            self.assertEqual(out.suffix, '.md', kind)
        self.assertFalse((self.root / 'generated').exists())

    def test_unknown_format_is_refused_with_exit_3(self):
        res = views.run_timeline(self.root, person_id=PID, fmt='pdf')
        self.assertEqual(res.exit_code, EXIT_FAILURE)
        self.assertFalse(res.changed)

    def test_stub_person_is_skipped_for_html_too(self):
        res = views.run_timeline(self.root, person_id=STUB, fmt='html')
        self.assertEqual(res.exit_code, EXIT_WARNINGS)
        self.assertFalse(res.changed)


class HtmlContentTests(_ViewsHtmlBase):
    def _pair(self, runner):
        """Generate the .md and .html twins for one view; return both texts."""
        res_md = runner(self.root, person_id=PID)
        md_text = Path(res_md.changed[0]).read_text(encoding='utf-8')
        self._reindex()
        res_html = runner(self.root, person_id=PID, fmt='html')
        html_text = Path(res_html.changed[0]).read_text(encoding='utf-8')
        return md_text, html_text

    def test_parity_every_md_token_appears_in_html(self):
        # Same-query invariant: every [[ID]] token the .md renders must appear
        # in the .html twin (as plain styled text, not a link).
        for runner, kind in self._runners():
            self._reindex()
            md_text, html_text = self._pair(runner)
            tokens = re.findall(r'\[\[([^\]|]+)', md_text)
            self.assertTrue(tokens, f'{kind}: fixture produced no tokens')
            for tid in tokens:
                self.assertIn(tid, html_text, kind)
            self.assertNotIn('<a ', html_text, kind)

    def test_timeline_sections_and_escaping(self):
        self._reindex()
        res = views.run_timeline(self.root, person_id=PID, fmt='html')
        text = Path(res.changed[0]).read_text(encoding='utf-8')
        self.assertIn('<h3>1880s</h3>', text)                 # decade section
        self.assertIn('<h2>Unreviewed</h2>', text)            # suggested claims
        self.assertIn('&amp; baptized', text)                 # & escaped
        self.assertIn('Fairview &lt;Kansas&gt;', text)        # <> escaped
        self.assertIn('<span class="cite">s-1111111111</span>', text)

    def test_banner_and_masthead_present_in_every_view(self):
        for runner, kind in self._runners():
            self._reindex()
            res = runner(self.root, person_id=PID, fmt='html')
            text = Path(res.changed[0]).read_text(encoding='utf-8')
            self.assertIn('Private research companion', text, kind)
            self.assertIn('not redacted for publication', text, kind)
            self.assertIn('Test Archive', text, kind)         # fha.yaml masthead

    def test_self_containment(self):
        # Convention 2: no external requests of any kind; exactly one inline
        # <style> block.
        for runner, kind in self._runners():
            self._reindex()
            res = runner(self.root, person_id=PID, fmt='html')
            low = Path(res.changed[0]).read_text(encoding='utf-8').lower()
            self.assertNotIn('http://', low, kind)
            self.assertNotIn('https://', low, kind)
            self.assertNotIn('<link', low, kind)
            self.assertIsNone(re.search(r'<script[^>]*\bsrc\s*=', low), kind)
            self.assertEqual(low.count('<style'), 1, kind)


class SourcesIndexHtmlTests(_ViewsHtmlBase):
    """#76: per-person sources-index has no html twin (it is an inline
    profile region now), and there is no couple-folder form any more. Kept separate from `_runners()`/HtmlFormatMatrixTests/
    HtmlContentTests, which now cover only timeline/draft-queue - see the
    comment on `_runners()` for why."""

    def test_per_person_html_is_refused(self):
        res = views.run_sources_index(self.root, person_id=PID, fmt='html')
        self.assertEqual(res.exit_code, EXIT_FAILURE)
        self.assertFalse(res.changed)

    def test_all_curated_html_is_refused(self):
        # Nothing to build for --all-curated --format html: the per-person
        # list lives inside each profile, with no separate HTML view.
        res = views.run_sources_index(self.root, all_curated=True, fmt='html')
        self.assertEqual(res.exit_code, EXIT_FAILURE)
        self.assertFalse(res.changed)

    def test_all_curated_writes_no_couple_folder_file(self):
        # SPEC 2.1 Part IV: a couple folder has no separate sources index -
        # its two profiles already list their sources. Only the profile's own
        # ## Sources region is written.
        res = views.run_sources_index(self.root, all_curated=True)
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertEqual([Path(c) for c in res.changed], [self.profile])
        self.assertFalse((self.profile.parent / 'sources-index.md').exists())

    def test_couple_folders_flag_is_gone(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            views.main(['sources-index', '--couple-folders',
                        '--root', str(self.root)])
        self.assertEqual(cm.exception.code, 2)

    def test_deleted_person_folder_refuses_upfront(self):
        # #48 changed how this scenario has to be TRIGGERED. Deleting the
        # profile's folder with no reindex deletes a tracked record file
        # (PID's profile), which is now exactly the deletion #48 exists to
        # catch: run_sources_index calls the same `_open_index_or_explain`
        # (open_index_db(strict=True)) gate as run_timeline/run_draft_queue,
        # and refuses the whole call upfront - matching
        # WriteErrorHandlingTests.test_stale_index_does_not_recreate_deleted_
        # person_folder's existing EXIT_FAILURE expectation for the sibling
        # functions that test covers (run_sources_index itself is
        # deliberately excluded from that test's `_runners()` matrix per
        # #76, since it has no HTML twin - this is its own equivalent case).
        shutil.rmtree(self.profile.parent)
        res = views.run_sources_index(self.root, person_id=PID)
        self.assertEqual(res.exit_code, EXIT_FAILURE)
        self.assertFalse(res.changed)

    def test_profile_unreadable_mid_run_is_handled_gracefully(self):
        # The race #48's fix does NOT (and should not) catch:
        # _generate_sources_index_person's own read_text_exact/OSError
        # handling protects against the profile becoming unreadable AFTER
        # the upfront freshness gate above already passed - a permissions
        # change or a removable drive going away mid-run, not a deletion
        # #48's manifest check would have caught. Reproduced directly with a
        # mock instead of a real delete, so the scenario is isolated from the
        # (now-correct) freshness gate: the index and every record file stay
        # genuinely untouched and correctly read fresh.
        orig_read = views.read_text_exact

        def unreadable_for_profile(path, *args, **kwargs):
            if Path(path) == self.profile:
                raise OSError(13, 'Permission denied')
            return orig_read(path, *args, **kwargs)

        views.read_text_exact = unreadable_for_profile
        try:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                res = views.run_sources_index(self.root, person_id=PID)
        finally:
            views.read_text_exact = orig_read
        self.assertEqual(res.exit_code, EXIT_WARNINGS)
        self.assertFalse(res.changed)
        self.assertIn('WARNING', err.getvalue())
        self.assertIn(PID, err.getvalue())


class MarkerGuardTests(_ViewsHtmlBase):
    def test_handwritten_html_at_target_is_refused_untouched(self):
        target_dir = self._gen_dir()
        target_dir.mkdir(parents=True)
        target = target_dir / f'hartley__cur_view_timeline_{PID}.html'
        target.write_text('<p>my hand-made page</p>', encoding='utf-8')
        res = views.run_timeline(self.root, person_id=PID, fmt='html')
        self.assertEqual(res.exit_code, EXIT_FAILURE)
        self.assertFalse(res.changed)
        self.assertEqual(target.read_text(encoding='utf-8'),
                         '<p>my hand-made page</p>')


class WriteErrorHandlingTests(_ViewsHtmlBase):
    """Codex P2 findings on the shared _lib write/render infra (tools/_lib.py):
    a companion write must never recreate a person folder that moved or was
    deleted since the index was last built, and a filesystem or template
    failure must report a plain error instead of leaking a raw traceback."""

    def test_stale_index_does_not_recreate_deleted_person_folder(self):
        folder = self.profile.parent
        shutil.rmtree(folder)
        for runner, kind in self._runners():
            res = runner(self.root, person_id=PID)
            self.assertEqual(res.exit_code, EXIT_FAILURE, kind)
            self.assertFalse(folder.exists(), kind)

    def test_all_curated_batch_refuses_upfront_on_a_deleted_record(self):
        # #106 review finding: test_a_record_deleted_since_the_last_index_build_
        # refuses_upfront (tests/test_views_brackets_promote.py) pins this exact
        # #48 upfront-whole-batch-refusal behavior for --fix-promote, and
        # test_stale_index_does_not_recreate_deleted_person_folder just above
        # pins it for the single-person path - but nothing exercised the
        # all_curated=True BATCH path the PR description names alongside
        # --fix-promote as the other caller of this shared gate
        # (_open_index_or_explain / open_index_db(strict=True)). Two curated
        # people, one deleted since the last `fha index`: the whole batch must
        # refuse before writing anyone, not just skip the deleted one.
        pid2 = 'P-cccccccccc'
        folder2 = self.root / 'people' / '050 Second Person'
        folder2.mkdir(parents=True)
        (folder2 / f'second__person_{pid2}.md').write_text(
            _person(pid2, 'Second Person', 'curated'), encoding='utf-8')
        self._reindex()

        shutil.rmtree(self.profile.parent)   # PID's record vanishes post-index

        for runner, kind in self._runners():
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                res = runner(self.root, all_curated=True)
            self.assertEqual(res.exit_code, EXIT_FAILURE, kind)
            self.assertFalse(res.changed, kind)   # nothing written - not even Second Person
            self.assertIn('index is stale', err.getvalue(), kind)
            self.assertIn('fha index', err.getvalue(), kind)

    def test_write_oserror_reports_plain_error_not_traceback(self):
        orig = views.write_generated_file

        def boom(*args, **kwargs):
            raise OSError(28, 'No space left on device')

        views.write_generated_file = boom
        try:
            res = views.run_timeline(self.root, person_id=PID)
        finally:
            views.write_generated_file = orig
        self.assertEqual(res.exit_code, EXIT_FAILURE)

    def test_broken_template_reports_plain_error_not_traceback(self):
        orig = views.render_template

        def boom(name, **context):
            raise RuntimeError(f'the {name} template is missing or broken - boom')

        views.render_template = boom
        try:
            res = views.run_timeline(self.root, person_id=PID, fmt='html')
        finally:
            views.render_template = orig
        self.assertEqual(res.exit_code, EXIT_FAILURE)

    def test_all_curated_batch_continues_past_one_missing_folder(self):
        # #48 changed how this scenario has to be TRIGGERED, not what it
        # tests. The original trigger - shutil.rmtree(self.profile.parent)
        # with no reindex - deletes a tracked record file (PID's profile),
        # which is now exactly the deletion #48 exists to catch: the shared
        # `_open_index_or_explain` gate (open_index_db(strict=True)) refuses
        # the WHOLE batch upfront, before it ever reaches the per-item loop
        # this test is actually about - see
        # test_stale_index_does_not_recreate_deleted_person_folder, which
        # pins exactly that upfront refusal for the single-person case.
        #
        # This test's real subject - GeneratedFileParentMissing hitting the
        # same top-level except as the rare GeneratedFileRefused case and
        # discarding every file already written this run - is a narrower
        # race the freshness gate cannot see by construction: the index and
        # every record file are genuinely untouched and correctly read
        # fresh; only the WRITE into PID's folder fails (a folder deleted or
        # unmounted in the instant between this run's own index check and
        # its own write, which #48 has no watermark or manifest entry that
        # could ever see coming). Reproduced directly instead: a real second
        # person, an untouched index, and a write_generated_file that fails
        # only for PID.
        pid2 = 'P-cccccccccc'
        folder2 = self.root / 'people' / '050 Second Person'
        folder2.mkdir(parents=True)
        (folder2 / f'second__person_{pid2}.md').write_text(
            _person(pid2, 'Second Person', 'curated'), encoding='utf-8')
        self._reindex()

        orig_write = views.write_generated_file

        def fail_only_for_pid(out_path, *args, **kwargs):
            if PID.lower() in str(out_path).lower():
                raise GeneratedFileParentMissing(out_path)
            return orig_write(out_path, *args, **kwargs)

        views.write_generated_file = fail_only_for_pid
        try:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                res = views.run_timeline(self.root, all_curated=True)
        finally:
            views.write_generated_file = orig_write

        self.assertEqual(res.data['count'], 1)
        self.assertEqual(len(res.changed), 1)
        self.assertTrue(Path(res.changed[0]).name.startswith('second__person_view_timeline'))
        self.assertIn('WARNING', err.getvalue())
        self.assertIn(PID.lower(), err.getvalue())
        # ...and the batch says so in its exit code: nine of ten files written
        # is not a clean run, the same way one skipped person is not on the
        # single-person path.
        self.assertEqual(res.exit_code, EXIT_WARNINGS)
        self.assertEqual(res.data['skipped'], 1)


class ExitCodeTests(_ViewsHtmlBase):
    def test_neither_html_nor_md_view_write_stales_the_index(self):
        # HTML lands under generated/, which newest_record_mtime never scans,
        # and since #37 the .md companion (a GENERATED file written FROM the
        # index) is excluded from the watermark too - so the strict freshness
        # gate opens after either write and the documented per-person
        # close-out runs without a rebuild between views.
        res = views.run_timeline(self.root, person_id=PID, fmt='html')
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        conn = open_index_db(self.root, ('persons',), strict=True)
        self.assertIsNotNone(conn)
        conn.close()
        res_md = views.run_timeline(self.root, person_id=PID)
        self.assertEqual(res_md.exit_code, EXIT_CLEAN)
        conn = open_index_db(self.root, ('persons',), strict=True)
        self.assertIsNotNone(conn)
        conn.close()


class CleanSweepTests(_ViewsHtmlBase):
    def test_clean_sweeps_generated_views_marker_per_file(self):
        views.run_refresh(self.root, fmt='both')
        # #76: the profile itself now carries a `## Sources` GENERATED-BEGIN/
        # END region from that refresh - "TWO OWNERSHIP MODELS SINCE #76, ONE
        # SWEEP" (run_clean's own docstring) claims this survives a sweep
        # byte-for-byte, never touched as a companion would be; pin that down
        # directly rather than only inferring it from the profile filename
        # still being present afterward.
        profile_before = self.profile.read_text(encoding='utf-8')
        self.assertIn('GENERATED-BEGIN sources-index', profile_before)
        hand = self._gen_dir() / 'keep-me.html'
        hand.write_text('<p>mine</p>', encoding='utf-8')
        gen_before = sorted(p.name for p in self._gen_dir().iterdir())
        self.assertGreater(len(gen_before), 1)

        # Dry run: nothing deleted, both sweeps listed in the would-remove set.
        res = views.run_clean(self.root, dry_run=True)
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertFalse(res.changed)
        self.assertEqual(sorted(p.name for p in self._gen_dir().iterdir()),
                         gen_before)
        # people/-tree .md + generated/views/ html were both counted. #76: only
        # 2 per-person companions now (timeline, draft-queue) - sources-index
        # is an inline profile region, never a companion `views clean` sweeps.
        self.assertEqual(res.data.get('would_remove'),
                         len(gen_before) - 1 + 2)  # 2 companions

        # Real run: marker-owned files gone from both places; the hand-written
        # file survives (marker-per-file, never folder ownership).
        res = views.run_clean(self.root)
        # Clean now drops the deleted companions' index rows in the same pass,
        # so nothing is left stale and the sweep exits clean.
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertEqual([p.name for p in self._gen_dir().iterdir()],
                         ['keep-me.html'])
        left = sorted(p.name for p in self.profile.parent.iterdir())
        self.assertEqual(left, [f'hartley__cur_{PID}.md'])
        # The regression proof itself: not just "the profile survived as a
        # file" but "its region survived byte-for-byte" - clean's sweep never
        # even partially rewrites a profile the way it deletes a companion.
        self.assertEqual(self.profile.read_text(encoding='utf-8'), profile_before)

    def test_clean_removes_an_old_couple_folder_sources_index(self):
        # Archives built before SPEC 2.1 still hold a GENERATED
        # sources-index.md at each couple folder root. Nothing writes one now;
        # `fha views clean` sweeps the leftovers by their header, and leaves a
        # hand-written file of the same name alone.
        old = self.profile.parent / 'sources-index.md'
        old.write_text(
            '<!-- GENERATED by fha views sources-index on 2026-01-01 - do not '
            'edit; regenerate instead -->\n\n# Sources\n', encoding='utf-8')
        other = self.root / 'people' / 'mine'
        other.mkdir()
        hand = other / 'sources-index.md'
        hand.write_text('# My own list\n', encoding='utf-8')
        res = views.run_clean(self.root)
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertFalse(old.exists())
        self.assertTrue(hand.exists())

    def test_html_only_clean_exits_zero(self):
        # Removing only generated/views/ files leaves no stale index rows -
        # that sweep alone is a clean exit.
        views.run_refresh(self.root, fmt='html')
        res = views.run_clean(self.root)
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertTrue(res.changed)
        self.assertEqual(list(self._gen_dir().iterdir()), [])


class RefreshFormatTests(_ViewsHtmlBase):
    def test_refresh_both_writes_both_sets(self):
        res = views.run_refresh(self.root, fmt='both')
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        # Per person: timeline + draft-queue, 2 md + 2 html; the person's own
        # ## Sources region and the summary region under the title refreshed
        # once each (md-only - #76, no html twin); no couple-folder sources
        # index (SPEC 2.1 Part IV).
        # The stub gets no companion files, but its profile's two regions are
        # kept current like any profile's (2 more).
        self.assertEqual(res.data.get('count'), 8)
        stub = next((self.root / 'people' / 'stubs').glob('*.md'))
        self.assertIn('<!-- GENERATED-BEGIN sources-index', stub.read_text(encoding='utf-8'))
        self.assertIn('<!-- GENERATED-BEGIN summary', self.profile.read_text(encoding='utf-8'))
        gen_names = sorted(p.name for p in self._gen_dir().iterdir())
        self.assertEqual(gen_names, [
            f'hartley__cur_view_draft-queue_{PID.lower()}.html',
            f'hartley__cur_view_timeline_{PID.lower()}.html',
        ])
        self.assertFalse((self.profile.parent / 'sources-index.md').exists())
        self.assertTrue(
            (self.profile.parent / f'hartley__cur_view_timeline_{PID.lower()}.md').exists())
        self.assertIn('## Sources', self.profile.read_text(encoding='utf-8'))

    def test_refresh_html_writes_only_html(self):
        res = views.run_refresh(self.root, fmt='html')
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        # Per person: timeline + draft-queue html only (no per-person sources-
        # index write at all on an html-only pass - #76).
        self.assertEqual(res.data.get('count'), 2)
        self.assertFalse(
            (self.profile.parent / f'hartley__cur_view_timeline_{PID.lower()}.md').exists())
        self.assertFalse((self.profile.parent / 'sources-index.md').exists())
        # And the profile's own body is untouched by an html-only refresh.
        self.assertNotIn('## Sources', self.profile.read_text(encoding='utf-8'))
        self.assertEqual(len(list(self._gen_dir().iterdir())), 2)


class TreeHtmlRefusalTests(_ViewsHtmlBase):
    def test_tree_html_refuses_with_pointer_to_site(self):
        res = views.run_tree(self.root, PID, 'ancestors', None, 'html', None)
        self.assertEqual(res.exit_code, EXIT_FAILURE)

    def test_tree_html_accepted_by_argparse_refused_at_runtime(self):
        # argparse must accept the choice (so the refusal can explain itself)
        # and the CLI exit code must be 3, not an argparse usage error (2).
        code = views.main(['tree', PID, '--mode', 'ancestors',
                           '--format', 'html', '--root', str(self.root)])
        self.assertEqual(code, EXIT_FAILURE)


if __name__ == '__main__':
    unittest.main()


FATHER = 'P-ffffffffff'

_FAMILY_CLAIMS = f"""- value: "Cur Hartley born 1871"
  id: C-b000000001
  type: birth
  persons: [{PID}]
  date: 1871
  status: accepted
  reviewed: 2026-01-01
  confidence: medium
  notes: x.
- value: "Cur Hartley worked as a clerk"
  id: C-b000000002
  type: occupation
  persons: [{PID}]
  date: 1893
  status: accepted
  reviewed: 2026-01-01
  confidence: medium
  notes: x.
- value: "Caleb Hartley died"
  id: C-b000000003
  type: death
  persons: [{FATHER}]
  roles: {{deceased: {FATHER}}}
  date: 1877
  place_text: Easton
  status: accepted
  reviewed: 2026-01-01
  confidence: medium
  notes: x.
- value: "Cur is Caleb's child"
  id: C-b000000004
  type: relationship
  persons: [{PID}, {FATHER}]
  roles: {{child: [{PID}], parent: [{FATHER}]}}
  status: accepted
  reviewed: 2026-01-01
  confidence: medium
  notes: x.
- value: "Stub Hartley died, maybe"
  id: C-b000000005
  type: death
  persons: [{STUB}]
  roles: {{deceased: {STUB}}}
  date: 1880
  status: suggested
  notes: x.
- value: "Cur is Stub's sibling, maybe"
  id: C-b000000006
  type: relationship
  persons: [{PID}, {STUB}]
  roles: {{child: [{PID}], parent: [{STUB}]}}
  status: suggested
  notes: Never reviewed, so it stays out of another person's timeline.
"""


class TimelineFamilyRowsViewTests(_ViewsHtmlBase):
    """The timeline file Claude reads before drafting a biography lists the
    family events and ages too, so a draft can say "her father died when she
    was six" with the right source. Mirrors the site's family rows
    (`_lib.family_life_events`), in a private view that shows living people."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / 'sources' / 'census' / f'test-census_{SID}.md').write_text(
            f'---\nid: {SID}\ntitle: Family record\nsource_type: census\n---\n\n'
            f'## Claims\n```yaml\n{_FAMILY_CLAIMS}```\n', encoding='utf-8')
        (self.root / 'people' / 'stubs' / f'hartley__caleb_{FATHER}.md').write_text(
            f'---\nid: {FATHER}\nname: Caleb Hartley\nsex: M\nliving: true\n'
            f'tier: stub\n---\n\n# Caleb Hartley\n', encoding='utf-8')
        self._reindex()

    def _timeline(self, fmt: str = 'md') -> str:
        res = views.run_timeline(self.root, person_id=PID, fmt=fmt)
        return Path(res.changed[0]).read_text(encoding='utf-8')

    def test_md_timeline_lists_the_fathers_death_with_the_age(self):
        text = self._timeline()
        line = next(ln for ln in text.splitlines() if '- family: father' in ln)
        self.assertIn(f'1877 - family: father [[{FATHER.lower()}|Caleb Hartley]] died', line)
        self.assertIn(' @ Easton ', line)
        self.assertIn('[[s-1111111111]]', line)
        self.assertIn('(Cur aged 5 or 6)', line)

    def test_html_twin_carries_the_same_line(self):
        html_text = self._timeline('html')
        self.assertIn('family: father', html_text)
        self.assertIn('Caleb Hartley', html_text)
        self.assertIn('(Cur aged 5 or 6)', html_text)

    def test_a_living_parent_still_appears_in_the_private_view(self):
        self.assertIn('family: father', self._timeline())

    def test_a_never_reviewed_relative_claim_does_not_appear(self):
        text = self._timeline()
        self.assertNotIn('1880 - family', text)
        self.assertNotIn('family: parent', text)

    def test_own_lines_carry_the_age_but_the_birth_does_not(self):
        text = self._timeline()
        birth = next(ln for ln in text.splitlines() if 'Cur Hartley born 1871' in ln)
        clerk = next(ln for ln in text.splitlines() if 'worked as a clerk' in ln)
        self.assertNotIn('(aged', birth)
        self.assertIn('(aged 21 or 22)', clerk)
        # The age ends the line, ahead of any tag.
        self.assertLess(clerk.index('[[s-'), clerk.index('(aged'))

    def test_family_line_sorts_between_own_lines_and_twice_is_identical(self):
        text = self._timeline()
        self.assertLess(text.index('Cur Hartley born 1871'), text.index('family: father'))
        self.assertLess(text.index('family: father'), text.index('worked as a clerk'))
        self.assertEqual(self._timeline(), text)
