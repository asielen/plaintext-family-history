"""
test_views_many_people.py - refreshing the pages of everyone a filing touched
is one command, and it pays for the index check and the link tables once.

After a filing, the owner (or an agent working for him) refreshes the views of
each person the new record names. One `fha views` run per person paid the
index's freshness check and built the link writer's file-name tables every
time, which on a large archive is most of the run. So:

  * the per-person views (timeline, sources-index, summary, draft-queue,
    canvas) take several p-ids and `--people-from FILE`, and write exactly
    what running each id alone writes;
  * the whole run makes one freshness check and one link writer;
  * `fha views refresh --around <p-id> [--degrees N]` refreshes that person
    and their family within N steps (parents, spouses, children), and
    `--dry-run` lists the people and views without writing.

Temp copies of the example archive throughout; it is never written.
"""

import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import index as index_mod  # noqa: E402
import views  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, load_fha_yaml  # noqa: E402

THOMAS = 'p-de957bcda1'     # curated, couple folder 040
LOUISA = 'p-nf819w33dy'     # curated, people/connections/
SUSAN = 'p-s5a8g87at3'      # curated, people/connections/
CALEB = 'p-075114a0f8'      # stub, Thomas's father
TODAY = '2099-01-02'

AROUND_THOMAS = {
    0: {THOMAS},
    1: {THOMAS, CALEB, 'p-83e768cacb', 'p-c4b26bb4bc', 'p-cd795c61e0',
        'p-d00c678c1a', 'p-fa7541e871'},
}
# Two steps: Calvin's wives and children, and (through his wife Louisa) her
# husband Edwin Pryor and her daughter Nora, whose timelines name Calvin.
AROUND_THOMAS[2] = AROUND_THOMAS[1] | {'p-6f7g8h9jka', 'p-8h9jkambne',
                                       'p-htyn3mpg9g', LOUISA,
                                       'p-pk4bz9swq7', 'p-wrpdnf9nhn'}


def _run(fn, *args, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch.object(views, '_today', return_value=TODAY):
        result = fn(*args, **kwargs)
    return result, out.getvalue(), err.getvalue()


def _set_links(root: Path, mode: str) -> None:
    path = root / 'fha.yaml'
    text = re.sub(r'(?m)^links:.*\n', '', path.read_text(encoding='utf-8'))
    path.write_text(text + f'\nlinks: {mode}\n', encoding='utf-8')


def _snapshot(root: Path) -> dict[str, bytes]:
    """Every file outside .cache/, by archive path."""
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob('*') if p.is_file() and '.cache' not in p.parts}


class _ArchiveCase(unittest.TestCase):

    def make_archive(self, name: str = 'archive', links: str = 'obsidian') -> Path:
        root = Path(self._tmp.name) / name
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        _set_links(root, links)
        _run(index_mod.build_index, root, load_fha_yaml(root))
        return root

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)


class SeveralPeopleTests(_ArchiveCase):

    KINDS = (
        ('timeline', views.run_timeline, [THOMAS, LOUISA, SUSAN]),
        ('draft-queue', views.run_draft_queue, [THOMAS, LOUISA, SUSAN]),
        ('sources-index', views.run_sources_index, [THOMAS, CALEB, LOUISA]),
        ('summary', views.run_summary, [THOMAS, CALEB, LOUISA]),
        ('canvas', views.run_canvas, [THOMAS, LOUISA]),
    )

    def test_several_ids_write_what_each_id_alone_writes(self):
        for links in ('obsidian', 'id'):
            together = self.make_archive(f'together-{links}', links)
            alone = self.make_archive(f'alone-{links}', links)
            for kind, fn, ids in self.KINDS:
                with self.subTest(links=links, kind=kind):
                    result, _, err = _run(fn, together, person_ids=ids)
                    self.assertEqual(result.exit_code, EXIT_CLEAN, err)
                    for pid in ids:
                        single, _, err = _run(fn, alone, pid)
                        self.assertEqual(single.exit_code, EXIT_CLEAN, err)
                    self.assertEqual(_snapshot(together), _snapshot(alone))

    def test_the_run_checks_the_index_and_builds_the_link_writer_once(self):
        root = self.make_archive()
        for kind, fn, ids in self.KINDS:
            with self.subTest(kind=kind), \
                    mock.patch.object(_lib, 'record_freshness_snapshot',
                                      wraps=_lib.record_freshness_snapshot) as fresh, \
                    mock.patch.object(_lib, 'record_manifest_is_stale',
                                      wraps=_lib.record_manifest_is_stale) as manifest, \
                    mock.patch.object(views, 'link_writer',
                                      wraps=views.link_writer) as writer:
                result, _, err = _run(fn, root, person_ids=ids)
                self.assertEqual(result.exit_code, EXIT_CLEAN, err)
                self.assertEqual(fresh.call_count, 1)
                self.assertEqual(manifest.call_count, 1)
                if kind != 'canvas':      # a canvas holds no record links
                    self.assertEqual(writer.call_count, 1)

    def test_one_id_keeps_the_single_person_output(self):
        root = self.make_archive()
        _, by_id, _ = _run(views.run_timeline, root, THOMAS)
        _, by_list, _ = _run(views.run_timeline, root, person_ids=[THOMAS])
        _, repeated, _ = _run(views.run_timeline, root, THOMAS, person_ids=[THOMAS.upper()])
        self.assertEqual(by_id, by_list)
        self.assertEqual(by_id, repeated)
        self.assertNotIn('Generated', by_id)

    def test_several_ids_name_a_stub_and_go_on(self):
        root = self.make_archive()
        result, out, err = _run(views.run_timeline, root, person_ids=[CALEB, THOMAS])
        self.assertEqual(result.exit_code, 1)
        self.assertIn('is a stub person', err)
        self.assertIn('Generated 1 timeline file(s).', out)
        self.assertEqual(result.data['skipped'], 1)

    def test_people_from_file(self):
        root = self.make_archive()
        listing = Path(self._tmp.name) / 'people.txt'
        listing.write_text(f'{THOMAS}  Thomas Edward Hartley\n\n# done later\n'
                           f'[[{LOUISA}|Louisa May Denton]], {SUSAN}\n', encoding='utf-8')
        args = views.argparse.Namespace(root=str(root), person_id=[CALEB],
                                        people_from=str(listing), all_curated=False)
        self.assertEqual(views._cli_person_ids(args), [CALEB, THOMAS, LOUISA, SUSAN])

        listing.write_text(f'{THOMAS}\nThomas Hartley\n', encoding='utf-8')
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(views._cli_person_ids(args))
        self.assertIn('line 2', err.getvalue())

    def test_command_line_takes_several_ids(self):
        root = self.make_archive()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = views.main(['--root', str(root), 'summary', THOMAS, LOUISA])
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('Checked 2 summary region(s).', out.getvalue())


class RefreshAroundTests(_ArchiveCase):

    def setUp(self):
        super().setUp()
        self.root = self.make_archive()

    def test_degrees_reach_parents_spouses_and_children_then_theirs(self):
        for degrees, expected in AROUND_THOMAS.items():
            with self.subTest(degrees=degrees):
                result, _, err = _run(views.run_refresh, self.root, around=[THOMAS],
                                      degrees=degrees, dry_run=True)
                self.assertEqual(result.exit_code, EXIT_CLEAN, err)
                self.assertEqual(set(result.data['people']), expected)
                self.assertEqual(result.data['people'][0], THOMAS)

    def test_one_degree_is_the_default(self):
        result, _, _ = _run(views.run_refresh, self.root, around=[THOMAS], dry_run=True)
        self.assertEqual(set(result.data['people']), AROUND_THOMAS[1])

    def test_dry_run_lists_people_and_views_and_writes_nothing(self):
        before = _snapshot(self.root)
        result, out, _ = _run(views.run_refresh, self.root, around=[THOMAS], dry_run=True)
        self.assertEqual(_snapshot(self.root), before)
        lines = out.splitlines()
        self.assertEqual(lines[0], 'Would refresh the views of 7 people: Thomas Edward '
                                   f'Hartley ({THOMAS}) and the close family whose pages '
                                   'show them.')
        self.assertIn(f'  {THOMAS}  Thomas Edward Hartley: timeline, draft-queue, '
                      'sources-index, summary', lines)
        self.assertIn(f'  {CALEB}  Caleb Comstock Hartley (1 step away): sources-index, '
                      'summary', lines)
        self.assertEqual(lines[-1], 'Nothing was written (--dry-run).')
        self.assertEqual(result.data['views'][CALEB], ['sources-index', 'summary'])

    def test_refresh_around_writes_what_a_full_refresh_writes_for_those_people(self):
        # id link mode: in Obsidian mode a full refresh first writes the place
        # notes the views then link to, which --around leaves for a full run.
        full = self.make_archive('full', 'id')
        _run(views.run_refresh, full)
        around = self.make_archive('around', 'id')
        result, out, err = _run(views.run_refresh, around, around=[THOMAS], degrees=2)
        self.assertEqual(result.exit_code, EXIT_CLEAN, err)
        self.assertIn('Generated', out)
        after, refreshed = _snapshot(around), _snapshot(full)
        people = AROUND_THOMAS[2]
        for path, content in after.items():
            pid = re.search(r'_(p-[0-9a-z]{10})\.md$', path)
            if pid and pid.group(1) in people and path.startswith('people/'):
                with self.subTest(path=path):
                    self.assertEqual(content, refreshed[path])
        # Someone outside the reach is not touched.
        untouched = self.make_archive('untouched', 'id')
        susan = 'people/connections/cole__susan_view_timeline_p-s5a8g87at3.md'
        self.assertEqual(after[susan], _snapshot(untouched)[susan])

    def test_one_freshness_check_and_one_link_writer(self):
        with mock.patch.object(_lib, 'record_freshness_snapshot',
                               wraps=_lib.record_freshness_snapshot) as fresh, \
                mock.patch.object(views, 'link_writer', wraps=views.link_writer) as writer:
            result, _, err = _run(views.run_refresh, self.root, around=[THOMAS], degrees=2)
        self.assertEqual(result.exit_code, EXIT_CLEAN, err)
        self.assertEqual(fresh.call_count, 1)
        self.assertEqual(writer.call_count, 1)
        # The index stayed fresh: the next views run is not refused.
        again, _, err = _run(views.run_timeline, self.root, THOMAS)
        self.assertEqual(again.exit_code, EXIT_CLEAN, err)

    def test_people_from_seeds_and_refusals(self):
        result, _, _ = _run(views.run_refresh, self.root, around=[THOMAS, SUSAN],
                            degrees=0, dry_run=True)
        self.assertEqual(result.data['people'], [THOMAS, SUSAN])
        result, _, err = _run(views.run_refresh, self.root, around=['p-zzzzzzzzzz'],
                              dry_run=True)
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertIn('is not a person in the index', err)
        result, _, err = _run(views.run_refresh, self.root, around=[THOMAS], degrees=-1)
        self.assertEqual(result.exit_code, EXIT_ERRORS)
        result, _, err = _run(views.run_refresh, self.root, dry_run=True)
        self.assertEqual(result.exit_code, EXIT_ERRORS)
        self.assertIn('--around', err)


def _tombstone(root: Path, pid: str, into: str) -> None:
    (root / 'people' / 'stubs' / f'merged__record_{pid}.md').write_text(
        f'---\nid: {pid}\nname: Merged Record\nstatus: merged\nmerged_into: {into}\n'
        f'tier: stub\n---\n\n# Merged Record\n', encoding='utf-8')


class ReviewRoundTests(_ArchiveCase):
    """The first review round's findings, one test each."""

    def setUp(self):
        super().setUp()
        self.root = self.make_archive()

    def test_a_seed_merged_twice_refreshes_the_last_survivor(self):
        _tombstone(self.root, 'p-aaaaaaaaa2', THOMAS)          # B into Thomas
        _tombstone(self.root, 'p-aaaaaaaaa1', 'p-aaaaaaaaa2')  # A into B
        _run(index_mod.build_index, self.root, load_fha_yaml(self.root))
        result, out, err = _run(views.run_refresh, self.root, around=['p-aaaaaaaaa1'],
                                degrees=0, dry_run=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN, err)
        self.assertEqual(result.data['people'], [THOMAS])
        self.assertIn(f'refreshing around {THOMAS}', out)

    def test_an_empty_people_file_writes_nothing_for_any_kind(self):
        _run(views.run_canvas, self.root, THOMAS)       # a person-centred canvas
        listing = Path(self._tmp.name) / 'empty.txt'
        listing.write_text('# nobody yet\n\n', encoding='utf-8')
        before = _snapshot(self.root)
        for kind in ('timeline', 'draft-queue', 'sources-index', 'summary', 'canvas',
                     'refresh'):
            with self.subTest(kind=kind):
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(err):
                    code = views.main(['--root', str(self.root), kind,
                                       '--people-from', str(listing)])
                self.assertNotEqual(code, EXIT_CLEAN)
                self.assertIn('has no p-ids', err.getvalue())
                self.assertEqual(_snapshot(self.root), before)
        result, _, _ = _run(views.run_canvas, self.root, person_ids=[])
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertEqual(_snapshot(self.root), before)

    def test_dry_run_meets_a_hand_written_file_as_the_run_does(self):
        timeline = next((self.root / 'people').rglob(f'*_view_timeline_{THOMAS}.md'))
        timeline.write_text('My own notes about Thomas.\n', encoding='utf-8')
        _run(index_mod.build_index, self.root, load_fha_yaml(self.root))
        before = _snapshot(self.root)
        preview, out, err = _run(views.run_refresh, self.root, around=[THOMAS],
                                 degrees=0, dry_run=True)
        self.assertEqual(_snapshot(self.root), before)
        self.assertEqual(preview.exit_code, 1)
        self.assertIn('hand-written file', err)
        self.assertEqual(preview.data['skipped'], 1)
        live, _, _ = _run(views.run_refresh, self.root, around=[THOMAS], degrees=0)
        self.assertEqual(live.exit_code, preview.exit_code)
        self.assertEqual(live.data['skipped'], preview.data['skipped'])

    def test_dry_run_warns_about_a_hand_edited_list(self):
        _run(views.run_refresh, self.root)               # stamps every region
        profile = next((self.root / 'people').rglob(f'cole__margaret_a_{"p-cd795c61e0"}.md'))
        text = profile.read_text(encoding='utf-8')
        marker = '<!-- GENERATED-BEGIN sources-index'
        at = text.index('\n', text.index(marker)) + 1
        profile.write_text(text[:at] + '- MY HAND NOTE\n' + text[at:], encoding='utf-8')
        _run(index_mod.build_index, self.root, load_fha_yaml(self.root))
        before = _snapshot(self.root)
        _, _, err = _run(views.run_refresh, self.root, around=['p-cd795c61e0'],
                         degrees=0, dry_run=True)
        self.assertEqual(_snapshot(self.root), before)
        self.assertIn('WARNING', err)
        self.assertIn('cole__margaret_a_p-cd795c61e0.md', err)

    def test_one_step_reaches_brothers_sisters_and_in_laws(self):
        ethel = 'p-c4b26bb4bc'
        result, out, _ = _run(views.run_refresh, self.root, around=[ethel], dry_run=True)
        # Her brother Calvin and sister Frances: her timeline names their
        # births, and theirs name hers.
        self.assertIn('p-fa7541e871', result.data['people'])
        self.assertIn('p-83e768cacb', result.data['people'])
        self.assertIn('brothers and sisters', out)
        # Louisa married Calvin: his parents' and sisters' timelines name her.
        result, _, _ = _run(views.run_refresh, self.root, around=[LOUISA], dry_run=True)
        for pid in (THOMAS, 'p-cd795c61e0', ethel, 'p-83e768cacb'):
            self.assertIn(pid, result.data['people'])

    def test_a_sisters_new_birth_year_reaches_her_brothers_timeline(self):
        ethel = 'p-c4b26bb4bc'
        result, _, err = _run(views.run_refresh, self.root, around=[ethel])
        self.assertEqual(result.exit_code, EXIT_CLEAN, err)
        written = {Path(c).name for c in result.changed}
        self.assertIn('hartley__thomas_edward_view_timeline_p-de957bcda1.md', written)
        siblings = {p for p in result.data['people']}
        self.assertIn('p-fa7541e871', siblings)

    def test_people_file_reads_ids_inside_file_names(self):
        listing = Path(self._tmp.name) / 'links.txt'
        listing.write_text(
            f'- [[hartley__thomas_edward_{THOMAS}|Thomas Edward Hartley]]\n'
            ' M "people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
            f'hartley__thomas_edward_{THOMAS}.md"\n'
            '- [[cole__margaret_a_p-cd795c61e0|Margaret A. Cole]]\n', encoding='utf-8')
        self.assertEqual(views._read_people_file(str(listing)),
                         [THOMAS, THOMAS, 'p-cd795c61e0'])


class ReviewRoundTwoTests(_ArchiveCase):

    def setUp(self):
        super().setUp()
        self.root = self.make_archive()

    def test_html_preview_matches_the_run_with_no_generated_views_folder(self):
        self.assertFalse((self.root / 'generated' / 'views').exists())
        for fmt in ('html', 'both'):
            with self.subTest(fmt=fmt):
                preview, _, err = _run(views.run_refresh, self.root, fmt=fmt,
                                       around=[THOMAS], degrees=0, dry_run=True)
                self.assertNotIn('no longer exists', err)
                self.assertFalse((self.root / 'generated' / 'views').exists())
                live_root = self.make_archive(f'live-{fmt}')
                live, _, err = _run(views.run_refresh, live_root, fmt=fmt,
                                    around=[THOMAS], degrees=0)
                self.assertEqual(preview.exit_code, live.exit_code, err)
                self.assertEqual(preview.exit_code, EXIT_CLEAN)

    def test_a_half_finished_merge_is_its_own_person(self):
        # merged_into: with no status: merged is not a merge yet (lint W140):
        # the index keeps the record's claims on it, so --around does too.
        (self.root / 'people' / 'stubs' / 'half__merge_p-aaaaaaaaa3.md').write_text(
            '---\nid: p-aaaaaaaaa3\nname: Half Merge\nmerged_into: '
            f'{THOMAS}\ntier: stub\n---\n\n# Half Merge\n', encoding='utf-8')
        _run(index_mod.build_index, self.root, load_fha_yaml(self.root))
        result, out, err = _run(views.run_refresh, self.root, around=['p-aaaaaaaaa3'],
                                degrees=0, dry_run=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN, err)
        self.assertEqual(result.data['people'], ['p-aaaaaaaaa3'])
        self.assertIn('W140', out)


if __name__ == '__main__':
    unittest.main()
