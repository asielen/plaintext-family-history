"""Shared pytest setup.

All that a run makes in the temp folder is in one folder there, and goes when
the run ends (tests/_temp_home.py).

No test may read the owner's real Downloads folder (the capture add-on's
download folder defaults into it): point it at a scratch folder that does
not exist. Subprocesses inherit the setting.

The `slow` mark, for a quick run while fixing a tool: every test in a file
whose recorded CI time (tests/ci_durations.json) is SLOW_SECONDS or more is
marked `slow`, so `-m "not slow"` leaves those files out. CI never filters
by it and runs everything (tests/test_ci_shards.py checks both). The list
follows the recorded times: refreshing ci_durations.json moves a file in or
out of it.
"""
import os
from pathlib import Path

import _temp_home

os.environ['FHA_DOWNLOADS_DIR'] = str(_temp_home.move_in() / 'fha-tests-no-downloads')

# Each test process compiles each page template once, not once per site build
# (tests/_template_cache.py): most of a small test build's time.
try:
    import _template_cache
except ImportError:   # no Jinja: the tests that need it skip themselves
    pass
else:
    _template_cache.install()

# The one place the cut is set: a file recorded at this many seconds or more is slow.
SLOW_SECONDS = 60


def slow_files():
    """The test files the `slow` mark covers, by name ('test_site.py')."""
    import ci_shards
    return sorted(f for f, secs in ci_shards.load_durations().items() if secs >= SLOW_SECONDS)


def pytest_configure(config):
    config.addinivalue_line(
        'markers', f'slow: in a test file recorded at {SLOW_SECONDS} s or more on CI (tests/conftest.py); '
                   'leave out with -m "not slow" for a quick local run')


def pytest_collection_modifyitems(config, items):
    import pytest
    slow = set(slow_files())
    for item in items:
        if Path(str(item.fspath)).name in slow:
            item.add_marker(pytest.mark.slow)
