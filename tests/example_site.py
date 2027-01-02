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

A test that changes the archive does not build its own site from nothing.
It takes its own copy of the built example (about 0.4 s), makes its edit, and
runs the quick build (`fha site --changed`):

    root, out = example_copy(site)                  # linked=True for the preview
    self.addCleanup(shutil.rmtree, root.parent, True)
    ...edit files under root...
    quick_build(site, root, out)

The shared folders themselves are never written to.
"""

from __future__ import annotations

import atexit
import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

_tmp: tempfile.TemporaryDirectory | None = None
_built: dict[tuple, tuple[Path, dict]] = {}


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


def children_lists(page: str) -> list[tuple]:
    """The boxes of Family in brief as [(lead, [(other parent, [child and
    years])])]: what a reader sees, without the HTML."""
    def text(part: str) -> str:
        return ' '.join(re.sub(r'<[^>]+>', ' ', part).split()).replace(' ,', ',')
    out = []
    for part in page.split('<div class="kids"')[1:]:
        part = part[part.index('>') + 1:part.index('</div>')]
        groups = []
        for who, boxes in re.findall(
                r'(?:<p class="kids-with">((?:(?!</p>).)*)</p>\s*)?<ul[^>]*>(.*?)</ul>', part, re.S):
            who = re.sub(r'<span class="kids-count">.*', '', who, flags=re.S)
            groups.append((text(who), [text(li) for li in re.findall(r'<li[^>]*>(.*?)</li>', boxes, re.S)]))
        out.append((text(re.search(r'<p class="kids-head">(.*?)</p>', part, re.S).group(1)), groups))
    return out


def example_site(site, copy: int = 1, linked: bool = False,
                 workbench: bool = False) -> tuple[Path, dict]:
    """(output folder, run_site result) for build number `copy` of the
    example archive's shared site, built with `site.run_site` on first use.
    `linked=True` is the owner's own preview (links into the archive);
    `workbench=True` builds the workbench's pages."""
    key = (copy, linked, workbench)
    if key not in _built:
        root = _archive()
        name = (f'site{copy}' + ('-linked' if linked else '')
                + ('-workbench' if workbench else ''))
        out = Path(_tmp.name) / name
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            res = site.run_site(root, out, linked=linked, workbench=workbench)
        _built[key] = (out, res)
    return _built[key]


_starts: dict[bool, tuple[Path, Path, Path]] = {}


def _snapshot(site, linked: bool) -> tuple[Path, Path, Path]:
    """(folder, built archive path, built site path) of a pristine, built copy
    of the example, with its build record, kept for `example_copy`."""
    if linked not in _starts:
        _archive()
        folder = Path(_tmp.name) / f'start-{int(linked)}'
        built, _res = example_site(site, linked=linked)
        src_root = _archive()
        shutil.copytree(src_root, folder / 'archive')
        shutil.copytree(built, folder / 'site')
        _starts[linked] = (folder, src_root, built)
    return _starts[linked]


def _repoint(path: Path, old: Path, new: Path) -> str:
    text = path.read_text(encoding='utf-8')
    for form in (str, Path.as_posix):
        text = text.replace(json.dumps(form(old), ensure_ascii=False)[1:-1],
                            json.dumps(form(new), ensure_ascii=False)[1:-1])
    return text


def example_copy(site, *, linked: bool = False) -> tuple[Path, Path]:
    """(archive, site folder): the caller's own copy of the built example,
    ready for an edit and `quick_build`. Remove `root.parent` when done."""
    import site_changes
    import site_journal
    import site_noop
    folder, built_root, built_out = _snapshot(site, linked)
    parent = Path(tempfile.mkdtemp(dir=_tmp.name))
    root, out = parent / 'archive', parent / 'site'
    shutil.copytree(folder / 'archive', root)
    shutil.copytree(folder / 'site', out)
    # The build record is named for the site folder's path, so it moves to
    # this copy's name, and the paths it holds point at this copy.
    mdir = root / site_changes.MANIFEST_DIR
    record = mdir / site_changes.manifest_path(root, built_out).name
    journal = site_changes.manifest_path(root, out)
    journal.write_text(_repoint(record, built_root, root), encoding='utf-8')
    record.unlink()
    key = mdir / site_journal.key_path(root, built_out).name
    if key.is_file():
        data = json.loads(_repoint(key, built_root, root))
        data['out'] = site_noop._out_key(out)
        data['journal'] = site_journal.file_sig(journal)
        key.unlink()
        site_journal.key_path(root, out).write_text(json.dumps(data), encoding='utf-8')
    return root, out


def quick_build(site, root: Path, out: Path, *, linked: bool = False) -> dict:
    """Catch the index up with the edit, as every write command does, then
    run the quick build (`fha site --changed`) onto `out`."""
    import index as index_mod
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index_mod.update_index(root, {}, changed=True)
        res = site.run_site(root, out, linked=linked, changed=True)
    assert res['status'] == 'ok', res['messages']
    return res


_edited: dict[tuple, tuple[Path, Path]] = {}


def edited_site(site, key: str, edit, *, linked: bool = False) -> tuple[Path, Path]:
    """(archive, site folder) of the example with `edit(root)` applied and
    quick-built, made once per test run for each edit and `linked`. Several
    classes that start from the same edit share it, so it is read only."""
    # Two test files may pick the same `key`, so the edit's own name is part of it.
    full = (edit.__module__, edit.__qualname__, key, linked)
    if full not in _edited:
        root, out = example_copy(site, linked=linked)
        edit(root)
        quick_build(site, root, out, linked=linked)
        _edited[full] = (root, out)
    return _edited[full]
