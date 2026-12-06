"""
privacy_equivalence.py - do the privacy decisions a shared build takes from
the index equal the ones a fresh read of every record gives?

`fha index` keeps each clean record's privacy markers in `record_privacy`
(`_lib.IndexedPrivacyFacts`), and the two privacy readers of a shared build,
`_lib.export_privacy` and the site's `_load_restriction_markers`, take them
from there instead of reading every person and source file again. That is
only safe if the answer is exactly the one the files give, so these helpers
work out both and compare them: the whole `ExportPrivacy`, who
`person_withheld` keeps out, and the site's restricted people, sources,
claims and names with its warnings.

    from privacy_equivalence import assert_privacy_matches_records
    assert_privacy_matches_records(self, root)
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))

from _lib import (  # noqa: E402
    IndexedPrivacyFacts, export_privacy, living_carried_to_survivors, load_fha_yaml,
    person_withheld,
)

# tools/site.py under its own name: `import site` is Python's own module.
if 'fha_site' in sys.modules:
    site_mod = sys.modules['fha_site']
else:
    _spec = importlib.util.spec_from_file_location('fha_site', ROOT / 'tools' / 'site.py')
    site_mod = importlib.util.module_from_spec(_spec)
    sys.modules['fha_site'] = site_mod
    _spec.loader.exec_module(site_mod)


class NoIndexFacts:
    """Stands in for `IndexedPrivacyFacts` and vouches for nothing, so every
    record is read from its file, as before the index kept the facts."""

    def get(self, _rel_path: str):
        return None


def _connect(archive_root: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(archive_root / '.cache' / 'index.sqlite'))
    conn.row_factory = sqlite3.Row
    return conn


def export_decisions(archive_root: str | Path, *, from_index: bool) -> dict:
    """The shared export reader's answer, and who it keeps out."""
    archive_root = Path(archive_root)
    conn = _connect(archive_root)
    try:
        facts = None if from_index else NoIndexFacts()
        privacy = export_privacy(conn, archive_root, facts=facts)
        rows = {r['id']: r for r in conn.execute('SELECT * FROM persons')}
        carried = living_carried_to_survivors(conn)
        withheld = sorted(pid for pid, row in rows.items()
                          if person_withheld(conn, row, privacy, rows.get, carried=carried))
        return {
            'restricted_persons': sorted(privacy.restricted_persons),
            'restricted_sources': sorted(privacy.restricted_sources),
            'restricted_claims': sorted(privacy.restricted_claims),
            'unreadable_persons': list(privacy.unreadable_persons),
            'unreadable_sources': list(privacy.unreadable_sources),
            'withheld': withheld,
        }
    finally:
        conn.close()


def site_decisions(archive_root: str | Path, *, from_index: bool) -> dict:
    """The site's own restriction sets and the warnings it prints."""
    archive_root = Path(archive_root)
    conn = _connect(archive_root)
    builder = site_mod._SiteBuilder(conn, archive_root, load_fha_yaml(archive_root),
                                    archive_root / '.cache' / 'privacy-check-site',
                                    linked=False, picture_pool=False)
    try:
        if not from_index:
            builder._privacy_facts_cache = NoIndexFacts()
        builder._load_meta()
        builder._load_restriction_markers()
        return {
            'restricted_persons': sorted(builder.restricted_persons),
            'restricted_sources': sorted(builder.restricted_sources),
            'restricted_claims': sorted(builder.restricted_claims),
            'restricted_names': {pid: sorted(names)
                                 for pid, names in sorted(builder.restricted_names.items())},
            'messages': list(builder.messages),
        }
    finally:
        builder.close()
        conn.close()


def records_answered_by_index(archive_root: str | Path) -> int:
    """How many person and source rows the index vouches for right now."""
    archive_root = Path(archive_root)
    conn = _connect(archive_root)
    try:
        facts = IndexedPrivacyFacts(conn, archive_root)
        paths = [r[0] for r in conn.execute(
            'SELECT path FROM persons UNION ALL SELECT path FROM sources WHERE restricted = 0')]
        return sum(1 for p in paths if p and facts.get(p) is not None)
    finally:
        conn.close()


def privacy_differences(archive_root: str | Path) -> list[str]:
    """Plain lines naming each decision the index answers differently from a
    fresh read of the records. Empty when they agree."""
    lines: list[str] = []
    for kind, decide in (('export', export_decisions), ('site', site_decisions)):
        got = decide(archive_root, from_index=True)
        want = decide(archive_root, from_index=False)
        for key in sorted(set(got) | set(want)):
            if got.get(key) != want.get(key):
                lines.append(f'{kind} {key}: from the index {got.get(key)!r}'[:600])
                lines.append(f'{kind} {key}: from the records {want.get(key)!r}'[:600])
    return lines


def assert_privacy_matches_records(test, archive_root: str | Path) -> None:
    """Fail `test` unless every privacy decision taken from the index equals
    the one a fresh read of the record files gives."""
    diff = privacy_differences(archive_root)
    test.assertFalse(diff, 'the index answers a privacy question differently '
                     'from the records:\n' + '\n'.join(diff))
