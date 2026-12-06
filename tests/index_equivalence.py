"""
index_equivalence.py - is an index that was updated in place the same as a
full rebuild?

A targeted update (`fha index <id>`, `--changed`, and the write commands that
call `index.update_index`) must leave exactly the rows a full rebuild writes:
any difference is a bug in the targeted path (TOOLING §2). These helpers read
every table of `.cache/index.sqlite` row by row, so a test can apply an edit,
run the targeted update, snapshot, rebuild, snapshot again and compare.

    from index_equivalence import assert_matches_full_rebuild
    index.update_index(root, {}, ids=['p-…'])
    assert_matches_full_rebuild(self, root)

Rows are compared as sorted lists, not in insertion order: a targeted update
deletes and re-inserts, so row ids differ from a fresh build's by design.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))

import index  # noqa: E402
from _lib import (  # noqa: E402
    db_mtime, load_fha_yaml, newest_record_mtime, record_manifest_is_stale,
)

# FTS5 keeps its own bookkeeping in shadow tables named after the virtual
# table; their bytes differ with insertion order, while the virtual table's
# own rows (read below) are what every query sees.
_FTS_SHADOW_SUFFIXES = ('_data', '_idx', '_content', '_docsize', '_config')


def _sort_key(row: tuple) -> tuple:
    return tuple((v is None, type(v).__name__, '' if v is None else v) for v in row)


def index_table_rows(db_path: str | Path) -> dict[str, list[tuple]]:
    """{table: sorted rows} for every table in the index, FTS tables included
    (read through the virtual table, never its shadow tables)."""
    conn = sqlite3.connect(str(db_path))
    try:
        entries = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%'").fetchall()
        virtual = {name for name, sql in entries
                   if (sql or '').upper().startswith('CREATE VIRTUAL TABLE')}
        out: dict[str, list[tuple]] = {}
        for name, _sql in entries:
            if any(name == v + s for v in virtual for s in _FTS_SHADOW_SUFFIXES):
                continue
            rows = [tuple(r) for r in conn.execute(f'SELECT * FROM "{name}"')]
            if name == 'meta':
                # Whether a rebuild might warn is not read from any record: a
                # targeted update that met a warning keeps it at '1' until the
                # next rebuild, on purpose (`index.refresh_index`).
                rows = [r for r in rows if r[0] != index._MAY_WARN_KEY]
            out[name] = sorted(rows, key=_sort_key)
        return out
    finally:
        conn.close()


def index_differences(got: dict[str, list[tuple]],
                      want: dict[str, list[tuple]]) -> list[str]:
    """Plain lines naming each table whose rows differ, with up to five rows
    only in each side. Empty when the two indexes match."""
    lines: list[str] = []
    for table in sorted(set(got) | set(want)):
        a, b = got.get(table), want.get(table)
        if a == b:
            continue
        if a is None or b is None:
            lines.append(f'{table}: present in only one index')
            continue
        only_a = [r for r in a if r not in b]
        only_b = [r for r in b if r not in a]
        lines.append(f'{table}: {len(a)} rows after the targeted update, '
                     f'{len(b)} after a full rebuild')
        for r in only_a[:5]:
            lines.append(f'  only targeted: {r!r}'[:400])
        for r in only_b[:5]:
            lines.append(f'  only full:     {r!r}'[:400])
        if not only_a and not only_b:
            lines.append('  (same rows, different counts of a repeated row)')
    return lines


def index_is_fresh(archive_root: str | Path) -> bool:
    """The test every index reader applies (`_lib.open_index_db`): the
    index file is newer than every record file, and the path manifest
    matches the files on disk."""
    archive_root = Path(archive_root)
    mtime = db_mtime(archive_root / '.cache' / 'index.sqlite')
    if mtime is None:
        return False
    return (newest_record_mtime(archive_root) <= mtime
            and not record_manifest_is_stale(archive_root))


def assert_matches_full_rebuild(test, archive_root: str | Path,
                                fha_config: dict | None = None,
                                check_fresh: bool = True) -> None:
    """Fail `test` unless the index at `archive_root`, as it stands, holds
    exactly the rows a full rebuild writes. Leaves the full rebuild in place.

    With `check_fresh` (the default) it first checks the updated index counts
    as fresh, so `fha views` and the write commands would accept it."""
    archive_root = Path(archive_root)
    db_path = archive_root / '.cache' / 'index.sqlite'
    if check_fresh:
        test.assertTrue(index_is_fresh(archive_root),
                        'the updated index reads as stale')
    targeted = index_table_rows(db_path)
    index.build_index(archive_root, fha_config if fha_config is not None
                      else load_fha_yaml(archive_root))
    full = index_table_rows(db_path)
    diff = index_differences(targeted, full)
    test.assertFalse(diff, 'targeted update differs from a full rebuild:\n'
                     + '\n'.join(diff))
