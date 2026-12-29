"""
site_noop.py - "nothing has changed": the quick build that stops at once
(TOOLING §12, "Quick builds").

What the owner gains: `fha site` run when nothing has changed since the last
build of the folder answers in a few seconds, not a minute or two, and
leaves the folder exactly as it was.

How. At the end of every build that finished completely, a small key file is
kept beside the folder's journal (`site_journal.key_path`): everything the
build began from, everything it read from outside the records, and every
file it left in the folder. A quick build (`fha site`, `--changed`) first
compares the archive with that key (`unchanged`). When every part is as it
was, the folder is already what a build would make of it, so the build
stops there: it writes nothing, and leaves the journal, the pending-rebuild
log and the "not ready to share" file as they are. When any part differs,
is missing or cannot be read, the quick build carries on as before. It
never turns into a full build because of this, and never says "up to date"
on doubt.

The key holds, and the check compares:
  - the last build itself: finished and in place, with no page skipped or
    kept, in the same mode, for the same folder, with its journal as that
    build left it (no other build has started since);
  - the day the build ran (the calendar, "coming up", "what's new" and the
    age at which someone is presumed living all depend on it);
  - the tools (`site_changes.site_tools_fingerprint`), Python's, SQLite's
    and the libraries' versions (Jinja2, MarkupSafe, PyYAML, Pillow,
    Markdown), and where ffmpeg and ffprobe are (recordings need them);
  - fha.yaml, every input file (`site_changes.scan_inputs`), the index and
    the photo catalog (size and time, their write-ahead logs too; the
    catalog's content digest when only its time moved), and the owner's
    style sheets (custom.css and `css/`, names and contents);
  - every file outside the records the build read, copied or looked for,
    and every photo-name walk (`_SiteBuilder.external_reads`,
    `photo_name_walks`);
  - every file in the site folder (`site_changes.scan_outputs`): a page
    edited, deleted or added by hand is noticed;
  - the folder's pending-rebuild log, as the build left it.

A build made without an up-to-date photo catalog keeps no key: its photo
section is left out, and the next build must look again. The key also
keeps the build's warnings, and a build that stops at once says them again,
word for word, so a warning that still holds is never lost. A photo added
to the photos folder after a build that kept a key shows after `fha
photoindex` (the check does not walk the photos folder: that walk alone
takes seconds on a large archive).

The key is deleted when any build of the folder starts, so a build that
stops part way leaves none. It is written only by a build that finished
in place on the day it began (`write_key`).

Not used for `--full`, `--fresh`, `--swap`, `--dry-run`, the workbench (fha
serve), or a background build (`site_background.CHILD_ENV`), which keeps its
status for `--watch`. With `--both`, each site checks itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import site_changes
import site_css
import site_journal

KEY_VERSION = 1

# The libraries whose versions can change the bytes of a page.
_LIBRARIES = ('Jinja2', 'MarkupSafe', 'PyYAML', 'Pillow', 'Markdown', 'pypdfium2')


def _sig(path: Path) -> list[int] | None:
    return site_journal.file_sig(path)


def _wal_sig(path: Path) -> list[int] | None:
    """A database's write-ahead log, where a write lands before the file
    itself: its size and time, or None when there is none or it is empty
    (SQLite makes an empty one for any reader)."""
    sig = _sig(Path(str(path) + '-wal'))
    return sig if sig and sig[1] else None


def _out_key(out_dir: Path) -> str:
    try:
        return os.path.normcase(str(Path(out_dir).resolve()))
    except OSError:
        return os.path.normcase(str(out_dir))


def library_versions() -> dict:
    """Python's, SQLite's and the page libraries' versions (None when a
    library is not installed)."""
    from importlib import metadata
    out: dict = {'python': sys.version, 'sqlite': sqlite3.sqlite_version}
    for name in _LIBRARIES:
        try:
            out[name] = metadata.version(name)
        except Exception:  # noqa: BLE001 - not installed, or its record unreadable
            out[name] = None
    return out


def css_state() -> dict | None:
    """The owner's style sheets: {name: sha256 of the contents, or None for
    a custom.css that is not there}. None when the folder of extra sheets
    cannot be read."""
    design = site_css.DESIGN_DIR
    out: dict = {}
    try:
        names = site_css.css_names()
    except site_css.CssFolderError:
        return None
    for rel in ['custom.css'] + [f'{site_css.CSS_FOLDER}/{n}' for n in names]:
        try:
            out[rel] = hashlib.sha256((design / rel).read_bytes()).hexdigest()
        except FileNotFoundError:
            out[rel] = None
        except OSError:
            return None
    return out


def start_state(archive_root: Path, out_dir: Path, *, mode: str, today: str,
                inputs: dict) -> dict:
    """What a build begins from, taken before it reads anything: the part of
    the key a build fills in at its start."""
    root = Path(archive_root)
    index = root / '.cache' / 'index.sqlite'
    photos = root / '.cache' / 'photos.sqlite'
    return {
        'mode': mode,
        'out': _out_key(out_dir),
        'day': today,
        'tools': site_changes.site_tools_fingerprint(),
        'versions': library_versions(),
        'ffmpeg': shutil.which('ffmpeg'),
        'ffprobe': shutil.which('ffprobe'),
        'config': _sig(root / 'fha.yaml'),
        'css': css_state(),
        'index': _sig(index),
        'index_wal': _wal_sig(index),
        'photos': _sig(photos),
        'photos_wal': _wal_sig(photos),
        'inputs': inputs,
    }


def forget(archive_root: Path, out_dir: Path) -> None:
    """Delete the folder's key: a build of it is starting, or its record was
    forgotten. The next quick build then builds."""
    try:
        site_journal.key_path(archive_root, out_dir).unlink()
    except OSError:
        pass


def write_key(archive_root: Path, out_dir: Path, start: dict, *, today: str,
              photos_digest: str | None, external: dict, photo_names: dict,
              outputs: dict, pages: int, finished: str, warnings: list | None = None) -> bool:
    """Keep the key of a build that finished in place: `start` (from
    `start_state`), what it read from outside the records, and the folder as
    it left it, and its warnings, which a build that stops at once says
    again. Not kept when the day changed while it ran. True when kept."""
    if start.get('day') != today or start.get('css') is None:
        return False
    root = Path(archive_root)
    pending = site_changes.pending_rebuild_path(root, site_changes.log_target(out_dir))
    journal = site_journal.journal_path(root, out_dir)
    key = {
        **start,
        'version': KEY_VERSION,
        'photos_digest': photos_digest,
        'external': {str(p): (list(s) if s is not None else None) for p, s in external.items()},
        'photo_names': dict(photo_names),
        'outputs': outputs,
        'pending': _sig(pending),
        'journal': _sig(journal),
        'pages': pages,
        'warnings': list(warnings or []),
        'finished': finished,
    }
    path = site_journal.key_path(root, out_dir)
    tmp = path.with_name(path.name + '.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, 'w', encoding='utf-8', newline='\n') as fh:
            json.dump(key, fh, ensure_ascii=False, separators=(',', ':'))
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError):
        try:
            tmp.unlink()
        except OSError:
            pass
        forget(root, out_dir)
        return False
    return True


def unchanged(archive_root: Path, out_dir: Path, *, mode: str, today: str, inputs: dict,
              photo_walk, index_stale: bool = False) -> tuple[dict | None, dict]:
    """(the last build's key when nothing has changed since it, else None;
    the state now, `start_state`, for the build that carries on).

    `photo_walk(ref)` walks the photos folder for a bare photo name as the
    build does (`_SiteBuilder._photo_name_walk`). `index_stale`: the linked
    preview's index is older than the records (the quick build then says so
    and builds every page). Anything that cannot be read counts as changed."""
    now = start_state(archive_root, out_dir, mode=mode, today=today, inputs=inputs)
    try:
        key = _read_key(archive_root, out_dir)
        if key is None or index_stale or not _same(key, now, archive_root, out_dir, photo_walk):
            return None, now
    except Exception:  # noqa: BLE001 - never "up to date" on doubt
        return None, now
    return key, now


def _read_key(archive_root: Path, out_dir: Path) -> dict | None:
    try:
        with open(site_journal.key_path(archive_root, out_dir), encoding='utf-8') as fh:
            key = json.load(fh)
    except (OSError, ValueError):
        return None
    return key if isinstance(key, dict) and key.get('version') == KEY_VERSION else None


# The parts of `start_state` compared as they are; the photo catalog is
# compared on its own (its digest).
_PLAIN = ('mode', 'out', 'day', 'tools', 'versions', 'ffmpeg', 'ffprobe', 'config', 'css',
          'index', 'index_wal', 'photos_wal', 'inputs')


def _same(key: dict, now: dict, archive_root: Path, out_dir: Path, photo_walk) -> bool:
    root = Path(archive_root)
    if now.get('css') is None:
        return False
    # JSON keeps lists where the state now may hold tuples.
    now = json.loads(json.dumps(now))
    if any(key.get(part) != now.get(part) for part in _PLAIN):
        return False
    if key.get('photos') != now.get('photos'):
        # A rescan that found nothing new changes the catalog's time only.
        if now.get('photos') is None or not key.get('photos_digest'):
            return False
        _sig_now, digest = site_changes.photo_catalog_state(root)
        if digest != key['photos_digest']:
            return False
    if _sig(site_journal.journal_path(root, out_dir)) != key.get('journal'):
        return False
    pending = site_changes.pending_rebuild_path(root, site_changes.log_target(out_dir))
    if _sig(pending) != key.get('pending'):
        return False
    staging = site_journal.staging_dir(out_dir)
    if staging is not None and (staging.exists() or site_journal.is_link(staging)):
        return False
    external = key.get('external')
    walks = key.get('photo_names')
    outputs = key.get('outputs')
    if not isinstance(external, dict) or not isinstance(walks, dict) or not outputs:
        return False
    if any(_sig(Path(path)) != sig for path, sig in external.items()):
        return False
    if any(photo_walk(ref) != found for ref, found in walks.items()):
        return False
    return site_changes.scan_outputs(Path(out_dir)) == outputs


def up_to_date_line(key: dict, site_name: str | None = None) -> str:
    """The one plain line the build prints when it stopped at once."""
    when = _plain_when(key)
    if site_name:
        return (f'Nothing has changed since the last build of {site_name} on {when}; '
                'it is up to date.')
    return f'Nothing has changed since the last build on {when}; the site is up to date.'


def _plain_when(key: dict) -> str:
    """'11 December 2026 at 14:05' from the key's finish time."""
    import datetime
    try:
        at = datetime.datetime.fromisoformat(str(key.get('finished')))
    except ValueError:
        try:
            at = datetime.datetime.fromisoformat(str(key.get('day')))
        except ValueError:
            return str(key.get('day') or 'an earlier day')
        return f'{at.day} {at:%B %Y}'
    return f'{at.day} {at:%B %Y} at {at:%H:%M}'
