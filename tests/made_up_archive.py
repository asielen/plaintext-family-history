"""
made_up_archive.py - example-archive with made-up families and records added.

A tool that is quick on the example archive can still slow down, or fill the
memory, as an archive grows. `make_archive` builds one of any size, so a test
can count what a command opens, reads or holds on a small archive and on one
several times as large.

    root = make_archive(folder, families=5, sources=50)

Each family is a couple and three children, the first parent curated. Each
source is a captured census record of one family, with a saved web page and the
site's data beside it. The same numbers always give the same files.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import tracemalloc
from collections import Counter
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
_WHO = ('father', 'mother', 'son', 'daughter', 'infant')
_GIVEN = ('Tobias', 'Ellen', 'Calvin', 'Frances', 'Ethel')


def person_id(family: int, who: int) -> str:
    return f'p-{family:08d}{who:02d}'


def person_path(root: Path, family: int, who: int) -> Path:
    folder = 'connections' if who == 0 else 'stubs'
    return (root / 'people' / folder
            / f'quenby{family}__{_GIVEN[who].lower()}_{person_id(family, who)}.md')


def source_id(n: int) -> str:
    return f's-{n:010d}'


def source_path(root: Path, n: int) -> Path:
    return root / 'sources' / 'census' / f'census-{n}_{source_id(n)}.md'


def _add_person(root: Path, family: int, who: int) -> None:
    curated = who == 0
    name = f'{_GIVEN[who]} Quenby{family}'
    lines = ['---', f'id: {person_id(family, who)}', f'name: {name}',
             f"sex: {'F' if who in (1, 3, 4) else 'M'}", 'living: false',
             f"tier: {'curated' if curated else 'stub'}", 'created: 2026-01-01', '---', '']
    if curated:
        lines += [f'# {name}', '', '**Born:** about 1840', '', '## Biography', '',
                  f'{name} farmed near Fairview. [[{source_id(family)}]]', '',
                  '## Stories', '', '## Research Notes', '', '## Friends & Family', '']
    person_path(root, family, who).write_text('\n'.join(lines), encoding='utf-8')


def _claim(n: int, k: int, kind: str, value: str, people: list[str], roles: str, date: str) -> str:
    return (f'- value: {value}\n  id: c-{n:08d}{k:02d}\n  type: {kind}\n'
            f'  persons: [{", ".join(people)}]\n  roles:\n{roles}  date: {date}\n'
            '  status: accepted\n  reviewed: 2026-01-02\n  confidence: medium\n'
            '  information: primary\n  evidence: direct\n')


def _add_source(root: Path, n: int, families: int, site_rows: int) -> None:
    family = n % families
    father, mother, *children = (person_id(family, who) for who in range(5))
    child = children[n % 3]
    site = ('ancestry', 'fs')[(n // families) % 2]
    stem = f'census-{n}'
    page, data = f'{stem}-webpage_{source_id(n)}.html', f'{stem}-data_{source_id(n)}.json'
    link = ('https://www.ancestry.com/search/collections/8054/records/1' if site == 'ancestry'
            else 'https://www.familysearch.org/ark:/61903/1')
    claims = [
        _claim(n, 0, 'residence', f'The Quenby{family} household at Fairview', [father, mother],
               f'    head: {father}\n', '1850-06'),
        _claim(n, 1, 'birth', f'A child of Tobias Quenby{family}', [child, father, mother],
               f'    child: {child}\n    parent: [{father}, {mother}]\n', str(1860 + n % 3)),
        _claim(n, 2, 'marriage', f'Tobias and Ellen Quenby{family}', [father, mother],
               f'    spouse: [{father}, {mother}]\n', '1858')]
    source_path(root, n).write_text(
        f'---\nid: {source_id(n)}\ntitle: 1850 census, Quenby{family} household, copy {n}\n'
        f'source_type: census\nsource_date: 1850\ncitation: 1850 U.S. census ({link})\n'
        f'people: [{father}, {mother}]\nfiles:\n'
        f'  - file: documents/census/{page}\n    role: webpage\n'
        f'  - file: documents/census/{data}\n    role: site-data\n'
        'created: 2026-01-01\n---\n\n## Claims\n```yaml\n' + '\n'.join(claims)
        + '```\n\n## Notes\n' + f'Household {n}, near the mill at Fairview. ' * 20 + '\n',
        encoding='utf-8')
    folder = root / 'documents' / 'census'
    (folder / page).write_text(
        f'<html><body><p>Tobias Quenby{family}, household {n}</p></body></html>', encoding='utf-8')
    (folder / data).write_text(json.dumps({
        'record': {'name': f'Tobias Quenby{family}', 'url': link,
                   'collectionId': '1401638' if site == 'fs' else '8054',
                   'fields': {'Age': '10'}},
        'rows': [{'line': r, 'name': f'Person {n} {r}', 'born': 1800 + r % 50}
                 for r in range(site_rows)]}), encoding='utf-8')


def make_archive(root: Path, families: int, sources: int, site_rows: int = 20) -> Path:
    shutil.copytree(REPO / 'example-archive', root,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    for family in range(families):
        for who in range(5):
            _add_person(root, family, who)
    for n in range(sources):
        _add_source(root, n, families, site_rows)
    return root


# ── Counting ─────────────────────────────────────────────────────────────────

_opened: list[str] | None = None


def _on_event(event: str, args: tuple) -> None:
    if _opened is not None and event == 'open' and isinstance(args[0], (str, Path)):
        _opened.append(str(args[0]))


@contextlib.contextmanager
def files_opened(root: Path):
    """How often each file under `root` is opened, by archive path. Python
    reports every opening to an audit hook, which can be added but never
    taken away, so there is one for the whole test run."""
    global _opened
    if not getattr(files_opened, 'listening', False):
        sys.addaudithook(_on_event)
        files_opened.listening = True
    counts: Counter = Counter()
    _opened = seen = []
    try:
        yield counts
    finally:
        _opened = None
        prefix = str(root)
        counts.update(Path(name).relative_to(root).as_posix() for name in seen
                      if name.startswith(prefix))


def most_memory(call) -> tuple[object, int]:
    """What `call()` returns, and the most memory (bytes) it held at once."""
    tracemalloc.start()
    try:
        result = call()
        return result, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@contextlib.contextmanager
def files_asked_about():
    """The files whose size, time or presence is asked of the disk by name, in
    a list. What a folder listing says of its files (`DirEntry`) is not
    counted, though Linux asks the disk again for it: on Windows the listing
    carries the answer, so the count means the same on every system.

    One call can be listed twice, since `os.path.getmtime` asks `os.stat`. So
    compare two counts, and do not read one as an exact number."""
    asked: list[str] = []

    def noting(real):
        def ask(path, *args, **kwargs):
            asked.append(str(path))
            return real(path, *args, **kwargs)
        return ask

    with contextlib.ExitStack() as patches:
        for module, names in ((os, ('stat', 'lstat')),
                              (Path, ('stat', 'lstat')),
                              (os.path, ('getmtime', 'getsize', 'exists', 'lexists',
                                         'isfile', 'isdir', 'islink'))):
            for name in names:
                patches.enter_context(
                    mock.patch.object(module, name, noting(getattr(module, name))))
        yield asked
