"""
site_journal.py - the site build's journal, its staging folder and the swap
(TOOLING §12, "Journal, staging folder and resume").

A full `fha site` on a large archive runs for hours. When it stops (Ctrl+C,
`fha site --stop`, a closed laptop, a crash), the owner should not lose the
hours already spent, and the folder he shares must never be half old and half
new. So a full build writes into a staging folder beside the output
(`generated/site.building/` for `generated/site/`), keeps a journal of every
unit it finishes, and swaps the staging folder in only when the build is done.
The next `fha site` that finds an unfinished staging folder says where the
last build stopped and carries on from there.

THE JOURNAL. `.cache/site-builds/journal-<hash>.jsonl`, one per output
folder, the hash as in the folder's pending-rebuild log name. One JSON object
per line, each with a type `t`:

  head    the first line: the mode, the tools fingerprint, the size and time
          of `fha.yaml`, every input file's size and time, the photo
          catalog's with its content digest (`photos_digest`) and what it said
          of each photo (`photo_facts`), the
          whole-site decisions (`_SiteBuilder.site_decisions`
          'before', privacy included), what each record reaches
          (`site_changes.record_reach`), the Ancestry tree numbers read from
          the sources, whether the build is staged, and the folder built;
  stage   a stage began (its internal key, `site_status.PHASES`);
  unit    one finished record page with its bookkeeping (`_build_unit`'s
          record: the files it wrote, the outside files it read with their
          size and time, the photo walks it looked at, and the record's
          privacy decision as a short hash). Written only after the unit's
          files are. A photo page (`ph:<key>`) or gallery (`g:<id>`) is a
          unit too, with its own inputs and the records it names
          (`site_shared.SharedPages`), so a quick build can keep it;
  links   which shared pages and menu items the record pages written so far
          could link (`site_decisions('after')`, one category at a time, as
          soon as a page has used it), so a resumed build can tell whether a
          page carried over links to something that came or went;
  shared  one finished shared page (or a group of them: the family pages,
          stories, photo pages, galleries), with the files it wrote;
  skipped a page that failed: its record (or page) and the reason;
  built   every unit is done: the 'after' decisions, every outside file
          read, the photo walks, the static files, what the build owns in
          its folder (for the swap), the pages it skipped, and `shared`:
          what every photo page and gallery shares (`global`) and the
          card of each record they name (`cards`);
  end     the folder is complete and in place (after the swap, or at the end
          of a build that wrote in place): the size and time of every file
          in it;
  timings written as a build stops (Ctrl+C, `--stop`): the time each stage
          took so far, so the build that carries on can save the timings of
          the whole build (`site_status.BuildTimer.absorb_report`).

A line cut short by a kill is ignored. A journal with an `end` line is the
folder's build record for `fha site --changed` (`build_record`). Beside it,
a build that finished in place keeps a small key, `last-build-key-<hash>.json`
(`key_path`, `site_noop`), so a quick build with nothing to do can stop at
once without reading the journal. A carried
unit whose files are gone from the staging folder is built again
(`units_missing_files`).

THE STAGING FOLDER AND THE SWAP (`swap`). The old folder is renamed aside
under a name only the tools use (`site.fha-old`), the staging folder takes
its name, and the old one is deleted; one that cannot be deleted is deleted
by the next build, which says so if it still cannot (`clear_leftovers`).
Just before, every file in the old folder the build does not own (anything
outside the build's reset targets, the ownership marker and the "not ready
to share" file) is copied into the staging folder, so the owner's own files
are still there afterwards; a link the owner put there is made again as a
link, never copied through. An output folder that is itself a link is
followed: the build is staged beside, and swapped into, the folder it
points to (`real_folder`). If the swap cannot happen (on Windows, a window
holding a file open), the finished build stays in staging and the next
`fha site` only swaps.

Nothing here decides privacy: the build remakes every privacy decision from
the current records in `Getting ready` and starts over when any differs from
the journal (`_site_payload`).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import time
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from pathlib import Path

JOURNAL_VERSION = 1
JOURNAL_DIR = Path('.cache') / 'site-builds'
# A saved picture's note as a journal names it, among the files a page read.
_SAVED_COPY_RE = re.compile(rb'site-derivatives[\\/]+([0-9a-f]{32})\.json')
STAGING_SUFFIX = '.building'
# The old site's name while the new one takes its place: a name only these
# tools use, so a `site.old` backup of the owner's is never mistaken for it.
ASIDE_SUFFIX = '.fha-old'


def folder_key(out_dir: Path) -> str:
    """The 16-hex name of a site folder in `.cache/site-builds/` and in its
    pending-rebuild log, from the folder's full path."""
    try:
        key = str(Path(out_dir).resolve())
    except OSError:
        key = str(out_dir)
    return hashlib.sha256(os.path.normcase(key).encode('utf-8')).hexdigest()[:16]


def journal_path(archive_root: Path, out_dir: Path) -> Path:
    """Where the journal of the site in `out_dir` lives."""
    return Path(archive_root) / JOURNAL_DIR / f'journal-{folder_key(out_dir)}.jsonl'


def unfinished_path(archive_root: Path, out_dir: Path) -> Path:
    """Where a quick build writes its journal until it has finished: the last
    finished build's own journal stays the folder's record (`site_touched`)."""
    path = journal_path(archive_root, out_dir)
    return path.with_name(path.name + '.unfinished')


def touched_path(archive_root: Path, out_dir: Path) -> Path:
    """Where the files changed in the folder since its last finished build are
    listed (`site_touched`)."""
    return Path(archive_root) / JOURNAL_DIR / f'touched-{folder_key(out_dir)}.txt'


def key_path(archive_root: Path, out_dir: Path) -> Path:
    """Where the key of the folder's last finished build lives, which lets a
    quick build with nothing to do stop at once (`site_noop`)."""
    return Path(archive_root) / JOURNAL_DIR / f'last-build-key-{folder_key(out_dir)}.json'


def legacy_record_path(archive_root: Path, out_dir: Path) -> Path:
    """The build record builds wrote before the journal (one JSON file)."""
    return Path(archive_root) / JOURNAL_DIR / f'{folder_key(out_dir)}.json'


def staging_dir(out_dir: Path) -> Path | None:
    """`generated/site.building/` for `generated/site/`; None for a folder
    with no name of its own to put a sibling beside (a drive's root). For an
    output folder that is a link, beside the folder it points to
    (`real_folder`)."""
    out_dir = real_folder(out_dir)
    if not out_dir.name or out_dir.parent == out_dir:
        return None
    return out_dir.with_name(out_dir.name + STAGING_SUFFIX)


def copy_site(archive_root: Path, src: Path, dest: Path, leave: tuple = ()) -> None:
    """Make the site folder `dest` what `src` is, its build record included,
    so a quick build of `dest` starts from the pages in `src`. Only files
    whose size or time differ are copied, with their times: after one quick
    build that is the few it wrote. The names in `leave` are not copied. The
    record goes first and comes back last, so a copy that stops half way
    leaves a folder the next build does not trust. OSError when a file could
    not be copied or deleted."""
    import site_changes
    forget(archive_root, dest)
    have, want = site_changes.scan_outputs(dest), site_changes.scan_outputs(src)
    for name in leave:
        want.pop(name, None)
    for rel in have.keys() - want.keys():
        _patiently(os.unlink, dest / rel)
    for rel, sig in want.items():
        if have.get(rel) != sig:
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            _patiently(shutil.copy2, src / rel, dest / rel)
    record = journal_path(archive_root, src)
    if record.is_file():
        shutil.copy2(record, journal_path(archive_root, dest))


def _patiently(act, *paths) -> None:
    """`act(*paths)`, tried for a few seconds: on Windows a file that a
    browser or a virus scanner has open for a moment cannot be replaced or
    deleted until it is let go."""
    for wait in (0.1, 0.3, 1, 2, None):
        try:
            act(*paths)
            return
        except FileNotFoundError:
            raise
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)


def file_sig(path: str | Path) -> list[int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_mtime_ns, st.st_size]


def privacy_hash(decisions: dict, rid: str) -> str:
    """One record's privacy decision, as a short hash of every `privacy:`
    category's entry for it (`_SiteBuilder.site_decisions`)."""
    parts = sorted((cat, values.get(rid)) for cat, values in decisions.items()
                   if cat.startswith('privacy:') and isinstance(values, dict))
    return hashlib.sha256(repr(parts).encode('utf-8')).hexdigest()[:12]


# - reading -

@dataclass
class Journal:
    """A journal as read back (`read_journal`)."""
    head: dict
    units: dict[str, dict] = field(default_factory=dict)
    links: dict[str, dict] = field(default_factory=dict)
    stages: list[str] = field(default_factory=list)
    shared: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    # Record pages a quick build of the shared site could not build, whose
    # last good files it kept in the folder: {key: files}. Never a finished
    # unit: the next build builds each again (`kept` lines).
    kept: dict[str, list[str]] = field(default_factory=dict)
    built: dict | None = None
    end: dict | None = None
    timings: dict | None = None     # the stopped runs' timing report, the last one


def units_missing_files(journal: Journal, folder: Path) -> set[str]:
    """The finished units whose files are not all in `folder` any more (a
    page deleted by hand, or taken by antivirus): built again, not trusted."""
    folder = Path(folder)
    return {key for key, line in journal.units.items()
            if any(not (folder / rel).is_file() for rel in (line.get('rec') or {}).get('files') or [])}


def shared_files_missing(journal: Journal, folder: Path) -> bool:
    """Is any file a finished shared page wrote, or any static file the
    finished build copied (vendor scripts, styles), gone from `folder`?"""
    folder = Path(folder)
    static = (journal.built or {}).get('static') or []
    return (any(not (folder / rel).is_file()
                for line in journal.shared for rel in line.get('files') or [])
            or any(not (folder / rel).is_file() for rel in static))


def read_journal(path: Path) -> Journal | None:
    """The journal at `path`, or None when there is none, it is from another
    version of the tools, or a line before the last cannot be read (a last
    line cut short by a kill is ignored)."""
    try:
        with open(path, encoding='utf-8') as fh:
            lines = fh.read().split('\n')
    except (OSError, UnicodeDecodeError):
        return None
    if lines and lines[-1] == '':
        lines.pop()
    journal: Journal | None = None
    for n, text in enumerate(lines):
        try:
            line = json.loads(text)
        except ValueError:
            if n == len(lines) - 1 and journal is not None:
                break             # the last line, cut short
            return None
        if not isinstance(line, dict):
            return None
        kind = line.get('t')
        if journal is None:
            if kind != 'head' or line.get('version') != JOURNAL_VERSION:
                return None
            journal = Journal(head=line)
            continue
        if kind == 'unit' and isinstance(line.get('key'), str):
            journal.units[line['key']] = line
        elif kind == 'links':
            for cat, value in (line.get('parts') or {}).items():
                journal.links.setdefault(cat, value)
        elif kind == 'stage':
            journal.stages.append(str(line.get('key')))
        elif kind == 'shared':
            journal.shared.append(line)
        elif kind == 'skipped':
            journal.skipped.append(line)
        elif kind == 'kept' and isinstance(line.get('key'), str):
            journal.kept[line['key']] = [str(f) for f in line.get('files') or []]
        elif kind == 'built':
            journal.built = line
        elif kind == 'end':
            journal.end = line
        elif kind == 'timings' and isinstance(line.get('report'), dict):
            journal.timings = line['report']
    return journal


def preview_copies(journals: Path) -> set[str] | None:
    """The names of the saved pictures (`.cache/site-derivatives/`) that the
    previews on disk draw, read from the journals in the folder `journals`,
    so tidying the saved pictures never breaks a preview the owner already
    has. None when a preview cannot say: its last build did not finish, so
    its folder still holds the build before, or its journal cannot be read.
    A preview whose folder is gone draws nothing."""
    names: set[str] = set()
    try:
        for path in sorted(Path(journals).glob('journal-*.jsonl')):
            with open(path, 'rb') as fh:
                head = json.loads(fh.readline())
                if head.get('mode') != 'linked':
                    continue
                # A journal from before the folder was kept in it is read as usual.
                if head.get('out') and not os.path.isdir(head['out']):
                    continue
                if path.with_name(path.name.replace('journal-', 'touched-', 1)).with_suffix('.txt').exists():
                    return None     # pages changed since (`site_touched`)
                last = b''
                for last in fh:
                    names.update(m.decode() for m in _SAVED_COPY_RE.findall(last))
            if not last.startswith(b'{"t":"end"'):
                return None
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    return names


def build_record(journal: Journal | None) -> dict | None:
    """The finished build's record as `fha site --changed` reads it
    (`site_changes.plan_changed_build`), or None when the journal is not of a
    finished build that is in place."""
    if journal is None or journal.built is None or journal.end is None:
        return None
    return _record(journal, outputs=journal.end.get('outputs'))


def resume_record(journal: Journal) -> dict:
    """What a resumed build plans from: the stopped build's record, with
    only the units it finished. No folder listing: the staging folder was
    still being written."""
    return _record(journal, outputs=None)


def _record(journal: Journal, *, outputs) -> dict:
    import site_changes
    head, built = journal.head, journal.built or {}
    external: dict = {}
    walks: dict = {}
    for line in journal.units.values():
        external.update(line.get('reads') or {})
        walks.update(line.get('walks') or {})
    external.update(built.get('external') or {})
    walks.update(built.get('photo_names') or {})
    return {
        'version': site_changes.MANIFEST_VERSION,
        'mode': head.get('mode'),
        'tools': head.get('tools'),
        'inputs': head.get('inputs') or {},
        'photos': head.get('photos'),
        'photos_digest': head.get('photos_digest'),
        'photo_facts': head.get('photo_facts'),
        'external': external,
        'decisions': {**(head.get('decisions') or {}), **(built.get('decisions') or {})},
        'reach': head.get('reach') or {},
        'static': built.get('static') or [],
        'units': {key: line.get('rec') or {} for key, line in journal.units.items()},
        'kept': dict(journal.kept),
        'ancestry': head.get('ancestry'),
        'photo_names': walks,
        'shared': built.get('shared') or {},
        'outputs': outputs,
    }


def head_mismatch(head: dict, *, mode: str, tools: str, config: list | None,
                  css: list | None = None) -> str | None:
    """Why a journal's first line cannot be trusted any more, in plain
    words, or None."""
    if head.get('mode') != mode:
        return f"the last build of this folder was a {_MODE_WORDS.get(head.get('mode'), 'different')} build"
    if head.get('tools') != tools:
        return 'the tools have changed since it stopped'
    if head.get('config') != config:
        return 'fha.yaml has changed since it stopped'
    if css is not None and (head.get('css') or []) != css:
        # Every page written before the stop links the old list of sheets.
        return 'a style sheet was added or taken away since it stopped'
    return None


_MODE_WORDS = {'standalone': 'shared', 'linked': 'preview', 'workbench': 'workbench'}


# - where the last build stopped, in words -

_UNIT_STAGES = {'sources': 's', 'persons': 'p', 'places': 'l', 'events': 'e'}


def where_it_stopped(journal: Journal, totals: dict[str, int]) -> str:
    """The plain sentence a build says when it carries on from a stopped
    one: "The last build stopped during Person pages, with 4,502 of 6,410
    written. Carrying on from there." `totals` is how many record pages of
    each kind ('s', 'p', 'l', 'e') this build has."""
    import site_status
    if journal.built is not None:
        if journal.skipped:
            n = len(journal.skipped)
            return (f'The last build finished with {n} page{"s" if n != 1 else ""} it could not '
                    'build. Trying those again.')
        return 'The last build finished but was not put in place. Putting it in place now.'
    stage = journal.stages[-1] if journal.stages else 'ready'
    group = site_status.PHASE_GROUP.get(stage, 'Getting ready')
    kind = _UNIT_STAGES.get(stage)
    if kind:
        done = sum(1 for key in journal.units if key.startswith(kind + ':'))
        total = max(totals.get(kind, 0), done)
        if done:
            return (f'The last build stopped during {group}, with {done:,} of {total:,} '
                    'written. Carrying on from there.')
    return f'The last build stopped during {group}. Carrying on from there.'


# - writing -

class JournalWriter:
    """Appends lines to a journal. A journal that cannot be written costs
    only the resume: the build goes on, and the next one starts over."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._fh = None
        self.broken = False

    def start(self, head: dict, carried: list[dict] = ()) -> None:
        """Begin the journal afresh: the first line, then the lines carried
        over from a stopped build, written whole before any new line."""
        self.close()
        tmp = self.path.with_suffix('.tmp')
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(_dump({**head, 't': 'head', 'version': JOURNAL_VERSION}))
                for line in carried:
                    fh.write(_dump(line))
            os.replace(tmp, self.path)
            self._fh = open(self.path, 'a', encoding='utf-8', newline='\n')
        except OSError:
            self.broken = True
            try:
                tmp.unlink()
            except OSError:
                pass

    def write(self, line: dict) -> None:
        if self._fh is None:
            return
        try:
            self._fh.write(_dump(line))
            self._fh.flush()
        except (OSError, ValueError):
            self.broken = True
            self.close()

    def finish_as(self, path: Path) -> bool:
        """The build is done: its journal becomes the folder's record."""
        self.close()
        if self.broken:
            return False
        try:
            os.replace(self.path, path)
        except OSError:
            self.broken = True
            return False
        self.path = Path(path)
        return True

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None


def _dump(line: dict) -> str:
    return json.dumps(line, ensure_ascii=False, separators=(',', ':'), default=_jsonable) + '\n'


def _jsonable(value):
    if isinstance(value, AbstractSet):
        return sorted(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f'not JSON: {type(value).__name__}')


def forget(archive_root: Path, out_dir: Path) -> None:
    """Remove the folder's journal (and a build record from before it, the
    key of its last finished build, and what a later one left)."""
    for path in (journal_path(archive_root, out_dir), legacy_record_path(archive_root, out_dir),
                 key_path(archive_root, out_dir), unfinished_path(archive_root, out_dir),
                 touched_path(archive_root, out_dir)):
        try:
            path.unlink()
        except OSError:
            pass


# - the staging folder and the swap -

def is_link(path: Path | str) -> bool:
    """Is `path` a link to somewhere else: a symlink, or on Windows a
    junction or any other reparse point (which `os.path.islink` misses)?"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, 'st_file_attributes', 0)
    return bool(attrs & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400))


def real_folder(out_dir: Path) -> Path:
    """The folder a site really lives in. An output folder that is a link
    (a junction into a synced or shared folder) is followed: the build is
    staged beside, and swapped into, the folder it points to, so the link
    keeps pointing at the new site."""
    out_dir = Path(out_dir)
    if is_link(out_dir):
        return Path(os.path.realpath(out_dir))
    return out_dir


def owner_files(folder: Path, owned: list[str]) -> list[str]:
    """The files in a site folder the build does not own: everything outside
    `owned` (site-relative paths of the build's reset targets, the marker and
    the "not ready to share" file), as site-relative paths. A link the
    owner put there (a junction to a photos folder) is listed itself and
    never walked into."""
    owned_set = {o.strip('/') for o in owned}
    out: list[str] = []
    folder = Path(folder)
    if not folder.is_dir():
        return out
    for dirpath, dirs, files in os.walk(folder):
        rel_dir = os.path.relpath(dirpath, folder).replace('\\', '/')
        rel_dir = '' if rel_dir == '.' else rel_dir + '/'
        walk = []
        for d in sorted(dirs):
            if (rel_dir + d) in owned_set:
                continue
            if is_link(os.path.join(dirpath, d)):
                out.append(rel_dir + d)
            else:
                walk.append(d)
        dirs[:] = walk
        for name in sorted(files):
            rel = rel_dir + name
            if rel not in owned_set:
                out.append(rel)
    return out


def copy_owner_files(old: Path, staging: Path, owned: list[str]) -> None:
    """Copy each of the owner's own files from the old folder into the
    staging folder (`owner_files`), keeping their times, so they are still
    there after the swap. A copy already in the staging folder (from a swap
    that could not finish) is kept only when its size and time still match:
    a file edited since, or a copy cut short, is copied again. A link is
    made again as a link."""
    for rel in owner_files(old, owned):
        src, dest = Path(old) / rel, Path(staging) / rel
        if is_link(src):
            if not (dest.exists() or is_link(dest)):
                dest.parent.mkdir(parents=True, exist_ok=True)
                _copy_link(src, dest)
            continue
        if dest.is_file() and file_sig(dest) == file_sig(src):
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)


def _copy_link(src: Path, dest: Path) -> None:
    target = os.path.realpath(src)
    if os.name == 'nt' and getattr(os.path, 'isjunction', lambda _p: False)(src):
        import _winapi
        _winapi.CreateJunction(target, str(dest))
    else:
        os.symlink(target, dest, target_is_directory=os.path.isdir(target))


def remove_tree(folder: Path) -> None:
    """Delete a folder this build made (a staging folder, an old folder set
    aside), never following a link in it: a link is removed, not what it
    points to."""
    folder = Path(folder)
    if is_link(folder):
        try:
            os.unlink(folder)
        except (IsADirectoryError, PermissionError):
            os.rmdir(folder)          # a junction
        return
    if not folder.exists():
        return
    if not folder.is_dir():
        folder.unlink()
        return
    shutil.rmtree(folder)


def aside_folders(out_dir: Path) -> list[Path]:
    """The old sites the swap set aside beside `out_dir` and has not
    deleted yet: `site.fha-old`, `site.fha-old-2`, ..., oldest name first.
    Only these tool-made names are ever touched: a `site.old` backup of the
    owner's is not one."""
    out_dir = Path(out_dir)
    base = out_dir.name + ASIDE_SUFFIX
    found: list[tuple[int, Path]] = []
    try:
        entries = list(os.scandir(out_dir.parent))
    except OSError:
        return []
    for entry in entries:
        name = entry.name
        if name == base:
            n = 1
        elif name.startswith(base + '-') and name[len(base) + 1:].isdigit():
            n = int(name[len(base) + 1:])
        else:
            continue
        if entry.is_dir(follow_symlinks=False):
            found.append((n, Path(entry.path)))
    return [path for _n, path in sorted(found)]


def clear_leftovers(out_dir: Path) -> list[tuple[Path, str]]:
    """Delete the old sites set aside beside `out_dir` that a swap could
    not delete (a window held a file open). The ones that still cannot be
    deleted, each with the reason, so the build can say so."""
    left: list[tuple[Path, str]] = []
    for path in aside_folders(real_folder(out_dir)):
        try:
            remove_tree(path)
        except OSError as e:
            left.append((path, _why(e)))
    return left


def swap(out_dir: Path, staging: Path, owned: list[str]) -> str | None:
    """Put the finished build in `staging` in place of `out_dir`: copy the
    owner's own files over, rename the old folder aside (under a name only
    the tools use, `aside_folders`), rename the staging folder in, delete
    the old one. An output folder that is a link swaps the folder it points
    to (`real_folder`). None when done, else the reason it could not be
    done (the finished build is still in staging, the old folder as it
    was). An old folder that cannot be deleted is left for
    `clear_leftovers`."""
    out_dir, staging = real_folder(out_dir), Path(staging)
    if out_dir.exists():
        old: Path | None = out_dir
    else:
        earlier = aside_folders(out_dir)
        old = earlier[-1] if earlier else None   # an earlier swap stopped half way
    if old is not None:
        try:
            copy_owner_files(old, staging, owned)
        except OSError as e:
            return f'your own files in {out_dir.name} could not be copied over ({_why(e)})'
    aside = None
    if out_dir.exists():
        aside = _free_name(out_dir.with_name(out_dir.name + ASIDE_SUFFIX))
        try:
            os.replace(out_dir, aside)
        except OSError as e:
            return _why(e)
    try:
        os.replace(staging, out_dir)
    except OSError as e:
        if aside is not None:
            try:
                os.replace(aside, out_dir)
            except OSError:
                pass
        return _why(e)
    if aside is not None:
        try:
            remove_tree(aside)
        except OSError:
            pass                      # `clear_leftovers` says so and tries again
    return None


def _free_name(path: Path) -> Path:
    if not (path.exists() or is_link(path)):
        return path
    n = 2
    while True:
        cand = path.with_name(f'{path.name}-{n}')
        if not (cand.exists() or is_link(cand)):
            return cand
        n += 1


def _why(e: OSError) -> str:
    return e.strerror or str(e)
