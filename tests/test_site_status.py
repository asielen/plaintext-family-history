"""
test_site_status.py: the site build's status file and the one-screen view
(TOOLING §12, "Progress").

The view is drawn by one pure function from the status file's contents, so
these tests compare its text: a normal build, a first build, a stall, the
picture helpers stopping, a finish with notes, a narrow window and colour off.
Also `fha site --status` on a finished, a running and a dead build; the lines
a build prints when output is not a terminal; and that a build with the
reporter on writes the same pages as one without.
"""

import argparse
import contextlib
import filecmp
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import site_status as ss  # noqa: E402
import example_site as example  # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_status_tests', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_status_tests'] = site
_spec.loader.exec_module(site)

T = time.mktime((2026, 12, 10, 19, 27, 0, 0, 0, -1))   # 7:27 PM, whatever the time zone
NOW = T + 9000
ANSI = re.compile(r'\x1b\[[0-9;]*m')


def group(name, state, done=0, expected=None, seconds=0, left=None, estimated=False):
    return {'name': name, 'state': state, 'done': done, 'expected': expected,
            'estimated': estimated, 'seconds': seconds, 'left': left}


def status(**over):
    """The owner's example from TOOLING: person pages 4,502 of 6,410."""
    base = {
        'version': 1, 'state': 'running', 'pid': 4242, 'command': 'fha site',
        'mode': 'standalone', 'title': 'Family site', 'kind': 'full build',
        'started': T, 'updated': NOW, 'percent': 58, 'finish': T + 4 * 3600 + 13 * 60,
        'groups': [group('Getting ready', 'done', 0, None, 23),
                   group('Source pages', 'done', 9369, 9369, 54),
                   group('Person pages', 'running', 4502, 6410, 3000, left=3300),
                   group('Place and family pages', 'waiting'),
                   group('Photo pages', 'waiting', 0, 21700, estimated=True),
                   group('Lists, charts, search', 'waiting')],
        'now': 'Margaret Hartley', 'stall_what': 'Margaret Hartley', 'stall_detail': '',
        'last_progress': NOW - 2, 'pace': 33,
        'pictures': {'made': 7412, 'reused': 7622, 'failed': 0}, 'notes': 3,
        'attention': None, 'summary': None,
    }
    base.update(over)
    return base


def view(st, **kw):
    return '\n'.join(ss.render_view(st, now=kw.pop('now', NOW), **kw))


class ViewText(unittest.TestCase):
    maxDiff = None

    def test_normal(self):
        self.assertEqual(view(status()), '\n'.join([
            ' Family site · full build                    started 7:27 PM',
            ' ██████████████████░░░░░░░░░░░░░  58%    done about 11:40 PM',
            '',
            '  ✓ Getting ready                                       0:23',
            '  ✓ Source pages           9,369                        0:54',
            '  ▸ Person pages           4,502 of 6,410        55 min left',
            '    Place and family pages',
            '    Photo pages            about 21,700',
            '    Lists, charts, search',
            '',
            ' Now: Margaret Hartley                     33 pages a minute',
            ' Pictures: 7,412 made, 7,622 reused',
            '',
            ' Nothing needs you. 3 notes saved for the end.',
        ]))

    def test_first_build_has_no_percent_or_finish(self):
        text = view(status(percent=None, finish=None, pace=None))
        self.assertIn(' First build, estimating.', text)
        self.assertNotIn('%', text)
        self.assertNotIn('done about', text)
        self.assertNotIn('a minute', text)

    def test_a_stall_says_what_it_is_on(self):
        text = view(status(last_progress=NOW - 70,
                           stall_detail='a very large scan, 143 megapixels'))
        self.assertIn(' Still on a very large scan, 143 megapixels, 1:10 so far', text)
        self.assertNotIn('Now:', text)
        # With no detail, the record's name stands in.
        self.assertIn(' Still on Margaret Hartley, 1:10 so far',
                      view(status(last_progress=NOW - 70)))
        # Under a minute is not a stall.
        self.assertIn('Now: Margaret Hartley', view(status(last_progress=NOW - 59)))

    def test_helpers_stopped_is_the_one_line_that_asks(self):
        sentence = ss.attention_sentence('helpers', finish=T + 5 * 3600)
        text = view(status(attention={'kind': 'helpers', 'text': sentence}))
        lines = text.split('\n')
        self.assertLessEqual(len(lines), 14)
        self.assertEqual(lines[-2:], [' The picture helpers stopped, so pictures now take longer.',
                                      ' Done about 12:27 AM.'])
        self.assertNotIn('Nothing needs you', text)

    def test_narrow_window(self):
        lines = ss.render_view(status(), now=NOW, width=40)
        self.assertEqual('\n'.join(lines), '\n'.join([
            ' Family site · full build',
            ' ██████░░░░░  58%    done about 11:40 PM',
            '  ✓ Getting ready                   0:23',
            '  ✓ Source pages           9,369    0:54',
            '  ▸ Person pages             55 min left',
            '    Place and family pages',
            '    Photo pages            about 21,700',
            '    Lists, charts, search',
            '',
            ' Now: Margaret Hartley 33 pages a minute',
            ' Pictures: 7,412 made, 7,622 reused',
            '',
            ' Nothing needs you. 3 notes saved for',
            ' the end.',
        ]))
        for width in (30, 40, 50, 60, 80):
            got = ss.render_view(status(), now=NOW, width=width)
            self.assertLessEqual(len(got), 14, width)
            self.assertTrue(all(len(line) <= min(60, width) for line in got), width)

    def test_colour_off_is_the_same_words(self):
        plain = ss.render_view(status(), now=NOW, color=False)
        coloured = ss.render_view(status(), now=NOW, color=True)
        self.assertFalse(any('\x1b' in line for line in plain))
        self.assertTrue(any('\x1b' in line for line in coloured))
        self.assertEqual([ANSI.sub('', line) for line in coloured], plain)

    def test_a_terminal_that_cannot_draw_blocks_gets_plain_characters(self):
        text = view(status(), unicode=False)
        self.assertEqual(text.split('\n')[1],
                         ' ##################-------------  58%    done about 11:40 PM')
        self.assertIn('  * Getting ready', text)
        self.assertIn('  > Person pages', text)
        self.assertIn(' Family site - full build', text)
        self.assertTrue(text.isascii())

    def test_the_view_leaves_out_what_it_should(self):
        text = view(status())
        for left_out in ('p-', 's-', '.html', 'MB', 'queries', 'helper'):
            self.assertNotIn(left_out, text)

    def test_finished_with_notes(self):
        done = status(state='finished', percent=100, finish=None, pace=None, summary={
            'seconds': 11500, 'pages': 50000,
            'slowest': {'group': 'Person pages', 'seconds': 7000},
            'notes': ['3 photos are left off the shared site.', 'A scan could not be read.'],
            'log': '.cache/site-builds/last-build.log', 'open': 'generated/site/index.html'})
        self.assertEqual('\n'.join(ss.render_summary(done)), '\n'.join([
            'Done. Family site built, full build.',
            '50,000 pages in 3 h 12 min.',
            'Pictures: 7,412 made, 7,622 reused.',
            'The longest part was Person pages, 1 h 57 min.',
            '',
            '2 notes to look at when you have time:',
            '- 3 photos are left off the shared site.',
            '- A scan could not be read.',
            'Details: .cache/site-builds/last-build.log',
            'Open: generated/site/index.html',
        ]))

    def test_finished_with_no_notes(self):
        done = status(state='finished', summary={
            'seconds': 42, 'pages': 119, 'slowest': None, 'notes': [],
            'log': '.cache/site-builds/last-build.log', 'open': 'generated/site/index.html'},
            pictures={'made': 0, 'reused': 0, 'failed': 0})
        text = '\n'.join(ss.render_summary(done))
        self.assertIn('119 pages in 42 seconds.', text)
        self.assertIn('Nothing needs you.', text)
        self.assertNotIn('longest part', text)

    LEFT_OUT = ['Family calendar: off. Turn it on with `fha site set calendar true`.',
                "What's new: off. Turn it on with `fha site set whats_new true`."]

    def finished(self, **summary) -> list[str]:
        return ss.render_summary(status(
            state='finished', pictures={'made': 0, 'reused': 0, 'failed': 0},
            summary={'seconds': 42, 'pages': 119, 'slowest': None, 'log': 'the.log',
                     'open': 'generated/site/index.html', **summary}))

    def test_pages_left_out_leave_the_all_clear_and_have_their_own_block(self):
        self.assertEqual(self.finished(notes=[], left_out=self.LEFT_OUT), [
            'Done. Family site built, full build.',
            '119 pages in 42 seconds.',
            'Nothing needs you.',
            '',
            'Pages not built:',
            '- Family calendar: off. Turn it on with `fha site set',
            '  calendar true`.',
            "- What's new: off. Turn it on with `fha site set whats_new",
            '  true`.',
            'Details: the.log',
            'Open: generated/site/index.html',
        ])

    def test_pages_left_out_take_no_room_from_the_notes(self):
        notes = [f'Note number {i}.' for i in range(1, 8)]
        got = self.finished(notes=notes, left_out=self.LEFT_OUT)
        without = self.finished(notes=notes)
        self.assertIn('7 notes to look at when you have time:', got)
        self.assertIn('- Note number 6.', got)
        self.assertIn('  and 1 more, in the log.', got)
        at = got.index('Pages not built:')
        self.assertEqual(got[:at - 1], without[:-2])
        self.assertIn('calendar true', '\n'.join(got[at:]))
        self.assertIn("What's new", '\n'.join(got[at:]))

    def test_pictures_group_shows_when_it_has_work(self):
        st = status(groups=[group('Getting ready', 'done', 0, None, 23),
                            group('Pictures', 'running', 100, 500, 40, left=160),
                            group('Source pages', 'waiting', 0, 9369)]
                    + [group(n, 'waiting') for n in ss.GROUPS[3:]])
        lines = ss.render_view(st, now=NOW)
        self.assertLessEqual(len(lines), 14)
        self.assertIn('  ▸ Pictures               100 of 500             3 min left', lines)


class Reporter(unittest.TestCase):
    """The reporter turns the build's calls into the status file."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.now = 1000.0

    def clock(self):
        return self.now

    def reporter(self, **kw):
        kw.setdefault('mode', 'standalone')
        kw.setdefault('view', 'none')
        kw.setdefault('ticker', False)
        return ss.StatusReporter(self.root, clock=self.clock, **kw)

    def write_history(self, persons_secs=1000.0, persons_pages=100, passes=1):
        path = self.root / ss.TIMINGS_FILE.with_name('last-full-timings-standalone.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'mode': 'standalone', 'full': True, 'passes': passes, 'phases': {
            'ready': {'group': 'Getting ready', 'seconds': 100.0 * passes, 'pages': 0},
            'sources': {'group': 'Source pages', 'seconds': 100.0 * passes, 'pages': 100 * passes},
            'persons': {'group': 'Person pages', 'seconds': persons_secs * passes,
                        'pages': persons_pages * passes},
            'shared': {'group': 'Lists, charts, search', 'seconds': 100.0 * passes, 'pages': 10 * passes},
        }}), encoding='utf-8')

    def test_nothing_is_written_until_a_stage_starts(self):
        rep = self.reporter()
        rep.finish('failed')
        self.assertFalse((self.root / ss.STATUS_FILE).exists())

    def test_first_build_writes_counts_without_a_percent(self):
        rep = self.reporter()
        rep.stage_started('ready')
        rep.expect('persons', 3)
        rep.stage_started('persons')
        rep.unit_started('Margaret Hartley')
        rep.unit_done()
        self.now += 5
        data = rep.snapshot()
        self.assertTrue(data['percent'] is None and data['finish'] is None)
        person = next(g for g in data['groups'] if g['name'] == 'Person pages')
        self.assertEqual((person['state'], person['done'], person['expected']), ('running', 1, 3))
        self.assertEqual(data['pid'], __import__('os').getpid())
        self.assertNotIn('Pictures', [g['name'] for g in data['groups']])
        # Written whole, in the cache, and readable.
        rep.flush(force=True)
        self.assertEqual(ss.read_status(self.root)['pid'], data['pid'])
        self.assertFalse((self.root / ss.STATUS_FILE).with_name('status.json.tmp').exists())

    def test_percent_is_of_expected_time_from_the_last_full_build(self):
        # History: persons took 1000 s for 100 pages. This build has 200 to
        # build, so it should take 2000 s; ready and sources are the same.
        self.write_history()
        rep = self.reporter()
        rep.expect('sources', 100)
        rep.expect('persons', 200)
        rep.stage_started('ready')
        self.now += 100
        rep.stage_started('sources')
        self.now += 100
        rep.stage_started('persons')
        for _ in range(100):                      # half the person pages
            rep.unit_started('x')
            rep.unit_done()
        data = rep.snapshot()
        # expected total 100 + 100 + 2000 + 100 = 2300; done 100 + 100 + 1000.
        self.assertEqual(data['percent'], 52)

    def test_estimate_divides_by_passes(self):
        self.write_history(passes=2)   # two passes of 1000 s are 1000 s a pass
        rep = self.reporter()
        rep.expect('persons', 100)
        rep.stage_started('persons')
        self.assertEqual(rep.estimate['persons']['seconds'], 1000.0)
        self.assertEqual(rep.estimate['persons']['pages'], 100.0)

    def test_finish_is_a_clock_time_from_the_recent_pace(self):
        self.write_history()
        rep = self.reporter()
        rep.expect('sources', 100)
        rep.expect('persons', 100)
        rep.stage_started('persons')
        for _ in range(7):
            self.now += 60
            for _ in range(10):
                rep.unit_started('x')
                rep.unit_done()
            data = rep.snapshot()
        self.assertIsNotNone(data['finish'])
        self.assertGreater(data['finish'], self.now)
        self.assertEqual(data['pace'], 10)

    def test_now_changes_at_most_once_a_second(self):
        rep = self.reporter()
        rep.stage_started('persons')
        rep.unit_started('Ann Hartley')
        self.assertEqual(rep.snapshot()['now'], 'Ann Hartley')
        rep.unit_started('Bob Hartley')
        self.now += 0.4
        self.assertEqual(rep.snapshot()['now'], 'Ann Hartley')     # too soon to change
        self.now += 0.7
        self.assertEqual(rep.snapshot()['now'], 'Bob Hartley')

    def test_helpers_stopped_asks_for_attention(self):
        rep = self.reporter()
        rep.stage_started('persons')
        rep.attention('helpers')
        att = rep.snapshot()['attention']
        self.assertEqual(att['kind'], 'helpers')
        self.assertIn('helpers stopped', att['text'])

    def test_low_disk_asks_for_attention(self):
        rep = self.reporter()
        rep.stage_started('persons')
        self.now += 11
        with mock.patch.object(ss.shutil, 'disk_usage', return_value=mock.Mock(free=1000)):
            self.assertEqual(rep.snapshot()['attention']['kind'], 'disk')

    def test_finish_writes_the_summary_and_100_percent(self):
        self.write_history()
        rep = self.reporter(out_dir=self.root / 'generated' / 'site')
        rep.expect('persons', 100)
        rep.stage_started('ready')
        rep.stage_started('persons')
        self.now += 50
        rep.picture('made')
        rep.finish('finished', pages=123, notes=['One note.'])
        data = ss.read_status(self.root)
        self.assertEqual((data['state'], data['percent']), ('finished', 100))
        self.assertEqual(data['summary']['pages'], 123)
        self.assertEqual(data['summary']['notes'], ['One note.'])
        self.assertEqual(data['summary']['open'], 'generated/site/index.html')
        self.assertEqual(data['summary']['slowest']['group'], 'Person pages')
        self.assertTrue(all(g['state'] == 'done' for g in data['groups']))

    def test_a_stopped_build_says_so(self):
        rep = self.reporter()
        rep.stage_started('persons')
        rep.finish('stopped')
        data = ss.read_status(self.root)
        self.assertEqual(data['state'], 'stopped')
        # A stopped full build is carried on by the next one (its journal).
        self.assertIn('The build stopped during Person pages. Run `fha site` to carry on from '
                      'where it stopped.', data['attention']['text'])

    def test_a_stopped_quick_build_says_build_again(self):
        """A quick build writes in place and keeps no journal to carry on
        from: the next build is a whole one."""
        rep = self.reporter()
        rep.set_kind('quick build')
        rep.stage_started('persons')
        rep.finish('stopped')
        text = ss.read_status(self.root)['attention']['text']
        self.assertIn('Run `fha site` to build again.', text)
        self.assertNotIn('carry on', text)

    def test_a_group_with_no_records_in_a_quick_build_is_left_out(self):
        rep = self.reporter()
        rep.expect('sources', 0)
        rep.stage_started('sources')
        # While it is the group being built it always shows.
        self.assertIn('Source pages', [g['name'] for g in rep.snapshot()['groups']])
        rep.stage_started('persons')
        names = [g['name'] for g in rep.snapshot()['groups']]
        self.assertNotIn('Source pages', names)
        self.assertIn('Getting ready', names)
        self.assertIn('Lists, charts, search', names)

    def test_the_running_group_is_never_hidden_or_called_getting_ready(self):
        # A quick build whose history had no photo pages, now on photos.
        self.write_history()
        rep = self.reporter()
        rep.stage_started('galleries')
        groups = rep.snapshot()['groups']
        running = [g['name'] for g in groups if g['state'] == 'running']
        self.assertEqual(running, ['Photo pages'])
        self.assertTrue(ss.render_line(rep.snapshot()).startswith('Photo pages'))

    def test_two_writers_never_leave_an_unreadable_status(self):
        rep = self.reporter(ticker=False)
        rep.stage_started('persons')
        bad = []
        # Each round the two writers and the reader start together (the
        # barrier is the ready mark), so every read meets the swaps of that
        # round's two writes. Writers that rewrote the file nonstop meant a
        # read on Windows, which cannot open the file while it is being
        # swapped in, met a new swap at each of its tries, and on a busy
        # machine (slower swaps) ran out of tries with nothing wrong.
        rounds = 400
        start = threading.Barrier(3, timeout=60)

        def write():
            for _ in range(rounds):
                start.wait()
                rep.flush(force=True)

        writers = [threading.Thread(target=write) for _ in range(2)]
        for t in writers:
            t.start()
        for _ in range(rounds):
            start.wait()
            data, problem = ss.read_status_checked(self.root)
            if problem == 'unreadable':
                bad.append(problem)
        for t in writers:
            t.join()
        self.assertEqual(bad, [])
        # And once both have finished, the file they left reads whole.
        self.assertEqual(ss.read_status_checked(self.root)[1], None)

    def test_pictures_group_appears_once_it_is_told_of_work(self):
        rep = self.reporter()
        rep.expect('pictures', 500)
        rep.stage_started('ready')
        names = [g['name'] for g in rep.snapshot()['groups']]
        self.assertEqual(names[:2], ['Getting ready', 'Pictures'])


class FrozenConsole(unittest.TestCase):
    """A console frozen by a mouse selection must not freeze the build or
    stop its status file. Nothing here calls `flush` by hand: the real
    ticker and draw threads run."""

    def frozen(self, gate):
        class Frozen(io.StringIO):
            encoding = 'utf-8'

            def write(self, text):
                gate.wait(30)
                return len(text)
        return Frozen()

    def test_a_blocked_draw_slows_nothing_and_the_file_keeps_moving(self):
        gate = threading.Event()
        with tempfile.TemporaryDirectory() as tmp,                 mock.patch.object(ss, 'DRAW_EVERY', 0.05), mock.patch.object(ss, 'WRITE_EVERY', 0.05):
            root = Path(tmp)
            rep = ss.StatusReporter(root, mode='standalone', view='screen',
                                    stream=self.frozen(gate), ticker=True)
            rep.stage_started('persons')
            time.sleep(0.3)                        # the draw thread is now stuck in write
            first = ss.read_status(root)['updated']
            began = time.perf_counter()
            for _ in range(100):
                rep.unit_started('x')
                rep.unit_done()
            took = time.perf_counter() - began
            until = time.monotonic() + 10        # a busy computer writes later
            while ((later := ss.read_status(root)['updated']) <= first + 0.2
                   and time.monotonic() < until):
                time.sleep(0.05)
            gate.set()
            rep.finish('finished', pages=1)
        self.assertLess(took, 5)                   # a build held up would wait 30 seconds
        self.assertGreater(later, first + 0.2)

    def test_finish_ends_even_if_the_draw_is_stuck(self):
        gate = threading.Event()
        with tempfile.TemporaryDirectory() as tmp,                 mock.patch.object(ss, 'DRAW_EVERY', 0.05), mock.patch.object(ss, 'JOIN_WAIT', 0.2):
            root = Path(tmp)
            rep = ss.StatusReporter(root, mode='standalone', view='screen',
                                    stream=self.frozen(gate), ticker=True)
            rep.stage_started('persons')
            time.sleep(0.3)
            began = time.perf_counter()
            threading.Timer(0.5, gate.set).start()   # the selection is let go
            rep.finish('finished', pages=1)
            self.assertLess(time.perf_counter() - began, 3.0)
            self.assertEqual(ss.read_status(root)['state'], 'finished')

    def test_a_stuck_frame_never_lands_on_top_of_the_summary(self):
        gate = threading.Event()
        writes = []

        class DrawFrozen(io.StringIO):
            encoding = 'utf-8'

            def write(self, text):
                drawing = threading.current_thread().name == 'fha-site-draw'
                if drawing:
                    gate.wait(5)
                writes.append(drawing)
                return len(text)

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(ss, 'DRAW_EVERY', 0.05), mock.patch.object(ss, 'JOIN_WAIT', 0.2):
            rep = ss.StatusReporter(Path(tmp), mode='standalone', view='screen',
                                    stream=DrawFrozen(), ticker=True)
            rep.stage_started('persons')
            time.sleep(0.3)                          # the draw thread is stuck in write
            threading.Timer(0.6, gate.set).start()   # let go after finish gave up waiting
            rep.finish('finished', pages=1)
            time.sleep(1.0)                          # room for a late frame to land
        self.assertIn(True, writes)
        self.assertFalse(writes[-1], 'an old frame was written after the summary')


class Stale(unittest.TestCase):
    def test_a_status_not_rewritten_for_two_minutes_has_stopped_whoever_has_its_pid(self):
        st = status(updated=NOW)
        self.assertEqual(ss.effective_status(st, alive=True, now=NOW + 60)['state'], 'running')
        gone = ss.effective_status(st, alive=True, now=NOW + 200)
        self.assertEqual(gone['state'], 'stopped')
        self.assertIn('Run `fha site` to carry on from where it stopped',
                      gone['attention']['text'])

    def test_an_unreadable_status_is_not_called_no_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ss.STATUS_FILE).parent.mkdir(parents=True)
            (root / ss.STATUS_FILE).write_text('{"version": 1, "sta', encoding='utf-8')
            out = io.StringIO()
            ss.cmd_status(root, out)
            self.assertIn("Can't read", out.getvalue())
            self.assertNotIn('No site build', out.getvalue())


class TheEnd(unittest.TestCase):
    def test_the_window_title_is_reset_when_the_view_goes(self):
        out = io.StringIO()
        d = ss.Drawer(out)
        d.draw(['a', 'b'], 'Family site 58%')
        d.clear('fha site: done')
        self.assertTrue(out.getvalue().endswith('\x1b]0;fha site: done\x07'))

    def test_every_warning_is_shown_whole_in_the_summary(self):
        long = 'Look through the pictures on page ' + 'x ' * 150 + 'before you share.'
        warnings = [long] + [f'Warning number {i}.' for i in range(8)]
        st = status(state='finished', summary={
            'seconds': 5, 'pages': 1, 'slowest': None, 'notes': ['A note.'],
            'warnings': warnings, 'log': ss.LOG_FILE.as_posix(), 'open': ''})
        text = ' '.join('\n'.join(ss.render_summary(st)).split())
        self.assertIn('9 warnings to look at before you share:', text)
        self.assertIn('before you share.', text)
        self.assertIn('Warning number 7.', text)
        self.assertNotIn('...', text)


class NotATerminal(unittest.TestCase):
    """One line as each group starts and one a minute, in the view's words."""

    def test_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = [1000.0]
            out = io.StringIO()
            rep = ss.StatusReporter(Path(tmp), view='lines', stream=out, ticker=False,
                                    clock=lambda: now[0])
            rep.expect('sources', 4)
            rep.stage_started('ready')
            now[0] += 5
            rep.stage_started('sources')
            rep.unit_started('A')
            rep.unit_done()
            now[0] += 30
            rep.flush()
            self.assertEqual(len(out.getvalue().splitlines()), 2)     # no minute passed yet
            now[0] += 40
            rep.flush()
            now[0] += 10
            rep.flush()                                               # still the same minute
            rep.stage_started('persons')
            rep.finish('finished', pages=9)
            self.assertEqual(out.getvalue().splitlines(), [
                'Getting ready (first build, estimating)',
                'Source pages: 0 of 4 (first build, estimating)',
                'Source pages: 1 of 4 (first build, estimating)',     # the minute's line
                'Person pages (first build, estimating)',
            ])

    def test_quiet_prints_nothing_but_still_writes_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            rep = ss.StatusReporter(Path(tmp), view='none', stream=out, ticker=False)
            rep.stage_started('ready')
            rep.finish('finished', pages=1)
            self.assertEqual(out.getvalue(), '')
            self.assertEqual(ss.read_status(Path(tmp))['state'], 'finished')


class StatusCommand(unittest.TestCase):
    """`fha site --status` reads only the status file."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        (self.root / 'fha.yaml').write_text('root_person: p-x\n', encoding='utf-8')

    def put(self, data):
        ss.write_json_atomically(self.root / ss.STATUS_FILE, data)

    def run_status(self, **flags):
        args = argparse.Namespace(root=str(self.root), status=True, watch=False, **flags)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = site._cmd_site(args)
        return code, out.getvalue()

    def test_no_build_yet(self):
        code, text = self.run_status()
        self.assertEqual(code, 0)
        self.assertIn('No site build has run in this archive yet', text)

    def test_finished(self):
        self.put(status(state='finished', percent=100, summary={
            'seconds': 90, 'pages': 7, 'slowest': None, 'notes': [],
            'log': ss.LOG_FILE.as_posix(), 'open': 'generated/site/index.html'}))
        code, text = self.run_status()
        self.assertEqual(code, 0)
        self.assertIn('Done. Family site built, full build.', text)
        self.assertIn('Open: generated/site/index.html', text)

    def test_a_build_stopped_for_privacy_says_so_and_what_to_run(self):
        rep = ss.StatusReporter(self.root, command='fha site', view='none', ticker=False)
        rep.stage_started('ready')
        rep.finish('failed', reason='made-private', index_first=True)
        text = ' '.join(self.run_status()[1].split())
        self.assertIn('The build stopped to protect your privacy', text)
        self.assertIn('Run `fha index`, then `fha site`, to build the site', text)
        self.assertNotIn('error', text)

    def test_running_with_its_process_alive(self):
        self.put(status(last_progress=time.time(), updated=time.time()))
        with mock.patch.object(ss, 'pid_alive', return_value=True):
            code, text = self.run_status()
        self.assertEqual(code, 0)
        self.assertIn(' Person pages           4,502 of 6,410        55 min left', text)
        self.assertIn('Now: Margaret Hartley', text)

    def test_running_but_its_process_is_gone_reads_as_stopped(self):
        self.put(status())
        with mock.patch.object(ss, 'pid_alive', return_value=False):
            code, text = self.run_status()
        self.assertEqual(code, 0)
        self.assertIn('The build stopped during Person pages. Run `fha site` to carry on from '
                      'where it stopped.', ' '.join(text.split()))
        self.assertNotIn('Nothing needs you', text)

    def test_status_does_not_take_the_long_run_lock(self):
        lock = self.root / '.cache' / 'heavy-run.lock'
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({'command': 'fha site', 'pid': 1, 'started': '2026-12-10T19:27:00'}),
                        encoding='utf-8')
        self.put(status(updated=time.time()))
        with mock.patch.object(ss, 'pid_alive', return_value=True):
            code, text = self.run_status()
        self.assertEqual(code, 0)
        self.assertIn('Family site', text)

    def test_watch_off_a_terminal_prints_once(self):
        self.put(status(updated=time.time()))
        out = io.StringIO()
        with mock.patch.object(ss, 'pid_alive', return_value=True):
            self.assertEqual(ss.cmd_watch(self.root, out), 0)    # StringIO is not a terminal
        self.assertIn('Person pages', out.getvalue())

    def test_status_during_a_swap_never_says_there_is_no_build(self):
        # A build rewrites its status file every few seconds. On Windows a
        # read that lands mid-swap could find the file locked or briefly
        # missing, and `fha site --status` said no build had ever run, while
        # the swap itself could be refused by the read and the build's write
        # lost. Here a writer swaps the file nonstop while `--status`'s read
        # (the one `--watch` and `--stop` use too) runs over and over.
        self.put(status(updated=time.time()))
        stop = threading.Event()
        writes, lost = [], []

        def write():
            while not stop.is_set():
                ok = ss.write_json_atomically(self.root / ss.STATUS_FILE,
                                              status(updated=time.time()))
                (writes if ok else lost).append(1)

        writer = threading.Thread(target=write)
        bad, reads = [], 0
        writer.start()
        try:
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                data, problem = ss.read_status_checked(self.root)
                reads += 1
                if problem is not None or data.get('state') != 'running':
                    bad.append(problem)
                time.sleep(0.001)   # `--watch` reads once a second; this is far harder
        finally:
            stop.set()
            writer.join()
        self.assertGreater(reads, 50)
        self.assertEqual((bad[:3], len(lost)), ([], 0),
                         f'{len(bad)} of {reads} reads went wrong; '
                         f'{len(lost)} of {len(writes) + len(lost)} writes lost to a read')

    def test_a_file_gone_or_locked_for_a_moment_still_reads_as_the_build(self):
        # What Windows shows a read that lands mid-swap, made certain: the
        # file is missing at the first look and refused at the second.
        self.put(status(updated=time.time()))
        real = Path.read_text
        hiccups = [FileNotFoundError(2, 'swapping'), PermissionError(13, 'swapping')]

        def read_text(path, *a, **k):
            if path.name == 'status.json' and hiccups:
                raise hiccups.pop(0)
            return real(path, *a, **k)

        out = io.StringIO()
        with mock.patch.object(Path, 'read_text', read_text), \
                mock.patch.object(ss, 'pid_alive', return_value=True):
            ss.cmd_status(self.root, out)
        self.assertIn('Person pages', out.getvalue())
        self.assertNotIn('No site build', out.getvalue())

    def test_a_folder_with_no_status_file_says_no_build_without_waiting(self):
        (self.root / ss.STATUS_FILE).parent.mkdir(parents=True)
        began = time.monotonic()
        self.assertEqual(ss.read_status_checked(self.root), (None, 'missing'))
        self.assertLess(time.monotonic() - began, 1.0)
        # No site-builds folder at all: the answer comes at once.
        shutil.rmtree(self.root / ss.STATUS_FILE.parent)
        began = time.monotonic()
        self.assertEqual(ss.read_status_checked(self.root), (None, 'missing'))
        self.assertLess(time.monotonic() - began, 0.2)

    def test_status_and_watch_exclude_each_other(self):
        parser = argparse.ArgumentParser()
        site._add_site_args(parser)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(['--status', '--watch'])


class CommandLine(unittest.TestCase):
    """`fha site` itself: what it prints, and the log it leaves."""

    def build(self, name, **flags):
        root = example._archive()
        out = root.parent / name
        args = argparse.Namespace(root=str(root), out=str(out), linked=False, dry_run=False,
                                  changed=False, status=False, watch=False, **flags)
        err, std = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(std):
            code = site._cmd_site(args)
        return root, code, std.getvalue(), err.getvalue()

    def test_a_build_off_a_terminal_prints_a_line_per_group(self):
        root, code, std, err = self.build('cli-lines', quiet=False)
        self.assertIn(code, (0, 1))
        self.assertTrue(std.startswith('Site built: '), std)
        lines = [ln for ln in err.splitlines() if ln.split(' (')[0].split(':')[0] in ss.GROUPS]
        self.assertEqual([ln.split(' (')[0].split(':')[0] for ln in lines][:3],
                         ['Getting ready', 'Pictures', 'Source pages'])
        self.assertEqual(ss.read_status(root)['state'], 'finished')
        self.assertTrue((root / ss.LOG_FILE).exists())

    def test_a_crash_leaves_the_log_and_a_failed_status(self):
        root = example._archive()
        args = argparse.Namespace(root=str(root), out=str(root.parent / 'cli-crash'), linked=False,
                                  dry_run=False, changed=False, status=False, watch=False, quiet=True)

        def boom(*a, status=None, **k):
            status.stage_started('persons')
            raise RuntimeError('disk exploded')
        with mock.patch.object(site, 'run_site', boom), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(RuntimeError):
            site._cmd_site(args)
        log = (root / ss.LOG_FILE).read_text(encoding='utf-8')
        self.assertIn('disk exploded', log)
        self.assertIn('Traceback', log)
        self.assertEqual(ss.read_status(root)['state'], 'failed')

    def on_a_terminal(self, fake_run):
        root = example._archive()
        args = argparse.Namespace(root=str(root), out=str(root.parent / 'cli-term'), linked=False,
                                  dry_run=False, changed=False, status=False, watch=False,
                                  quiet=False)
        err = io.StringIO()
        with mock.patch.object(site, 'run_site', fake_run), \
                mock.patch.object(ss, 'is_terminal', lambda stream: True), \
                mock.patch.object(site.shutil, 'get_terminal_size',
                                  lambda *a, **k: os.terminal_size((80, 40))), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = site._cmd_site(args)
        return code, err.getvalue()

    def test_a_build_that_cannot_start_still_says_how_to_fix_it(self):
        def no_index(root, out, *, status=None, **k):
            print('The index is out of date. Run `fha index`, then `fha site` again.',
                  file=sys.stderr)
            return {'status': 'no-index', 'messages': [], 'out_dir': out, 'pages': 0}
        code, err = self.on_a_terminal(no_index)
        self.assertNotEqual(code, 0)
        self.assertIn('Run `fha index`', err)

    def test_a_stale_index_warning_reaches_the_summary_of_a_finished_build(self):
        def stale(root, out, *, status=None, **k):
            print('WARNING: index may be stale - a record file is newer than '
                  '.cache/index.sqlite (or one was deleted). Run `fha index` to refresh.',
                  file=sys.stderr)
            status.stage_started('persons')
            return {'status': 'ok', 'messages': [], 'out_dir': out, 'pages': 3, 'notes': []}
        code, err = self.on_a_terminal(stale)
        self.assertIn('Index may be stale', err)
        self.assertIn('fha index', err)
        self.assertNotIn('Nothing needs you', err)

    def test_a_waiting_privacy_change_is_never_cut_off_the_summary(self):
        def busy(root, out, *, status=None, **k):
            status.stage_started('persons')
            notes = [f'Family question {i} was kept off the site.' for i in range(6)]
            return {'status': 'ok', 'messages': [], 'out_dir': out, 'pages': 3,
                    'notes': notes + [site.site_changes.PRIVACY_WAITING]}
        code, err = self.on_a_terminal(busy)
        self.assertIn('A change to what the shared site may show is waiting', err)
        self.assertIn('to look at before you share', err)

    def test_quiet_prints_what_a_build_always_printed(self):
        root, code, std, err = self.build('cli-quiet', quiet=True)
        self.assertTrue(std.startswith('Site built: '), std)
        self.assertFalse([ln for ln in err.splitlines() if '(first build' in ln or '%)' in ln], err)
        self.assertEqual(ss.read_status(root)['state'], 'finished')   # still watchable


class ByteForByte(unittest.TestCase):
    """The reporter changes nothing a page shows."""

    def test_pages_are_identical_with_the_reporter_on(self):
        plain_out, plain = example.example_site(site)
        self.assertEqual(plain['status'], 'ok')
        root = example._archive()
        out = plain_out.parent / 'site-with-status'
        rep = ss.StatusReporter(root, mode='standalone', view='lines', stream=io.StringIO(),
                                out_dir=out, ticker=False)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            res = site.run_site(root, out, linked=False, status=rep)
        rep.finish('finished', pages=res['pages'])
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(res['pages'], plain['pages'])
        mine = sorted(p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file())
        theirs = sorted(p.relative_to(plain_out).as_posix() for p in plain_out.rglob('*') if p.is_file())
        self.assertEqual(mine, theirs)
        differ = [name for name in mine if name != '.fha-site'
                  and not filecmp.cmp(out / name, plain_out / name, shallow=False)]
        self.assertEqual(differ, [])
        data = ss.read_status(root)
        self.assertEqual(data['state'], 'finished')
        self.assertEqual(data['summary']['pages'], res['pages'])


if __name__ == '__main__':
    unittest.main()
