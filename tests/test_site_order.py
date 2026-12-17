"""Closest family first (TOOLING §12): record pages are written by distance
from the home person, which changes no page, and a preview being built can be
opened early, showing "still being built" for what is not written yet."""
from __future__ import annotations

import atexit
import contextlib
import io
import shutil
import sqlite3
import sys
import tempfile
import types
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod  # noqa: E402
import photoindex  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402
import site_journal  # noqa: E402
import site_order  # noqa: E402
import site_status  # noqa: E402
from site_equivalence import site_differences, site_files  # noqa: E402

from fha import _load_site_module  # noqa: E402

site = _load_site_module()

HOME = 'p-de957bcda1'       # site: home_person of example-archive (Thomas Hartley)
FRANCES = 'p-83e768cacb'
BEING_BUILT = 'Still being built'


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


class StepsAndOrderTests(unittest.TestCase):
    """The ordering logic alone (`site_order`)."""

    TIES = {'home': {'dad', 'mum', 'wife'}, 'dad': {'grandad'}, 'wife': {'son'},
            'cousin': {'uncle'}, 'uncle': {'grandad'}}

    def test_steps_count_family_ties_from_either_end(self):
        steps = site_order.family_steps('home', self.TIES)
        self.assertEqual(steps, {'home': 0, 'dad': 1, 'mum': 1, 'wife': 1, 'grandad': 2,
                                 'son': 2, 'uncle': 3, 'cousin': 4})

    def test_no_home_person_reaches_nobody(self):
        self.assertEqual(site_order.family_steps('', self.TIES), {})

    def test_a_home_person_with_no_ties_is_alone(self):
        self.assertEqual(site_order.family_steps('x', self.TIES), {'x': 0})

    def test_people_come_by_steps_then_id_and_strangers_last(self):
        steps = site_order.family_steps('home', self.TIES)
        ids = ['stranger', 'cousin', 'son', 'mum', 'home', 'dad', 'another', 'wife']
        self.assertEqual(site_order.closest_first(ids, steps),
                         ['home', 'dad', 'mum', 'wife', 'son', 'cousin', 'another', 'stranger'])

    def test_a_record_takes_its_closest_person(self):
        steps = site_order.family_steps('home', self.TIES)
        names = {'census': {'cousin', 'son'}, 'letter': {'dad'}, 'deed': {'cousin'},
                 'blank': set()}
        self.assertEqual(
            site_order.closest_first(['deed', 'blank', 'census', 'letter', 'nameless'],
                                     steps, names),
            ['letter', 'census', 'deed', 'blank', 'nameless'])

    def test_no_steps_is_plain_id_order(self):
        self.assertEqual(site_order.closest_first(['b', 'c', 'a'], {}), ['a', 'b', 'c'])


# One indexed copy of the example archive per test process.
_BASE: dict = {}


def _base() -> Path:
    if not _BASE:
        tmp = tempfile.TemporaryDirectory()
        atexit.register(tmp.cleanup)
        root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        cfg = load_fha_yaml(root)

        def exiftool(paths):
            # Every photo names two people, so photos show on several pages.
            return [{'SourceFile': str(p), 'Keywords': [HOME, FRANCES]} for p in paths]

        with unittest.mock.patch.object(photoindex, '_run_exiftool', exiftool):
            _quiet(index_mod.build_index, root, cfg)
            _quiet(photoindex.run_scan, root, cfg)
        _BASE['root'] = root
    return _BASE['root']


class StopAt(site_status._Quiet):
    """A watcher that asks the build to stop at the `after`-th stop point of
    stage `stage`, as `fha site --stop` would between two pages."""

    def __init__(self, stage: str, after: int = 0) -> None:
        self.target, self.after = stage, after
        self.stage, self.seen = None, 0

    def attach(self, builder) -> None:
        builder.timings.listener = self
        builder.status = self

    def stage_started(self, key: str) -> None:
        self.stage, self.seen = key, 0

    def check_stop(self) -> None:
        if self.stage != self.target:
            return
        if self.seen >= self.after:
            raise site_status.BuildStopRequested('stopped on request')
        self.seen += 1


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        shutil.copytree(_base(), self.root)
        self.out = Path(self._tmp.name) / 'site'
        self.staging = site_journal.staging_dir(self.out)

    def build(self, **kw) -> dict[str, bytes]:
        shutil.rmtree(self.out, ignore_errors=True)
        shutil.rmtree(self.staging, ignore_errors=True)
        result = _quiet(site.run_site, self.root, self.out, fresh=True, **kw)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return site_files(self.out)


class OrderChangesNoPageTests(_Case):
    """The gate: any order a build writes record pages in leaves the folder
    byte for byte the same."""

    def _in_id_order(self):
        return unittest.mock.patch.object(
            site._SiteBuilder, '_in_order', lambda self, kind, ids: sorted(ids))

    def _in_reverse_order(self):
        return unittest.mock.patch.object(
            site._SiteBuilder, '_in_order',
            lambda self, kind, ids: sorted(ids, reverse=True))

    def check(self, **kw):
        closest = self.build(**kw)
        with self._in_id_order():
            by_id = self.build(**kw)
        with self._in_reverse_order():
            backwards = self.build(**kw)
        self.assertTrue([k for k in closest if k.startswith('photos/')], 'photo pages are compared')
        self.assertEqual(site_differences(closest, by_id), [])
        self.assertEqual(site_differences(backwards, by_id), [])

    def test_the_shared_site_is_the_same_in_any_order(self):
        self.check()

    def test_the_preview_is_the_same_in_any_order(self):
        self.check(linked=True)


class WrittenClosestFirstTests(_Case):

    def test_where_photos_appear_is_gathered_in_id_order(self):
        """What the photo pages read of the record pages (where each photo
        appears) is put back in ID order, so it does not depend on which page
        was written first."""
        def rec(seen):
            return {'seen': seen}
        built_backwards = {
            'p:b': rec({'g1': ['persons/b.html']}),
            's:z': rec({'g1': ['sources/z.html', 'persons/b.html']}),
            'p:a': rec({'g1': ['persons/a.html'], 'g2': ['persons/a.html']}),
        }
        builder = types.SimpleNamespace(_leavings=built_backwards, _photo_seen_on={'old': ['x']})
        site._SiteBuilder._regather_leavings(builder)
        self.assertEqual(builder._photo_seen_on, {
            'g1': ['sources/z.html', 'persons/b.html', 'persons/a.html'],
            'g2': ['persons/a.html']})

    def test_a_source_names_its_listed_people_as_well_as_its_claims(self):
        """A record not yet worked through names the home person only in its
        `people:` list: it still counts as naming him, so it comes early."""
        conn = sqlite3.connect(':memory:')
        conn.executescript(
            'CREATE TABLE claims(id TEXT, source_id TEXT, place_id TEXT);'
            'CREATE TABLE claim_persons(claim_id TEXT, person_id TEXT);'
            'CREATE TABLE source_people(source_id TEXT, person_id TEXT);'
            "INSERT INTO claims VALUES ('c-aaaaaaaaaa', 's-aaaaaaaaaa', NULL);"
            "INSERT INTO claim_persons VALUES ('c-aaaaaaaaaa', 'p-bbbbbbbbbb');"
            "INSERT INTO source_people VALUES ('s-cccccccccc', 'p-aaaaaaaaaa');")
        builder = types.SimpleNamespace(conn=conn)
        names = site._SiteBuilder._names_on_records(builder, 's')
        self.assertEqual(names, {'s-aaaaaaaaaa': {'p-bbbbbbbbbb'},
                                 's-cccccccccc': {'p-aaaaaaaaaa'}})

    def test_person_pages_go_by_steps_from_the_home_person(self):
        seen: list[tuple[str, float]] = []
        real = site._SiteBuilder.build_person_page

        def watch(builder, pid):
            seen.append((pid, builder._family_steps().get(pid, site_order.UNREACHED)))
            return real(builder, pid)
        with unittest.mock.patch.object(site._SiteBuilder, 'build_person_page', watch):
            self.build()
        self.assertGreater(len(seen), 5)
        self.assertEqual(seen[0], (HOME, 0), 'the home person is written first')
        steps = [s for _pid, s in seen]
        self.assertEqual(steps, sorted(steps), 'nearer family never waits for farther')
        self.assertIn(1, steps, 'the home person has family one step away')


class EarlyLookTests(_Case):

    def stop_in_persons(self, pages: int, **kw) -> None:
        with self.assertRaises(KeyboardInterrupt):
            _quiet(site.run_site, self.root, self.out, status=StopAt('persons', pages + 1), **kw)
        self.assertTrue(self.staging.is_dir())

    def html(self, folder: Path) -> dict[str, str]:
        return {p.relative_to(folder).as_posix(): p.read_text(encoding='utf-8')
                for p in folder.rglob('*.html')}

    def test_a_preview_being_built_shows_still_being_built_for_the_rest(self):
        self.stop_in_persons(5, linked=True)
        pages = self.html(self.staging)
        waiting = sorted(k for k, v in pages.items() if BEING_BUILT in v)
        self.assertIn('index.html', waiting)
        people = [k for k in pages if k.startswith('persons/')]
        done = [k for k in people if k not in waiting]
        self.assertTrue([k for k in people if k in waiting], 'someone is still waiting')
        self.assertEqual(len(done), 5, 'the first five person pages are real')
        self.assertIn(f'persons/{HOME}.html', done)
        self.assertNotIn(f'persons/{HOME}.html', pages['index.html'], 'no link to the home person (#851)')
        self.assertNotIn('is ready', pages['index.html'], 'person pages come after sources')
        self.assertTrue(any(k.startswith('places/') for k in waiting), 'places come after people')

    def test_pages_written_for_real_are_not_read_back(self):
        """Clearing leftover placeholders reads nothing back once every page
        has been written (a big archive has thousands of pages)."""
        reads: list[str] = []
        real_read = Path.read_text
        real_clear = site._SiteBuilder._clear_placeholders

        def spy_read(path, *a, **kw):
            reads.append(str(path))
            return real_read(path, *a, **kw)

        def clear(builder):
            with unittest.mock.patch.object(Path, 'read_text', spy_read):
                return real_clear(builder)
        with unittest.mock.patch.object(site._SiteBuilder, '_clear_placeholders', clear):
            self.build(linked=True)
        self.assertEqual([r for r in reads if r.endswith('.html')], [])

    def test_the_shared_site_never_shows_a_half_built_page(self):
        self.stop_in_persons(5)
        self.assertFalse(any(BEING_BUILT in v for v in self.html(self.staging).values()))

    def test_a_finished_preview_keeps_no_placeholder(self):
        files = self.build(linked=True)
        self.assertTrue(files)
        self.assertFalse([k for k, v in files.items() if k.endswith('.html')
                          and BEING_BUILT.encode() in v])

    def test_a_carried_on_preview_keeps_no_placeholder_and_is_the_same(self):
        self.stop_in_persons(4, linked=True)
        result = _quiet(site.run_site, self.root, self.out, linked=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        got = site_files(self.out)
        self.assertFalse([k for k, v in got.items() if k.endswith('.html')
                          and BEING_BUILT.encode() in v])
        self.assertEqual(site_differences(got, self.build(linked=True)), [])

    def test_the_status_view_names_the_file_to_open(self):
        reporter = site_status.StatusReporter(self.root, mode='linked', view='none',
                                              ticker=False)
        reporter.early_look(self.root / 'generated' / 'site.building' / 'index.html')
        status = reporter.snapshot()
        self.assertTrue(status['early_look'].endswith('site.building/index.html'))
        text = '\n'.join(site_status.render_view(status, now=status['updated']))
        self.assertIn('Open while it builds', text)
        self.assertIn('site.building/index.html', text)


if __name__ == '__main__':
    unittest.main()
