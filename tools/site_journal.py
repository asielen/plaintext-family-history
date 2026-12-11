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
          catalog's, the whole-site decisions (`_SiteBuilder.site_decisions`
          'before', privacy included), what each record reaches
          (`site_changes.record_reach`), the Ancestry tree numbers read from
          the sources, and whether the build is staged;
  stage   a stage began (its internal key, `site_status.PHASES`);
  unit    one finished record page with its bookkeeping (`_build_unit`'s
          record: the files it wrote, the outside files it read with their
          size and time, the photo walks it looked at, and the record's
          privacy decision as a short hash). Written only after the unit's
          files are;
  links   which shared pages and menu items the record pages written so far
          could link (`site_decisions('after')`, one category at a time, as
          soon as a page has used it), so a resumed build can tell whether a
          page carried over links to something that came or went;
  shared  one finished shared page (or a group of them: the family pages,
          stories, photo pages, galleries), with the files it wrote;
  skipped a page that failed: its record (or page) and the reason;
  built   every unit is done: the 'after' decisions, every outside file
          read, the photo walks, the static files, what the build owns in
          its folder (for the swap) and the pages it skipped;
  end     the folder is complete and in place (after the swap, or at the end
          of a build that wrote in place): the size and time of every file
          in it.

A line cut short by a kill is ignored. A journal with an `end` line is the
folder's build record for `fha site --changed` (`build_record`).

THE STAGING FOLDER AND THE SWAP (`swap`). The old folder is renamed aside,
the staging folder takes its name, and the old one is deleted. Just before,
every file in the old folder the build does not own (anything outside the
build's reset targets, the ownership marker and the "not ready to share"
file) is copied into the staging folder, so the owner's own files are still
there afterwards. If the swap cannot happen (on Windows, a window holding a
file open), the finished build stays in staging and the next `fha site`
only swaps.

Nothing here decides privacy: the build remakes every privacy decision from
the current records in `Getting ready` and starts over when any differs from
the journal (`_site_payload`).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

JOURNAL_VERSION = 1
JOURNAL_DIR = Path('.cache') / 'site-builds'
STAGING_SUFFIX = '.building'
ASIDE_SUFFIX = '.old'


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


def legacy_record_path(archive_root: Path, out_dir: Path) -> Path:
    """The build record builds wrote before the journal (one JSON file)."""
    return Path(archive_root) / JOURNAL_DIR / f'{folder_key(out_dir)}.json'


def staging_dir(out_dir: Path) -> Path | None:
    """`generated/site.building/` for `generated/site/`; None for a folder
    with no name of its own to put a sibling beside (a drive's root)."""
    out_dir = Path(out_dir)
    if not out_dir.name or out_dir.parent == out_dir:
        return None
    return out_dir.with_name(out_dir.name + STAGING_SUFFIX)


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
    built: dict | None = None
    end: dict | None = None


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
        elif kind == 'built':
            journal.built = line
        elif kind == 'end':
            journal.end = line
    return journal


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
        'external': external,
        'decisions': {**(head.get('decisions') or {}), **(built.get('decisions') or {})},
        'reach': head.get('reach') or {},
        'static': built.get('static') or [],
        'units': {key: line.get('rec') or {} for key, line in journal.units.items()},
        'ancestry': head.get('ancestry'),
        'photo_names': walks,
        'outputs': outputs,
    }


def head_mismatch(head: dict, *, mode: str, tools: str, config: list | None) -> str | None:
    """Why a journal's first line cannot be trusted any more, in plain
    words, or None."""
    if head.get('mode') != mode:
        return f"the last build of this folder was a {_MODE_WORDS.get(head.get('mode'), 'different')} build"
    if head.get('tools') != tools:
        return 'the tools have changed since it stopped'
    if head.get('config') != config:
        return 'fha.yaml has changed since it stopped'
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
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f'not JSON: {type(value).__name__}')


def forget(archive_root: Path, out_dir: Path) -> None:
    """Remove the folder's journal (and a build record from before it)."""
    for path in (journal_path(archive_root, out_dir), legacy_record_path(archive_root, out_dir)):
        try:
            path.unlink()
        except OSError:
            pass


# - the staging folder and the swap -

def owner_files(folder: Path, owned: list[str]) -> list[str]:
    """The files in a site folder the build does not own: everything outside
    `owned` (site-relative paths of the build's reset targets, the marker and
    the "not ready to share" file), as site-relative paths."""
    owned_set = {o.strip('/') for o in owned}
    out: list[str] = []
    folder = Path(folder)
    if not folder.is_dir():
        return out
    for dirpath, dirs, files in os.walk(folder):
        rel_dir = os.path.relpath(dirpath, folder).replace('\\', '/')
        rel_dir = '' if rel_dir == '.' else rel_dir + '/'
        dirs[:] = sorted(d for d in dirs if (rel_dir + d) not in owned_set
                         and not os.path.islink(os.path.join(dirpath, d)))
        for name in sorted(files):
            rel = rel_dir + name
            if rel not in owned_set:
                out.append(rel)
    return out


def copy_owner_files(old: Path, staging: Path, owned: list[str]) -> None:
    """Copy each of the owner's own files from the old folder into the
    staging folder (`owner_files`), keeping their times, so they are still
    there after the swap. A file the staging folder already has is left."""
    for rel in owner_files(old, owned):
        dest = Path(staging) / rel
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(old) / rel, dest)


def remove_tree(folder: Path) -> None:
    """Delete a folder this build made (a staging folder, an old folder set
    aside), never following a link inside it."""
    folder = Path(folder)
    if not folder.exists() and not folder.is_symlink():
        return
    if folder.is_symlink() or not folder.is_dir():
        folder.unlink()
        return
    shutil.rmtree(folder)


def swap(out_dir: Path, staging: Path, owned: list[str]) -> str | None:
    """Put the finished build in `staging` in place of `out_dir`: copy the
    owner's own files over, rename the old folder aside, rename the staging
    folder in, delete the old one. None when done, else the reason it could
    not be done (the finished build is still in staging, the old folder as
    it was)."""
    out_dir, staging = Path(out_dir), Path(staging)
    aside = out_dir.with_name(out_dir.name + ASIDE_SUFFIX)
    old = out_dir
    if aside.exists():
        if out_dir.exists():
            try:
                remove_tree(aside)    # left by an earlier swap that could not delete it
            except OSError:
                aside = _free_name(aside)
        else:
            old = aside               # an earlier swap stopped half way
    try:
        copy_owner_files(old, staging, owned)
    except OSError as e:
        return f'your own files in {out_dir.name} could not be copied over ({_why(e)})'
    if old == out_dir and out_dir.exists():
        try:
            os.replace(out_dir, aside)
        except OSError as e:
            return _why(e)
    try:
        os.replace(staging, out_dir)
    except OSError as e:
        try:
            os.replace(aside, out_dir)
        except OSError:
            pass
        return _why(e)
    try:
        remove_tree(aside)
    except OSError:
        pass                          # the next swap tries again
    return None


def _free_name(path: Path) -> Path:
    n = 2
    while True:
        cand = path.with_name(f'{path.name}-{n}')
        if not cand.exists():
            return cand
        n += 1


def _why(e: OSError) -> str:
    return e.strerror or str(e)
