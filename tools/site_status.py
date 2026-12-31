"""The names of a site build's phases, how long each took, and the status view.

An owner waiting on `fha site` gains from knowing which part of the build is
running, how far along it is, and where the time went. This module holds the
one list of phases the build reports under (so the timing file, the status
file and the status view say the same words), `BuildTimer`, which
`_SiteBuilder.run` and `_build_unit` in `site.py` call, and `StatusReporter`,
which turns those calls into `.cache/site-builds/status.json` and a one-screen
view. After a build, `BuildTimer.write` saves `.cache/site-builds/last-timings.json`:
seconds and page count per phase, pictures made, reused and failed, and the
slowest pages. A page is named by its output path, never by a person's name.
"""
from __future__ import annotations

import heapq
import json
import os
import shutil
import sys
import textwrap
import threading
import time
from collections import deque
from pathlib import Path

import site_optional

# The display groups, in the order a build reaches them (TOOLING §12).
GROUPS = (
    'Getting ready',
    'Pictures',
    'Source pages',
    'Person pages',
    'Place and family pages',
    'Photo pages',
    'Lists, charts, search',
)

# Each internal phase key, in build order, and the display group it belongs to.
PHASE_GROUP = {
    'ready': 'Getting ready',
    'pictures': 'Pictures',
    'sources': 'Source pages',
    'persons': 'Person pages',
    'places': 'Place and family pages',
    'events': 'Place and family pages',
    'families': 'Place and family pages',
    'stories': 'Place and family pages',
    'photos': 'Photo pages',
    'galleries': 'Photo pages',
    'shared': 'Lists, charts, search',
    'finish': 'Lists, charts, search',
}
PHASES = tuple(PHASE_GROUP)

TIMINGS_FILE = Path('.cache') / 'site-builds' / 'last-timings.json'
SLOWEST = 20


class BuildTimer:
    """Seconds and page count per phase, picture counts, and the slowest pages."""

    def __init__(self) -> None:
        self.seconds: dict[str, float] = {}
        self.pages: dict[str, int] = {}
        self.pictures = {'made': 0, 'reused': 0, 'failed': 0}
        self.passes = 1
        self._pages_now = 0
        self._current: tuple[str, float, int] | None = None
        self._page_secs: dict[str, float] = {}   # each page's slowest time
        self._mark = time.perf_counter()          # when the last page (or stage) ended
        # The status reporter, told of each stage, page and picture as it
        # happens (`StatusReporter`); None when nobody is watching.
        self.listener = None

    def begin(self, key: str) -> None:
        """Start timing phase `key`, ending the one running. Time adds to any
        earlier time under `key`; pages written meanwhile are counted."""
        if key not in PHASE_GROUP:
            raise KeyError(f'unknown build phase: {key}')
        self.end()
        self._mark = time.perf_counter()
        self._current = (key, self._mark, self._pages_now)
        if self.listener is not None:
            self.listener.stage_started(key)

    def end(self) -> None:
        """End the running phase, if any."""
        if self._current is None:
            return
        key, start, pages_before = self._current
        self._current = None
        self.seconds[key] = self.seconds.get(key, 0.0) + time.perf_counter() - start
        self.pages[key] = self.pages.get(key, 0) + self._pages_now - pages_before

    def page_written(self) -> float:
        """Count one page and return the seconds since the last page (or the
        stage's start): the page's own work, the facts gathered for it
        included."""
        self._pages_now += 1
        now = time.perf_counter()
        secs, self._mark = now - self._mark, now
        if self.listener is not None:
            self.listener.page_written()
        return secs

    def page_time(self, path: str, seconds: float) -> None:
        """Note how long `path` (relative to the site folder) took; a page
        timed twice (two passes) keeps its slower time."""
        if seconds > self._page_secs.get(path, -1.0):
            self._page_secs[path] = seconds

    def picture(self, outcome: str) -> None:
        """Count one picture as 'made', 'reused' (from the saved copy) or 'failed'."""
        self.pictures[outcome] += 1
        if self.listener is not None:
            self.listener.picture(outcome)

    def absorb(self, earlier: 'BuildTimer') -> None:
        """Add an earlier pass of the same build (a second pass redoes the
        whole site), so the file shows all the time the build took."""
        earlier.end()
        for key, secs in earlier.seconds.items():
            self.seconds[key] = self.seconds.get(key, 0.0) + secs
            self.pages[key] = self.pages.get(key, 0) + earlier.pages.get(key, 0)
        for outcome, n in earlier.pictures.items():
            self.pictures[outcome] += n
        for path, secs in earlier._page_secs.items():
            self.page_time(path, secs)
        self.passes += earlier.passes

    def absorb_report(self, report: dict) -> None:
        """Add the time a stopped build already spent (its `report`, kept in
        the journal), so the build that carries it on saves the timings of
        the whole build, not only of its own part."""
        for key, phase in (report.get('phases') or {}).items():
            if key not in PHASE_GROUP or not isinstance(phase, dict):
                continue
            self.seconds[key] = self.seconds.get(key, 0.0) + float(phase.get('seconds') or 0)
            self.pages[key] = self.pages.get(key, 0) + int(phase.get('pages') or 0)
        for outcome, n in (report.get('pictures') or {}).items():
            if outcome in self.pictures:
                self.pictures[outcome] += int(n or 0)
        for page in report.get('slowest_pages') or []:
            if isinstance(page, dict) and page.get('path'):
                self.page_time(str(page['path']), float(page.get('seconds') or 0))

    def report(self, *, mode: str = '', full: bool = True) -> dict:
        slowest = heapq.nlargest(SLOWEST, self._page_secs.items(), key=lambda kv: (kv[1], kv[0]))
        return {
            'mode': mode,
            'full': full,
            'passes': self.passes,
            'phases': {k: {'group': PHASE_GROUP[k], 'seconds': round(self.seconds[k], 3),
                           'pages': self.pages.get(k, 0)}
                       for k in PHASES if k in self.seconds},
            'pictures': dict(self.pictures),
            'slowest_pages': [{'path': p, 'seconds': round(s, 3)}
                              for p, s in slowest],
        }

    def write(self, archive_root: Path, *, mode: str = '', full: bool = True) -> None:
        """Save the report beside the build record: `last-timings.json` for
        any build, and `last-full-timings-<mode>.json` too for a full one, so
        a time estimate rests on a full build of the same kind. Each file is
        written whole or not at all; a report that cannot be written costs
        the owner nothing."""
        report = self.report(mode=mode, full=full)
        paths = [archive_root / TIMINGS_FILE]
        if full:
            paths.append(archive_root / TIMINGS_FILE.with_name(f'last-full-timings-{mode}.json'))
        for path in paths:
            tmp = path.with_suffix('.tmp')
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(tmp, 'w', encoding='utf-8') as fh:
                    json.dump(report, fh, indent=1)
                os.replace(tmp, path)
            except OSError:
                try:
                    tmp.unlink()
                except OSError:
                    pass


# ---------------------------------------------------------------------------
# The status file and the status view (TOOLING §12, "Progress")
#
# While a build runs, `StatusReporter` keeps `.cache/site-builds/status.json`
# up to date and, on a terminal, redraws one screen from it. `render_view`
# draws that screen from the file's contents alone (so `fha site --status` and
# `--watch` need nothing but the file), and `render_summary` is what replaces
# it at the end. All of it is private machine data: nothing here reaches a
# site folder, and a failure to write or draw never stops a build.
# ---------------------------------------------------------------------------

STATUS_FILE = Path('.cache') / 'site-builds' / 'status.json'
LOG_FILE = Path('.cache') / 'site-builds' / 'last-build.log'
STOP_FILE = Path('.cache') / 'site-builds' / 'stop-request.json'
STOP_CHECK_EVERY = 0.5     # seconds between looks for a request to stop
STATUS_VERSION = 1
PAGE_UPDATE = 'page update'     # the kind of an `fha site page` run
JOIN_WAIT = 3.0           # seconds finish waits for each helper thread
WRITE_EVERY = 2.0          # seconds between writes of status.json
DRAW_EVERY = 1.0           # seconds between redraws of the view
LINE_EVERY = 60.0          # seconds between progress lines off a terminal
STALL_AFTER = 60.0         # no finished page for this long: say why
PACE_WINDOW = 120.0        # seconds the "pages a minute" figure looks back
FINISH_WINDOW = 300.0      # seconds the finish time looks back (five minutes)
VIEW_WIDTH = 60
VIEW_LINES = 14
LOW_DISK_BYTES = 200 * 1024 * 1024

# Groups every build shows. Pictures shows only once something tells the
# reporter it has work (`fha site pictures` as a build's first step).
_ALWAYS = ('Getting ready', 'Lists, charts, search')
# What the "Now" line says in a stage that has no record to name, and the
# noun a stall sentence uses for it.
_NOW_LABEL = {
    'ready': ('reading your records', 'reading your records'),
    'pictures': ('making the pictures', 'the pictures'),
    'families': ('family pages', 'the family pages'),
    'stories': ('story pages', 'the story pages'),
    'photos': ('photo pages', 'the photo pages'),
    'galleries': ('photo galleries', 'the photo galleries'),
    'shared': ('lists, charts and search', 'the lists, charts and search'),
    'finish': ('tidying up', 'tidying up'),
}


def pid_alive(pid) -> bool:
    """True when a process with this number is running (tests replace this)."""
    try:
        from _lib import pid_is_running
    except Exception:  # noqa: BLE001 - without the library, assume it is
        return True
    return pid_is_running(pid)


# -- small words ------------------------------------------------------------

def fmt_count(n) -> str:
    return f'{int(n):,}'


def fmt_duration(secs) -> str:
    """0:23, 1:05, 2:03:09."""
    secs = max(0, int(round(secs)))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m}:{s:02d}'


def fmt_left(secs) -> str:
    """'55 min left', '2 h 10 min left', 'under a minute left'."""
    mins = int(round(max(0, secs) / 60))
    if mins < 1:
        return 'under a minute left'
    if mins < 90:
        return f'{mins} min left'
    return f'{mins // 60} h {mins % 60:02d} min left'


def fmt_took(secs) -> str:
    """'42 seconds', '12 min', '3 h 12 min' for a whole build."""
    secs = max(0, int(round(secs)))
    if secs < 90:
        return f'{secs} second{"" if secs == 1 else "s"}'
    mins = round(secs / 60)
    if mins < 90:
        return f'{mins} min'
    return f'{mins // 60} h {mins % 60:02d} min'


def fmt_clock(epoch) -> str:
    """'7:27 PM' in the computer's own time."""
    t = time.localtime(epoch)
    hour = t.tm_hour % 12 or 12
    return f'{hour}:{t.tm_min:02d} {"AM" if t.tm_hour < 12 else "PM"}'


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f'{fmt_count(n)} {one if n == 1 else (many or one + "s")}'


# -- the estimate from the last full build ----------------------------------

def load_estimate(archive_root: Path, mode: str) -> dict | None:
    """Each stage's seconds and pages per pass in the last FULL build of this
    kind (`last-full-timings-<mode>.json`, written by `BuildTimer.write`), or
    None when there is none (a first build)."""
    path = Path(archive_root) / TIMINGS_FILE.with_name(f'last-full-timings-{mode}.json')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        passes = max(1, int(data.get('passes') or 1))
        out = {}
        for key, row in (data.get('phases') or {}).items():
            if key in PHASE_GROUP:
                out[key] = {'seconds': float(row['seconds']) / passes,
                            'pages': float(row.get('pages', 0)) / passes}
        return out or None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


# -- the status file --------------------------------------------------------

# A file swapped in while someone reads it: on Windows the swap is refused
# while a reader has the file open, and a reader that lands mid-swap can be
# refused or even find no file for a moment. Both sides wait it out briefly,
# a fixed number of times, well under a second in all.
SWAP_WAITS = (0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.1, 0.1)


def write_json_atomically(path: Path, data: dict) -> bool:
    """Write `data` whole or not at all; False when it cannot be written.
    The swap is retried while a reader (`fha site --status`, `--watch`) has the
    old file open, so a build's last word (finished, stopped) is not lost to
    an unlucky read."""
    tmp = path.with_name(f'{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(data, fh)
        for wait in SWAP_WAITS + (None,):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if wait is None or os.name != 'nt':
                    raise
                time.sleep(wait)
        return True
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def read_status_checked(archive_root: Path) -> tuple[dict | None, str | None]:
    """(status, problem): problem is None when read, 'missing' when there is
    no status file, 'unreadable' when it is there but cannot be read.

    A read that lands while a build swaps the file in can find it locked or,
    on Windows, briefly not there at all. Either is looked at again a few
    times (`SWAP_WAITS`) before the answer is "no build" or "unreadable", so
    a running build is never reported as none. An archive that has never
    built (no `site-builds` folder) answers at once."""
    path = Path(archive_root) / STATUS_FILE
    problem = 'unreadable'
    for wait in SWAP_WAITS + (None,):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            if not path.parent.is_dir():
                return None, 'missing'
            problem = 'missing'
        except (OSError, ValueError):
            problem = 'unreadable'
        else:
            if isinstance(data, dict) and data.get('version') == STATUS_VERSION:
                return data, None
            return None, 'unreadable'
        if wait is not None:
            time.sleep(wait)
    return None, problem


def read_status(archive_root: Path) -> dict | None:
    """The status file's contents, or None when there is none or it is unreadable."""
    return read_status_checked(archive_root)[0]


def next_step(command: str, build_kind: str = 'full build') -> str:
    """What to run after a build stopped. A full build keeps a journal and
    the next one carries on from it; a quick build or a page update wrote in
    place, and the next one does what is still to do (`site_touched`)."""
    if str(build_kind or '').startswith('full build'):
        return f'Run `{command}` to carry on from where it stopped.'
    return f'Run `{command}` to build again.'


# The attention kind of a full build that runs without its photos because
# the photo catalog cannot be used: said from the start, with its own words
# (`StatusReporter.attention`), so the owner can stop it and run
# `fha photoindex` first rather than wait out a long build without them.
PHOTOS_LEFT_OUT = 'photos'


def attention_sentence(kind: str, *, finish: float | None = None, command: str = 'fha site',
                       group: str = '', build_kind: str = 'full build',
                       index_first: bool = False) -> str:
    """The plain sentence on the view's last line when something changes the
    wait. Always says when it will be done or what to do."""
    when = f' Done about {fmt_clock(finish)}.' if finish else ''
    where = f' during {group}' if group else ''
    if kind == 'helpers':
        return 'The picture helpers stopped, so pictures now take longer.' + when
    if kind == 'disk':
        return 'The disk is almost full. Free some space, or the build will stop.'
    if kind == 'stopped':
        return f'The build stopped{where}. {next_step(command, build_kind)}'
    if kind == 'failed':
        return (f'The build stopped{where} because of an error. The details are in '
                f'{LOG_FILE.as_posix()}. Run `{command}` to build again.')
    if kind == 'made-private':
        run = f'Run `fha index`, then `{command}`,' if index_first else f'Run `{command}`'
        return ('The build stopped to protect your privacy: your records changed while it ran, and '
                'its pages may show something you now keep private, merged or took out. '
                f'{run} to build the site as things stand now.')
    if kind == PHOTOS_LEFT_OUT:
        return ('This build leaves out the photos. To have them, stop it, run '
                '`fha photoindex`, then build again.')
    return ''


class BuildStopRequested(KeyboardInterrupt):
    """The owner ran `fha site --stop`: the build ends after the record it is
    on. A KeyboardInterrupt, so everything that unwinds for Ctrl+C unwinds
    for this."""


def read_stop_request(archive_root: Path) -> tuple[int, float] | None:
    """(process number, time asked) of a stop request, or None when there is
    none. A request with no time is as good as none."""
    try:
        data = json.loads((Path(archive_root) / STOP_FILE).read_text(encoding='utf-8'))
        return int(data.get('pid')), float(data.get('asked'))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def clear_stop_request(archive_root: Path) -> None:
    try:
        (Path(archive_root) / STOP_FILE).unlink()
    except OSError:
        pass


STALE_AFTER = 120.0  # a running build rewrites its status every 2 seconds


def effective_status(status: dict, alive: bool | None = None, now: float | None = None) -> dict:
    """The status as a reader should see it: a build still marked running
    whose process is gone has stopped, whatever it last wrote. A status not
    rewritten for two minutes counts as stopped too, since Windows hands a
    dead build's process number to another program."""
    if status.get('state') != 'running':
        return status
    if alive is None:
        alive = pid_alive(status.get('pid'))
    now = time.time() if now is None else now
    if alive and now - (status.get('updated') or 0) <= STALE_AFTER:
        return status
    out = dict(status)
    out['state'] = 'stopped'
    cur = next((g['name'] for g in status.get('groups', []) if g.get('state') == 'running'), '')
    out['attention'] = {'kind': 'stopped', 'text': attention_sentence(
        'stopped', command=status.get('command') or 'fha site', group=cur,
        build_kind=status.get('kind') or '')}
    return out


# -- the pure drawing -------------------------------------------------------

class _Style:
    """Characters and light colour, chosen once per draw."""

    def __init__(self, *, color: bool, unicode: bool) -> None:
        self.color = color
        self.full, self.empty = ('█', '░') if unicode else ('#', '-')
        self.done, self.current = ('✓', '▸') if unicode else ('*', '>')
        self.dot = '·' if unicode else '-'
        self.ellipsis = '…' if unicode else '...'

    def paint(self, text: str, code: str) -> str:
        return f'\x1b[{code}m{text}\x1b[0m' if self.color and text else text

    def good(self, t): return self.paint(t, '32')
    def dim(self, t): return self.paint(t, '2')
    def warn(self, t): return self.paint(t, '33')
    def bad(self, t): return self.paint(t, '31')
    def bold(self, t): return self.paint(t, '1')


def _fit(text: str, width: int, st: _Style) -> str:
    if len(text) <= width:
        return text
    cut = max(0, width - len(st.ellipsis))
    return text[:cut].rstrip() + st.ellipsis


def _row(left: str, right: str, width: int, st: _Style, *, keep_right: bool = False,
         paint_left=None) -> str:
    """`left` and `right` on one line of at most `width` columns, `right`
    against the edge. When they do not both fit, `right` goes first (a time
    stays only when `keep_right` is set, and then `left` is cut)."""
    if right and len(left) + 1 + len(right) > width:
        if keep_right and width - 1 - len(right) >= 12:
            left = _fit(left, width - 1 - len(right), st)
        else:
            right = ''
    left = _fit(left, width, st)
    gap = max(1, width - len(left) - len(right)) if right else 0
    return (paint_left(left) if paint_left else left) + ' ' * gap + right


def _wrap(text: str, width: int, *, indent: str = '') -> list[str]:
    return textwrap.wrap(text, width=width, subsequent_indent=indent) or ['']


def _group_row(g: dict, width: int, st: _Style) -> str:
    state, name = g.get('state'), g.get('name', '')
    done, expected = g.get('done') or 0, g.get('expected')
    if state == 'done':
        mark = st.done
        count = fmt_count(done) if done else ''
        right = fmt_duration(g.get('seconds') or 0)
    elif state == 'running':
        mark = st.current
        count = (f'{fmt_count(done)} of {fmt_count(expected)}' if expected
                 else (fmt_count(done) if done else ''))
        right = fmt_left(g['left']) if g.get('left') is not None else ''
    else:
        mark = ' '
        count = (f'{"about " if g.get("estimated") else ""}{fmt_count(expected)}'
                 if expected else '')
        right = ''
    # The count is part of the left text so a narrow window cuts it before
    # it cuts the time.
    left = f'  {mark} {name:<22} {count}'.rstrip()
    if right and len(left) + 1 + len(right) > width:
        left = f'  {mark} {name}'    # a narrow window drops the count, not the name
    line = _row(left, right, width, st, keep_right=True)
    if state == 'done':
        return line.replace(mark, st.good(mark), 1)
    if state == 'running':
        return st.bold(line)
    return st.dim(line)


def render_view(status: dict, *, now: float, width: int = VIEW_WIDTH,
                color: bool = False, unicode: bool = True) -> list[str]:
    """The status view as lines of text, drawn from the status file's contents.

    Four questions in order (is it working, how far, when done, does it need
    the owner) and nothing else: at most `VIEW_LINES` lines and `width`
    columns (60 at most). `now` is the clock (seconds since 1970), for the
    stall sentence."""
    width = max(30, min(VIEW_WIDTH, width))
    st = _Style(color=color, unicode=unicode)
    state = status.get('state', 'running')
    lines: list[str] = []

    started = status.get('started')
    lines.append(_row(f' {status.get("title") or "Family site"} {st.dot} '
                      f'{status.get("kind") or "build"}',
                      f'started {fmt_clock(started)}' if started else '',
                      width, st, paint_left=st.bold))

    # How far, and when done.
    percent, finish = status.get('percent'), status.get('finish')
    if status.get('kind') == PAGE_UPDATE:
        lines.append(' ' + _fit('Updating the pages you named.', width - 1, st))
    elif percent is None:
        lines.append(' ' + _fit('First build, estimating.', width - 1, st))
    else:
        pct = f'{percent}%'
        when = f'done about {fmt_clock(finish)}' if finish and state == 'running' else ''
        if when and width - 1 - len(pct) - 6 - len(when) < 10:
            when = f'~{fmt_clock(finish)}'
        tail = f'  {pct}' + (f'    {when}' if when else '')
        bar_w = max(8, width - 1 - len(tail))
        filled = min(bar_w, max(0, round(bar_w * percent / 100)))
        lines.append(' ' + st.good(st.full * filled) + st.empty * (bar_w - filled) + tail)
    lines.append('')

    for g in status.get('groups') or []:
        lines.append(_group_row(g, width, st))
    lines.append('')

    # Now, or why nothing has finished for a minute.
    last = status.get('last_progress') or started or now
    if state == 'running' and now - last >= STALL_AFTER:
        what = (status.get('stall_detail') or status.get('stall_what')
                or status.get('now') or 'this')
        lines.append(' ' + _fit(f'Still on {what}, {fmt_duration(now - last)} so far',
                                width - 1, st))
    else:
        pace = status.get('pace')
        right = f'{_plural(pace, "page")} a minute' if pace and state == 'running' else ''
        lines.append(' ' + _row(f'Now: {status.get("now") or "getting started"}', right,
                                width - 1, st))

    pics = status.get('pictures') or {}
    if any(pics.get(k) for k in ('made', 'reused', 'failed')):
        bits = [f'{fmt_count(pics.get("made", 0))} made',
                f'{fmt_count(pics.get("reused", 0))} reused']
        if pics.get('failed'):
            bits.append(f'{fmt_count(pics["failed"])} could not be made')
        lines.append(' ' + _fit('Pictures: ' + ', '.join(bits), width - 1, st))
    look = status.get('early_look')
    if look and state == 'running':
        lines.append(' ' + _fit(f'Open while it builds: {look}', width - 1, st))
    lines.append('')

    # Does it need the owner.
    att = status.get('attention')
    if att and att.get('text'):
        paint = st.bad if att.get('kind') in ('stopped', 'failed') else st.warn
        lines.extend(paint(w) for w in _wrap(' ' + att['text'], width, indent=' '))
    else:
        n = status.get('notes') or 0
        lines.extend(_wrap(' Nothing needs you.' + (
            f' {_plural(n, "note")} saved for the end.' if n else ''), width, indent=' '))

    # Keep to the line limit: blank spacer lines go first, from the top.
    while len(lines) > VIEW_LINES:
        for i in range(1, len(lines) - 1):
            if lines[i] == '':
                del lines[i]
                break
        else:
            break
    return lines


def render_summary(status: dict, *, width: int = VIEW_WIDTH, color: bool = False,
                   unicode: bool = True) -> list[str]:
    """What replaces the view when a build ends: the total time, pages and
    pictures, the notes as plain sentences, the optional
    pages not built, where the log is, the slowest
    stage and the file to open. For a build that did not finish, the sentence
    that says so and how far it got."""
    st = _Style(color=color, unicode=unicode)
    width = max(30, min(VIEW_WIDTH, width))
    s = status.get('summary') or {}
    out: list[str] = []
    if status.get('state') == 'finished':
        pages, took = s.get('pages'), s.get('seconds')
        title = status.get('title') or 'Family site'
        if status.get('kind') == PAGE_UPDATE:
            out.append(st.good(f'Done. {title}: {_plural(pages or 0, "page")} updated.'))
            pages = None
        else:
            out.append(st.good(f'Done. {title} built, {status.get("kind") or "build"}.'))
        bits = ([_plural(pages, 'page')] if pages is not None else []) + (
            [f'in {fmt_took(took)}'] if took is not None else [])
        if bits:
            line = ' '.join(bits) + '.'
            out.append(line[0].upper() + line[1:])
        pics = status.get('pictures') or {}
        if any(pics.get(k) for k in ('made', 'reused', 'failed')):
            line = (f'Pictures: {fmt_count(pics.get("made", 0))} made, '
                    f'{fmt_count(pics.get("reused", 0))} reused')
            if pics.get('failed'):
                line += f', {fmt_count(pics["failed"])} could not be made'
            out.append(line + '.')
        slow = s.get('slowest')
        if slow and took and took >= 60:
            out.append(f'The longest part was {slow["group"]}, {fmt_took(slow["seconds"])}.')
        warnings = s.get('warnings') or []
        if warnings:
            out.append('')
            out.append(f'{_plural(len(warnings), "warning")} to look at before you share:')
            for w in warnings:
                out.extend(_wrap('- ' + w, width, indent='  '))
        notes = s.get('notes') or []
        if notes:
            out.append('')
            out.append(f'{_plural(len(notes), "note")} to look at when you have time:')
            for n in notes[:6]:
                out.extend(_wrap('- ' + n, width, indent='  '))
            if len(notes) > 6:
                out.append(f'  and {len(notes) - 6} more, in the log.')
        if s.get('next'):
            out.extend(_wrap(s['next'], width))
        elif not notes and not warnings:
            out.append('Nothing needs you.')
        # Apart from the notes: a page left out is a choice, so it takes no
        # room from them and leaves the line above standing.
        left_out = site_optional.block(s.get('left_out') or [])
        if left_out:
            out.append('')
            for line in left_out:
                out.extend(_wrap(line, width, indent='  '))
    else:
        text = (status.get('attention') or {}).get('text') or 'The build did not finish.'
        out.extend(st.bad(w) for w in _wrap(text, width))
        for g in status.get('groups') or []:
            if g.get('state') == 'running':
                if g.get('expected'):
                    out.append(f'It had done {fmt_count(g["done"])} of '
                               f'{fmt_count(g["expected"])} in {g["name"]}.')
                break
    if s.get('log'):
        out.append(f'Details: {s["log"]}')
    if status.get('state') == 'finished' and s.get('open'):
        out.append(f'Open: {s["open"]}')
    return out


def render_line(status: dict) -> str:
    """One plain line for a log or a pipe: the group in progress, how far,
    and when done. The same words as the view."""
    cur = next((g for g in status.get('groups') or [] if g.get('state') == 'running'), None)
    percent, finish = status.get('percent'), status.get('finish')
    head = cur['name'] if cur else ('Done' if status.get('state') == 'finished' else 'Stopped')
    if cur and cur.get('expected'):
        head += f': {fmt_count(cur["done"])} of {fmt_count(cur["expected"])}'
    elif cur and cur.get('done'):
        head += f': {fmt_count(cur["done"])}'
    if status.get('kind') == PAGE_UPDATE:
        return head
    if percent is None:
        tail = 'first build, estimating'
    else:
        tail = f'{percent}%' + (f', done about {fmt_clock(finish)}' if finish else '')
    return f'{head} ({tail})'


# -- the terminal -----------------------------------------------------------

def enable_vt(stream) -> bool:
    """Let the Windows console understand colour and cursor codes (Windows
    Terminal already does). True when this stream can be redrawn in place."""
    if os.name != 'nt':
        return True
    try:
        import ctypes
        import msvcrt
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        k32.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        handle = msvcrt.get_osfhandle(stream.fileno())
        mode = ctypes.c_uint32()
        if not k32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        if mode.value & 0x0004:
            return True
        return bool(k32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:  # noqa: BLE001 - any trouble means "draw lines instead"
        return False


def is_terminal(stream) -> bool:
    """True when `stream` is a screen that can be redrawn in place."""
    try:
        if not stream.isatty():
            return False
    except (AttributeError, ValueError):
        return False
    if os.environ.get('TERM', '') == 'dumb':
        return False
    return enable_vt(stream)


def can_draw_blocks(stream) -> bool:
    enc = getattr(stream, 'encoding', None) or ''
    try:
        '█░✓▸·…'.encode(enc or 'ascii')
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def wants_color() -> bool:
    """Colour is on unless NO_COLOR is set (no-color.org) or the terminal is dumb."""
    return os.environ.get('NO_COLOR', '') == '' and os.environ.get('TERM', '') != 'dumb'


def terminal_width(default: int = VIEW_WIDTH) -> int:
    """Columns the view may use: one fewer than the window, so a line never wraps."""
    try:
        return max(30, shutil.get_terminal_size((default + 1, 24)).columns - 1)
    except (OSError, ValueError):
        return default


class Drawer:
    """Redraws a block of lines in place with cursor codes."""

    def __init__(self, stream) -> None:
        self.stream = stream
        self.shown = 0

    def draw(self, lines: list[str], title: str = '') -> None:
        out = []
        if title:
            out.append(f'\x1b]0;{title}\x07')
        if self.shown:
            out.append(f'\x1b[{self.shown}A')
        for line in lines:
            out.append(f'\r\x1b[2K{line}\n')
        extra = self.shown - len(lines)
        if extra > 0:
            out.append('\r\x1b[2K\n' * extra + f'\x1b[{extra}A')
        self.shown = len(lines)
        self._write(''.join(out))

    def clear(self, title: str | None = None) -> None:
        """Wipe the view; `title` (when given) replaces the window title, so
        it no longer shows the last percent."""
        if self.shown:
            self._write(f'\x1b[{self.shown}A\x1b[J')
            self.shown = 0
        if title is not None:
            self._write(f'\x1b]0;{title}\x07')

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError, UnicodeError):
            pass


# -- the reporter -----------------------------------------------------------

class _Quiet:
    """The reporter when nobody is watching: every call does nothing."""

    def __getattr__(self, name):
        return lambda *a, **k: None


NO_STATUS = _Quiet()


def _site_title(mode: str, both: bool = False) -> str:
    """The view's title: which site is building, and with `--both`, which
    part of the build it is."""
    shared = mode in ('shared', 'standalone')
    if both:
        return ('Both sites, part 1 of 2: the family site' if shared
                else 'Both sites, part 2 of 2: the private preview')
    return 'Family site' if shared else 'Family site, private preview'


class StatusReporter:
    """Receives stage starts, page counts and the record being built, keeps
    `status.json` up to date and, on a terminal, redraws the view.

    The builder calls `expect`, `unit_started` / `unit_done`, `attention` and
    `restart_pass`; its `BuildTimer` calls `stage_started`, `page_written` and
    `picture` (`attach` joins them). Nothing here changes a page.

    `view` is 'screen' (redraw in place), 'lines' (one line per group and one
    a minute) or 'none' (`--quiet`: the file only). `ticker=False` turns off
    the background thread so a test can call `flush()` and `snapshot(now=...)`
    itself."""

    def __init__(self, archive_root: Path, *, mode: str = 'shared', command: str = 'fha site',
                 kind: str = 'full build', view: str = 'lines', stream=None,
                 out_dir: Path | None = None, ticker: bool = True, clock=time.time,
                 both: bool = False) -> None:
        self.root = Path(archive_root)
        self.mode = mode
        self.command = command
        self.kind = kind
        self.view = view
        self.stream = stream if stream is not None else sys.stderr
        self.out_dir = out_dir
        self.clock = clock
        # A few pages are no part of a full build's time.
        self.estimate = None if kind == PAGE_UPDATE else load_estimate(self.root, mode)
        self._before: bytes | None = None    # the last build's status file
        # `fha site --both` builds the family site, then the preview: one
        # build in two parts, each named in the title (`next_site`).
        self.both = both
        self.title = _site_title(mode, both)
        self.started = clock()
        self.state = 'running'
        self.passes = 1
        self.get_notes = lambda: 0
        self._lock = threading.RLock()
        self._draw_lock = threading.Lock()   # one draw at a time; see `flush`
        self._began = False
        self._pictures = {'made': 0, 'reused': 0, 'failed': 0}
        self._attention: str | None = None
        self._attention_text = ''
        self._early_look = ''
        self._summary: dict | None = None
        self._ticker = ticker
        self._thread: threading.Thread | None = None       # writes the status file
        self._draw_thread: threading.Thread | None = None  # draws the view
        self._closed = False
        self._latest: tuple[dict, float] | None = None
        self._stop = threading.Event()
        self._stages: dict = {}
        self._reset_stages()
        self._samples: deque = deque()        # (time, fraction done), for the finish time
        self._pace_samples: deque = deque()   # (time, records done), for pages a minute
        self._finish: float | None = None
        self._last_write = 0.0
        self._last_line = 0.0
        self._last_group_line: str | None = None
        self._low_disk_at = -1e9
        self._low_disk = False
        self._stop_checked = float('-inf')
        screen = view == 'screen'
        self._drawer = Drawer(self.stream) if screen else None
        self._unicode = can_draw_blocks(self.stream) if screen else True
        self._color = wants_color() if screen else False

    # -- called by the build ------------------------------------------------

    def attach(self, builder) -> None:
        """Watch `builder`: its timer reports stages, pages and pictures to
        this reporter, and its messages are the notes saved for the end."""
        builder.timings.listener = self
        builder.status = self
        self.get_notes = lambda: len(builder.messages)

    def expect(self, key: str, count: int | None) -> None:
        """How many records stage `key` will build in this build."""
        with self._lock:
            self._stages[key]['expected'] = None if count is None else int(count)

    def stage_started(self, key: str) -> None:
        with self._lock:
            now = self.clock()
            self._close_stage(now)
            self._stages[key].update(seen=True, began=now, finished=False)
            self._current = key
            self._last_progress = now
            label, noun = _NOW_LABEL.get(key, ('', ''))
            self._pending_now, self._stall_what, self._stall_detail = label, noun, ''
            if label:
                self._now, self._now_at = label, now
            first, self._began = not self._began, True
            if first:
                try:
                    self._before = (self.root / STATUS_FILE).read_bytes()
                except OSError:
                    self._before = None
        if self.view == 'lines' and PHASE_GROUP[key] != self._last_group_line:
            self._last_group_line = PHASE_GROUP[key]
            self._write_line(render_line(self.snapshot()))
        self.flush(force=first, draw=False)
        if first:
            self._start_ticker()

    def check_stop(self) -> None:
        """Between records: end the build when `fha site --stop` asked this
        very process to (a request naming another process is not ours)."""
        now = time.monotonic()
        if now - self._stop_checked < STOP_CHECK_EVERY:
            return
        self._stop_checked = now
        asked = read_stop_request(self.root)
        # A request left by an earlier build whose process number this one
        # was handed is older than this build: it is not ours.
        if asked and asked[0] == os.getpid() and asked[1] >= self.started:
            raise BuildStopRequested('stopped on request')

    def set_kind(self, kind: str) -> None:
        """'full build' or 'quick build' (a quick build that cannot be one says so)."""
        with self._lock:
            self.kind = kind

    def early_look(self, index_file) -> None:
        """A full preview build is writing into a folder that can be opened
        before it finishes; `index_file` is its home page. Shown while the
        build runs, as an archive-relative path."""
        try:
            rel = Path(index_file).resolve().relative_to(self.root.resolve())
        except (ValueError, OSError):
            rel = Path(index_file)
        with self._lock:
            self._early_look = rel.as_posix()

    def page_written(self) -> None:
        with self._lock:
            self._last_progress = self.clock()
            if not self._in_unit and self._current:
                self._stages[self._current]['done'] += 1

    def picture(self, outcome: str) -> None:
        with self._lock:
            self._pictures[outcome] = self._pictures.get(outcome, 0) + 1

    def unit_started(self, name: str) -> None:
        """A record's page is being built; `name` is the record's name or title."""
        with self._lock:
            self._in_unit = True
            if name:
                self._pending_now = self._stall_what = name
            self._stall_detail = ''

    def unit_done(self) -> None:
        with self._lock:
            self._in_unit = False
            self._last_progress = self.clock()
            if self._current:
                self._stages[self._current]['done'] += 1

    def detail(self, text: str) -> None:
        """What a long wait is on ("a very large scan, 143 megapixels")."""
        with self._lock:
            self._stall_detail = text

    def attention(self, kind: str, text: str = '') -> None:
        """Something changes the wait (see `attention_sentence` for the
        kinds). `text`, when given, is the sentence shown for it: the build
        knows words this module does not (why the photos are left out)."""
        with self._lock:
            self._attention = kind
            self._attention_text = text

    def restart_pass(self, kind: str | None = None, *, full: bool = False) -> None:
        """The site is being built again from the start (the one-at-a-time
        second pass, or a quick build that became a full one): the stages
        count again, the clock does not."""
        with self._lock:
            self._close_stage(self.clock())
            self._reset_stages()
            self.passes += 1
            self._samples.clear()
            self._pace_samples.clear()
            self._finish = None
            if full:
                self.kind = 'full build'
            if kind:
                self._attention = kind
                self._attention_text = ''
        self.flush(force=True, draw=False)

    def next_site(self, mode: str, out_dir: Path | None = None) -> None:
        """`fha site --both`: the family site is built and the private
        preview comes next, as the second part of the same build. The stages
        count again and the finish time is the preview's own; the clock runs
        on from the start of the whole build."""
        with self._lock:
            self._close_stage(self.clock())
            self._reset_stages()
            self.mode = mode
            self.estimate = load_estimate(self.root, mode)
            self.title = _site_title(mode, self.both)
            if out_dir is not None:
                self.out_dir = out_dir
            self._early_look = ''
            self._attention = None
            self._attention_text = ''
            self._samples.clear()
            self._pace_samples.clear()
            self._finish = None
        self.flush(force=True, draw=False)

    def finish(self, state: str = 'finished', *, pages: int | None = None,
               notes: list[str] | None = None, warnings: list[str] | None = None,
               reason: str = '', index_first: bool = False, next_words: str = '',
               left_out: list[str] | None = None) -> None:
        """The build ended: 'finished', 'stopped' (Ctrl+C) or 'failed'. Writes
        the last status and, on a terminal, replaces the view with the summary.
        `reason` is the `attention_sentence` kind for a build that failed
        without an error ('made-private'), and `index_first` says that `fha
        index` must run before the next build. `next_words` says what is still
        to do after a page update, and `left_out` which optional pages were
        not built (`site_optional`)."""
        self._end_threads()
        with self._lock:
            now = self.clock()
            self._close_stage(now)
            self.state = state
            if state == 'finished':
                self._attention = None
                groups = self._groups(now, final=True)
                slow = max((g for g in groups if g['state'] == 'done'),
                           key=lambda g: g['seconds'], default=None)
                self._summary = {
                    'seconds': now - self.started, 'pages': pages,
                    'slowest': ({'group': slow['name'], 'seconds': slow['seconds']}
                                if slow else None),
                    'notes': list(notes or []), 'warnings': list(warnings or []),
                    'left_out': list(left_out or []), 'next': next_words,
                    'log': LOG_FILE.as_posix(),
                    'open': self._open_path(),
                }
            else:
                self._summary = {'log': LOG_FILE.as_posix(), 'notes': list(notes or [])}
        if not self._began:
            return   # the build never started: leave the last status as it was
        status = self.snapshot()
        if state != 'finished':
            kind = (reason or 'failed') if state == 'failed' else 'stopped'
            cur = next((g['name'] for g in status['groups'] if g['state'] == 'running'), '')
            status['attention'] = {'kind': kind, 'text': attention_sentence(
                kind, command=self.command, group=cur, build_kind=self.kind,
                index_first=index_first)}
        self._write(status)
        if self._drawer is not None:
            # Wait out a draw stuck in a frozen console, so its old frame lands
            # before the summary instead of on top of it. The summary would
            # wait on the same frozen console anyway.
            with self._draw_lock:
                self._drawer.clear('fha site: ' + ('done' if state == 'finished' else 'stopped'))
                lines = render_summary(status, width=terminal_width(), color=self._color,
                                       unicode=self._unicode)
                self._print('\n'.join(lines))
        elif self.view == 'lines' and state != 'finished':
            # A finished build is followed by the usual "Site built" line.
            self._write_line(render_line(status) + ': ' + status['attention']['text'])

    def _end_threads(self) -> None:
        self._closed = True    # no frame is drawn after this
        self._stop.set()
        asked = read_stop_request(self.root)
        if asked and asked[0] == os.getpid():
            clear_stop_request(self.root)   # answered: a later build must not read it
        for name in ('_thread', '_draw_thread'):
            thread = getattr(self, name)
            if thread is not None:
                thread.join(timeout=JOIN_WAIT)   # a draw stuck in a frozen console is left behind
                setattr(self, name, None)

    def withdraw(self) -> None:
        """The build was refused before it changed anything, and the command
        says why: the last build's status is put back, and nothing is said of
        a build that stopped."""
        self._end_threads()
        if not self._began:
            return
        path = self.root / STATUS_FILE
        try:
            before = json.loads(self._before) if self._before is not None else None
        except ValueError:
            before = None
        try:
            if before is None or not write_json_atomically(path, before):
                path.unlink(missing_ok=True)
        except OSError:
            pass
        if self._drawer is not None:
            with self._draw_lock:
                self._drawer.clear('fha site')

    # -- drawing and writing ----------------------------------------------------

    def _start_ticker(self) -> None:
        if self._ticker and self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, args=(False,),
                                            name='fha-site-status', daemon=True)
            self._thread.start()
            if self.view != 'none':
                # Drawing waits on a console that may be frozen, so it gets
                # its own thread: the one that writes the file never waits on it.
                self._draw_thread = threading.Thread(target=self._run, args=(True,),
                                                     name='fha-site-draw', daemon=True)
                self._draw_thread.start()

    def _run(self, drawing: bool) -> None:
        while not self._stop.wait(DRAW_EVERY):
            try:
                if drawing:
                    self._draw_once()
                else:
                    self.flush(draw=False)
            except Exception:  # noqa: BLE001 - a failure to draw never stops a build
                pass

    def flush(self, force: bool = False, draw: bool = True) -> None:
        """Write the status file (every two seconds) and, when `draw` is set
        (the ticker's job; the build's own thread passes False), redraw the
        view (every second) or print the minute's line.

        The data lock is held only to take the snapshot and write the file.
        Drawing waits on a console that may be frozen (a mouse selection in
        the classic console), so it has its own lock and is skipped, not
        waited for, while another draw is still stuck: the build and the
        status file never wait on the screen."""
        if not self._began:
            return
        with self._lock:
            now = self.clock()
            status = self.snapshot(now)
            if force or now - self._last_write >= WRITE_EVERY:
                self._last_write = now
                self._write(status)
            running = self.state == 'running'
            self._latest = (status, now)
        if draw and running:
            self._draw_once()

    def _draw_once(self) -> None:
        """Draw the latest snapshot, unless a draw is already stuck or the
        build has ended."""
        if self._latest is None or not self._draw_lock.acquire(blocking=False):
            return
        try:
            status, now = self._latest
            if self._closed or status['state'] != 'running':
                return
            if self._drawer is not None:
                pct = status.get('percent')
                self._drawer.draw(
                    render_view(status, now=now, width=terminal_width(), color=self._color,
                                unicode=self._unicode),
                    f'{status["title"]} {pct}%' if pct is not None else f'{status["title"]}, building')
            elif self.view == 'lines' and now - self._last_line >= LINE_EVERY:
                self._write_line(render_line(status))
        finally:
            self._draw_lock.release()

    def _write(self, status: dict) -> None:
        with self._lock:
            write_json_atomically(self.root / STATUS_FILE, status)

    def _write_line(self, text: str) -> None:
        self._last_line = self.clock()
        self._print(text)

    def _print(self, text: str) -> None:
        try:
            self.stream.write(text + '\n')
            self.stream.flush()
        except (OSError, ValueError, UnicodeError):
            pass

    # -- the numbers ----------------------------------------------------------

    def _reset_stages(self) -> None:
        old = self._stages
        self._stages = {k: {'expected': old.get(k, {}).get('expected'), 'done': 0,
                            'seen': False, 'seconds': 0.0, 'began': None, 'finished': False}
                        for k in PHASES}
        self._current: str | None = None
        self._in_unit = False
        self._now = ''
        self._now_at = 0.0
        self._pending_now = ''
        self._stall_what = ''
        self._stall_detail = ''
        self._last_progress = self.clock()

    def _close_stage(self, now: float) -> None:
        if self._current:
            st = self._stages[self._current]
            if st['began'] is not None:
                st['seconds'] += now - st['began']
                st['began'] = None
            st['finished'] = True

    def _stage_expected(self, key: str) -> tuple[float | None, bool]:
        """(records or pages the stage will build, whether that is a guess
        from the last full build)."""
        told = self._stages[key]['expected']
        if told is not None:
            return float(told), False
        if self.estimate and key in self.estimate:
            return self.estimate[key]['pages'], True
        return None, False

    def _stage_seconds(self, key: str) -> float | None:
        """The seconds the stage should take in this build, from the last
        full one: its seconds per page times this build's pages."""
        if not self.estimate or key not in self.estimate:
            return None
        row, expected = self.estimate[key], self._stage_expected(key)[0]
        if row['pages'] > 0 and expected is not None:
            return row['seconds'] * expected / row['pages']
        return row['seconds']

    def _groups(self, now: float, final: bool = False) -> list[dict]:
        cur_group = PHASE_GROUP.get(self._current or '')
        cur_idx = GROUPS.index(cur_group) if cur_group else -1
        out = []
        for gi, name in enumerate(GROUPS):
            keys = [k for k in PHASES if PHASE_GROUP[k] == name]
            seen = any(self._stages[k]['seen'] for k in keys)
            done = sum(self._stages[k]['done'] for k in keys)
            exps = [self._stage_expected(k) for k in keys]
            # A count of "of N" only when every stage in the group has one.
            expected = (int(round(sum(e for e, _ in exps)))
                        if all(e is not None for e, _ in exps) else None)
            guess = any(g for e, g in exps if e is not None)
            if name == 'Pictures' and not seen and not any(
                    self._stages[k]['expected'] for k in keys):
                continue    # nothing to make in this build
            if self.kind == PAGE_UPDATE:
                expected = sum(self._stages[k]['expected'] or 0 for k in keys) or None
                if not seen and not expected:
                    continue    # only the parts it has pages in
            if name not in _ALWAYS and expected == 0 and done == 0 and gi != cur_idx:
                continue    # nothing to do in this build (the group being built always shows)
            secs = sum(self._stages[k]['seconds'] + (
                now - self._stages[k]['began'] if self._stages[k]['began'] is not None else 0)
                for k in keys)
            state = 'done' if final or gi < cur_idx else 'running' if gi == cur_idx else 'waiting'
            row = {'name': name, 'state': state, 'done': done, 'expected': expected,
                   'estimated': guess, 'seconds': round(secs, 1), 'left': None}
            if state == 'running' and expected and done > 0 and secs > 0:
                row['left'] = max(0.0, secs / done * (expected - done))
            out.append(row)
        return out

    def _fraction(self) -> float | None:
        """How much of the expected time is done: each stage's seconds per
        page in the last full build, times this build's pages in that stage.
        None with no such build."""
        if not self.estimate:
            return None
        total = got = 0.0
        for key in PHASES:
            st = self._stages[key]
            secs = self._stage_seconds(key)
            if secs is None or st['expected'] == 0:
                continue
            if key == 'pictures' and not st['seen'] and not st['expected']:
                continue
            total += secs
            if st['finished']:
                got += secs
            elif key == self._current:
                exp = self._stage_expected(key)[0]
                if exp:
                    got += secs * min(0.99, st['done'] / exp)
        return min(1.0, got / total) if total > 0 else None

    def _open_path(self) -> str:
        if self.out_dir is None:
            return ''
        try:
            rel = Path(self.out_dir).resolve().relative_to(self.root.resolve())
        except (ValueError, OSError):
            rel = Path(self.out_dir)
        return (rel / 'index.html').as_posix()

    def snapshot(self, now: float | None = None) -> dict:
        """The status file's contents right now."""
        now = self.clock() if now is None else now
        with self._lock:
            if self._pending_now != self._now and now - self._now_at >= 1.0:
                self._now, self._now_at = self._pending_now, now   # at most once a second
            groups = self._groups(now, final=self.state == 'finished')
            frac = 1.0 if self.state == 'finished' else self._fraction()
            running = self.state == 'running'
            if running:
                if frac is not None:
                    self._samples.append((now, frac))
                    while self._samples and now - self._samples[0][0] > FINISH_WINDOW:
                        self._samples.popleft()
                self._pace_samples.append((now, sum(
                    s['done'] for s in self._stages.values())))
                while self._pace_samples and now - self._pace_samples[0][0] > PACE_WINDOW:
                    self._pace_samples.popleft()
            finish = self._estimate_finish(now, frac) if running and frac is not None else None
            pace = None
            if len(self._pace_samples) > 1:
                (t0, n0), (t1, n1) = self._pace_samples[0], self._pace_samples[-1]
                if t1 - t0 >= 10 and n1 > n0:
                    pace = int(round((n1 - n0) / (t1 - t0) * 60)) or None
            attention = None
            if running:
                self._check_disk(now)
                # A disk running out matters more than the photos being left
                # out, which the build has already said.
                kind = ('disk' if self._low_disk and self._attention in (None, PHOTOS_LEFT_OUT)
                        else self._attention or '')
                if kind:
                    text = (self._attention_text if kind == self._attention
                            and self._attention_text else '')
                    attention = {'kind': kind, 'text': text or attention_sentence(
                        kind, finish=finish, command=self.command)}
            return {
                'version': STATUS_VERSION, 'state': self.state, 'pid': os.getpid(),
                'command': self.command, 'mode': self.mode, 'title': self.title,
                'kind': self.kind + (', second pass' if self.passes > 1 else ''),
                'started': self.started, 'updated': now,
                'percent': None if frac is None else int(frac * 100),
                'finish': finish, 'groups': groups, 'now': self._now,
                'stall_what': self._stall_what, 'stall_detail': self._stall_detail,
                'last_progress': self._last_progress, 'pace': pace,
                'pictures': dict(self._pictures), 'notes': self.get_notes(),
                'attention': attention, 'summary': self._summary,
                'early_look': self._early_look if running else '',
            }

    def _estimate_finish(self, now: float, frac: float) -> float | None:
        """A clock time, from the pace over the last five minutes; early on,
        from the pace since the start."""
        remaining = None
        if len(self._samples) > 1:
            (t0, f0), (t1, f1) = self._samples[0], self._samples[-1]
            if t1 - t0 >= 30 and f1 > f0:
                remaining = (1.0 - f1) / ((f1 - f0) / (t1 - t0))
        if remaining is None:
            elapsed = now - self.started
            if elapsed >= 5 and frac >= 0.005:
                remaining = elapsed * (1.0 - frac) / frac
        if remaining is None:
            return None
        guess = now + remaining
        if self._finish is not None:   # smooth, so the time does not jump about
            guess = 0.7 * self._finish + 0.3 * guess
        self._finish = guess
        return guess

    def _check_disk(self, now: float) -> None:
        if now - self._low_disk_at < 10:
            return
        self._low_disk_at = now
        try:
            target = self.out_dir if self.out_dir and Path(self.out_dir).exists() else self.root
            self._low_disk = shutil.disk_usage(target).free < LOW_DISK_BYTES
        except OSError:
            self._low_disk = False


# -- fha site --status and --watch -----------------------------------------

def status_lines(status: dict, *, now: float, width: int = VIEW_WIDTH,
                 color: bool = False, unicode: bool = True) -> list[str]:
    """What `fha site --status` prints for a status file's contents: the view
    of a running build, or the summary of one that ended (or stopped)."""
    status = effective_status(status)
    if status.get('state') == 'running':
        return render_view(status, now=now, width=width, color=color, unicode=unicode)
    return render_summary(status, width=width, color=color, unicode=unicode)


_NONE_YET = 'No site build has run in this archive yet. Run `fha site` to make one.'
_UNREADABLE = "Can't read the site build's status file right now. Try again in a moment."


def cmd_status(archive_root: Path, out=None) -> int:
    """Print the current state of the site build once. Reads only the status
    file; it never starts or stops a build."""
    out = out or sys.stdout
    status, problem = read_status_checked(archive_root)
    if status is None:
        print(_NONE_YET if problem == 'missing' else _UNREADABLE, file=out)
        return 0
    for line in status_lines(status, now=time.time(), unicode=can_draw_blocks(out)):
        print(line, file=out)
    return 0


def cmd_watch(archive_root: Path, out=None) -> int:
    """Show the view of a running build, from any window, until it ends.
    Reads only the status file, so closing the window (or Ctrl+C) never
    stops the build."""
    out = out or sys.stdout
    status = read_status(archive_root)
    if status is None or effective_status(status).get('state') != 'running' or not is_terminal(out):
        return cmd_status(archive_root, out)
    drawer = Drawer(out)
    uni, color, width = can_draw_blocks(out), wants_color(), terminal_width()
    misses = 0
    try:
        while True:
            status, problem = read_status_checked(archive_root)
            if status is None:
                misses += 1       # a read can catch the file mid-replace: try again
                if problem == 'missing' or misses > 5:
                    drawer.clear('fha site')
                    print(_NONE_YET if problem == 'missing' else _UNREADABLE, file=out)
                    break
                time.sleep(0.5)
                continue
            misses = 0
            eff = effective_status(status)
            if eff.get('state') != 'running':
                drawer.clear('fha site: done' if eff.get('state') == 'finished' else 'fha site: stopped')
                for line in render_summary(eff, width=width, color=color, unicode=uni):
                    print(line, file=out)
                break
            pct = eff.get('percent')
            drawer.draw(render_view(eff, now=time.time(), width=width, color=color, unicode=uni),
                        f'{eff["title"]} {pct}%' if pct is not None else eff['title'])
            time.sleep(1.0)
    except KeyboardInterrupt:
        drawer.clear('fha site')
        print('Stopped watching. The build carries on.', file=out)
    return 0
