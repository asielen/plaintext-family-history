"""
site_equivalence.py - is a site updated with `fha site --changed` the same as
a full build?

`fha site --changed` rebuilds only the pages an edit reaches and leaves the
rest of the folder as the last build wrote it (tools/site_changes.py). The
folder must end up byte for byte what a full build of the same archive
writes into an empty folder: the same files, the same bytes, nothing extra
and nothing missing. Any difference is a page the plan missed. These
helpers read a site folder file by file, so a test can apply an edit, run
the `--changed` build on top of the previous output, build again from
nothing, and compare.

    from site_equivalence import assert_site_matches_full_build
    site.run_site(root, out, changed=True)
    assert_site_matches_full_build(self, site, root, out)
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
from pathlib import Path

# The ownership marker carries the build date, which can roll over between
# two builds run around midnight; it is not a page. A folder a `--changed`
# build left with a privacy change waiting carries a "not ready to share"
# file a full build removes; tests/test_site_changed.py checks it on its
# own, and compares the rest against only the pages the pending-rebuild log
# names (`site_changes.pending_pages`).
_IGNORED = {'.fha-site'}


def site_files(out_dir: str | Path) -> dict[str, bytes]:
    """{site-relative path: bytes} for every file in a site folder."""
    out_dir = Path(out_dir)
    files: dict[str, bytes] = {}
    for dirpath, _dirs, names in os.walk(out_dir):
        for name in names:
            path = Path(dirpath) / name
            rel = path.relative_to(out_dir).as_posix()
            if rel not in _IGNORED:
                files[rel] = path.read_bytes()
    return files


def site_differences(got: dict[str, bytes], want: dict[str, bytes]) -> list[str]:
    """Plain lines naming each file only one folder has, and each file whose
    bytes differ (up to ten of each). Empty when the folders match."""
    only_got = sorted(set(got) - set(want))
    only_want = sorted(set(want) - set(got))
    differ = sorted(k for k in set(got) & set(want) if got[k] != want[k])
    lines: list[str] = []
    if only_got:
        lines.append(f'{len(only_got)} file(s) a full build does not write: '
                     + ', '.join(only_got[:10]))
    if only_want:
        lines.append(f'{len(only_want)} file(s) missing that a full build writes: '
                     + ', '.join(only_want[:10]))
    if differ:
        lines.append(f'{len(differ)} file(s) differ from a full build: ' + ', '.join(differ[:10]))
    return lines


def full_build_files(site, root: Path, out_dir: Path, *, linked: bool = False) -> dict[str, bytes]:
    """The files a full build of `root` writes into an empty folder beside
    `out_dir` (beside it, because the linked preview links the archive's
    files by paths relative to the site folder)."""
    full = out_dir.parent / (out_dir.name + '-full')
    shutil.rmtree(full, ignore_errors=True)
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            result = site.run_site(root, full, linked=linked)
        if result['status'] != 'ok':
            raise AssertionError(f'full build failed: {result["status"]} {result["messages"]}')
        return site_files(full)
    finally:
        shutil.rmtree(full, ignore_errors=True)
        import site_changes
        site_changes.forget_build(root, full)


def assert_site_matches_full_build(test, site, root: Path, out_dir: Path, *,
                                   linked: bool = False, msg: str = '') -> None:
    """Fail `test` unless `out_dir` holds exactly what a full build of
    `root` writes."""
    lines = site_differences(site_files(out_dir),
                             full_build_files(site, root, out_dir, linked=linked))
    if lines:
        test.fail((msg + ': ' if msg else '') + '; '.join(lines))
