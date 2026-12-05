"""
example_site.py - one shared site build of the unmodified example archive.

Several test classes read the shared site built from example-archive exactly
as it is (no edits, default config, `linked=False`). Building it takes a few
seconds, so this builds it once per test process and hands every caller the
same output folder. The folder is read-only to callers: a class that edits the
archive or the output builds its own.

    from example_site import example_site
    out, result = example_site(site_module)       # the first build
    out2, _ = example_site(site_module, copy=2)  # a second, separate build

`copy=2` is a second build of the same copy of the archive, for tests that
check two builds come out byte for byte the same.
"""

from __future__ import annotations

import atexit
import contextlib
import io
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

_tmp: tempfile.TemporaryDirectory | None = None
_built: dict[int, tuple[Path, dict]] = {}


def _archive() -> Path:
    """The process's one copy of example-archive, indexed."""
    global _tmp
    if _tmp is None:
        import index as index_mod
        _tmp = tempfile.TemporaryDirectory()
        atexit.register(_tmp.cleanup)
        root = Path(_tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(root, {})
    return Path(_tmp.name) / 'archive'


def example_site(site, copy: int = 1) -> tuple[Path, dict]:
    """(output folder, run_site result) for build number `copy` of the
    example archive's shared site, built with `site.run_site` on first use."""
    if copy not in _built:
        root = _archive()
        out = Path(_tmp.name) / f'site{copy}'
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            res = site.run_site(root, out, linked=False)
        _built[copy] = (out, res)
    return _built[copy]
