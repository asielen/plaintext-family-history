"""The names of a site build's phases, and a small recorder of how long each took.

An owner waiting on `fha site` gains from knowing which part of the build is
running and where the time went. This module holds the one list of phases the
build reports under (so the timing file and, later, the status view say the
same words), and `BuildTimer`, which `_SiteBuilder.run` and `_build_unit` in
`site.py` call. After a build, `write` saves `.cache/site-builds/last-timings.json`:
seconds and page count per phase, pictures made, reused and failed, and the
slowest pages. A page is named by its output path, never by a person's name.
"""
from __future__ import annotations

import heapq
import json
import os
import time
from pathlib import Path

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
        self._slow: list[tuple[float, str]] = []   # a min-heap of the slowest so far

    def begin(self, key: str) -> None:
        """Start timing phase `key`, ending the one running. Time adds to any
        earlier time under `key`; pages written meanwhile are counted."""
        if key not in PHASE_GROUP:
            raise KeyError(f'unknown build phase: {key}')
        self.end()
        self._current = (key, time.perf_counter(), self._pages_now)

    def end(self) -> None:
        """End the running phase, if any."""
        if self._current is None:
            return
        key, start, pages_before = self._current
        self._current = None
        self.seconds[key] = self.seconds.get(key, 0.0) + time.perf_counter() - start
        self.pages[key] = self.pages.get(key, 0) + self._pages_now - pages_before

    def page_written(self) -> None:
        self._pages_now += 1

    def page_time(self, path: str, seconds: float) -> None:
        """Keep `path` (relative to the site folder) if it is among the slowest."""
        item = (seconds, path)
        if len(self._slow) < SLOWEST:
            heapq.heappush(self._slow, item)
        elif item > self._slow[0]:
            heapq.heapreplace(self._slow, item)

    def picture(self, outcome: str) -> None:
        """Count one picture as 'made', 'reused' (from the saved copy) or 'failed'."""
        self.pictures[outcome] += 1

    def absorb(self, earlier: 'BuildTimer') -> None:
        """Add an earlier pass of the same build (a second pass redoes the
        whole site), so the file shows all the time the build took."""
        earlier.end()
        for key, secs in earlier.seconds.items():
            self.seconds[key] = self.seconds.get(key, 0.0) + secs
            self.pages[key] = self.pages.get(key, 0) + earlier.pages.get(key, 0)
        for outcome, n in earlier.pictures.items():
            self.pictures[outcome] += n
        for secs, path in earlier._slow:
            self.page_time(path, secs)
        self.passes += earlier.passes

    def report(self, *, mode: str = '', full: bool = True) -> dict:
        slowest: dict[str, float] = {}
        for secs, path in self._slow:
            slowest[path] = max(secs, slowest.get(path, 0.0))
        return {
            'mode': mode,
            'full': full,
            'passes': self.passes,
            'phases': {k: {'group': PHASE_GROUP[k], 'seconds': round(self.seconds[k], 3),
                           'pages': self.pages.get(k, 0)}
                       for k in PHASES if k in self.seconds},
            'pictures': dict(self.pictures),
            'slowest_pages': [{'path': p, 'seconds': round(s, 3)}
                              for p, s in sorted(slowest.items(), key=lambda kv: -kv[1])],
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
