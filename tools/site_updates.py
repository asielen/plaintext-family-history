#!/usr/bin/env python3
"""
site_updates.py - which pages of a built site an update of the tools changes.

After `fha update-tools`, the next `fha site` writes again only the pages the
update changes. On a site of 66,000 pages, a better page for books used to
cost the hours of a full build; now it costs the pages of the books.

TWO QUESTIONS, each answered by a file shipped beside this one:

  - Did anything a page is made from change? `site_code.json` keeps a hash of
    the code and templates that make the pages, worked out from the source by
    `site_code.py`. A change to `lint.py`, the README or a shared function no
    page uses leaves it as it was, and the next build is a quick one. The
    files a site only holds a copy of (its scripts, style sheets, fonts and
    drawings) have a hash of their own (`copied_fingerprint`): when only that
    moved, the quick build copies them afresh and writes no page for it.

  - Then which pages? `site_updates.json` is a list with one entry for every
    change to that code, oldest first:

        {"what": "A book's page shows its saved pages",
         "pages": ["sources:book"],
         "code": "<the hash after the change>", "every_page": "<...>"}

    The build's record keeps the hash it was built by, so the entries after
    that one are what has changed since (`pages_changed_since`).

A DOUBT MEANS A FULL BUILD: a record whose hash is not in the list (made
before the list existed, or by tools somebody edited), a tool edited here, an
update cut short, an entry that says `all`, or an entry naming a kind of page
this file does not know. An entry for a change to what the shared site leaves
out, or to the frame of every page, must say `all`: `site_code.py` keeps a hash
of that code (`every_page`) to hold the author to it.

`pages` holds any of `KINDS`, or `sources:<source_type>`; an empty list says
the change reaches no page. The home page, the lists, the charts and the other
pages in `ALWAYS_BUILT` are made by every quick build, so naming one only
tells the owner what is new. How to add an entry: AGENTS_TOOLING.md.

Run by `fha update-tools` (`python site_updates.py --root ARCHIVE`), it prints
what the next site build will be (`next_build_lines`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import site_css
from _lib import code_file_hash

TOOLS_DIR = Path(__file__).resolve().parent
CODE_FILE = 'site_code.json'
LIST_FILE = 'site_updates.json'

# What an entry may name, and how `fha update-tools` says it.
RECORD_PAGES = {
    'sources': "every source's page",
    'people': "every person's page",
    'places': "every place's page",
    'events': "every event's page",
    'photos': 'the photo pages and galleries',
}
ALWAYS_BUILT = {
    'home': 'the home page',
    'lists': 'the lists of people, places and records',
    'families': 'the family pages',
    'stories': 'the story pages',
    'calendar': 'the calendar',
    'statistics': 'the Statistics page',
    'charts': 'the family tree charts',
    'related': 'the page that says how two people are related',
    'map': 'the map',
    'graves': 'the graves page',
    'questions': 'the questions and Records differ pages',
    'whats-new': "the What's new pages",
    'discoveries': 'the Discoveries page',
    'search': 'the search page',
}
ALL = 'all'
KINDS = {ALL: 'every page', **RECORD_PAGES, **ALWAYS_BUILT}
_TYPED_SOURCES = 'sources:'

# Folders whose every file the pages read: one more or one fewer is a change.
_PAGE_FOLDERS = ('templates', 'census_fields')
_SCRIPTS = 'templates/vendor/'
# Drawings a page links: which ones there are decides a page's links, what
# is in them does not (`site._SiteBuilder._symbol_href`).
DRAWINGS = ('symbols', 'placeholders')


def is_copied(rel: str) -> bool:
    """Is this file of the tools folder (`rel`, with `/`) only copied into
    the site, so that a change to it changes no page?"""
    return rel.startswith(_SCRIPTS) or rel in ('templates/workbench/workbench.css',
                                               'templates/workbench/workbench.js')


def _files_in(folder: Path) -> list[str]:
    """Every file under `folder`, as paths relative to it with `/`."""
    if not folder.is_dir():
        return []
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*')
                  if p.is_file() and '__pycache__' not in p.parts)


def page_files(tools: Path) -> list[str]:
    """The files of the tools folder that pages are drawn from, as against
    the code: the templates and the census headings. The world outline is a
    script the map loads and also what a place's small map is drawn from."""
    return [f'{top}/{rel}' for top in _PAGE_FOLDERS for rel in _files_in(tools / top)
            if not is_copied(f'{top}/{rel}')] + [f'{_SCRIPTS}fha-world.js']


def drawing_names(design: Path) -> list[str]:
    """The names of the drawings a page may link."""
    return [f'{top}/{rel}' for top in DRAWINGS for rel in _files_in(design / top)]


def copied_fingerprint(tools: Path, design: Path) -> str:
    """A hash of the files the site holds a copy of: the scripts, style
    sheets, fonts and drawings, without the owner's own style sheets
    (`site_css.in_fingerprint`), which every build copies anyway."""
    digest = hashlib.sha256()
    for folder, names in ((tools, [f'templates/{rel}' for rel in _files_in(tools / 'templates')
                                   if is_copied(f'templates/{rel}')]),
                          (design, [rel for rel in _files_in(design) if site_css.in_fingerprint(rel)])):
        for rel in names:
            digest.update(f'{rel}\0{code_file_hash([folder / rel])}\n'.encode('utf-8'))
    return digest.hexdigest()[:16]


def _every_file(tools: Path, design: Path) -> str:
    """A hash of every file of the tools and the design package."""
    digest = hashlib.sha256()
    for folder in (tools, design):
        for rel in _files_in(folder):
            if folder == tools or site_css.in_fingerprint(rel):
                digest.update(f'{rel}\0{code_file_hash([folder / rel])}\n'.encode('utf-8'))
    return digest.hexdigest()[:20]


def pages_fingerprint(tools: Path, design: Path) -> str:
    """The hash of what the pages are made from, out of `site_code.json`,
    which holds only while every file it was worked out from is as it was and
    none came or went. Otherwise a hash of every file of the tools, which is in
    no list, so the next build is a full one."""
    try:
        stored = json.loads((tools / CODE_FILE).read_text(encoding='utf-8'))
        files = dict(stored['files'])
        if (re.fullmatch('[0-9a-f]{16}', stored['fingerprint'])
                and stored['drawings'] == drawing_names(design)
                and {f for f in files if f.startswith(tuple(f'{t}/' for t in _PAGE_FOLDERS))}
                == set(page_files(tools))
                and all(code_file_hash([tools / name]) == known for name, known in files.items())):
            return stored['fingerprint']
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass   # no answer to go by: every file
    return _every_file(tools, design)


# Taken once, as this file loads. `fha serve` can be left open while
# `fha update-tools` puts new files on the disk; its builds are still the old
# tools' work and must say so, or the new pages would never be built.
_RUNNING = pages_fingerprint(TOOLS_DIR, site_css.DESIGN_DIR)


def fingerprint() -> str:
    """What a build's record keeps of the tools that made it."""
    return f'{_RUNNING}-{copied_fingerprint(TOOLS_DIR, site_css.DESIGN_DIR)}'


@dataclass(frozen=True)
class Changed:
    """What the tools have changed since a build: the kinds of pages, and
    each change in words."""
    pages: tuple[str, ...]
    what: tuple[str, ...] = ()

    def record_pages(self, builder) -> set[str]:
        """The record pages to build again, as the build's own keys
        ('s:', 'p:', 'l:', 'e:' and an ID)."""
        out: set[str] = set()
        for kind, prefix, ids in (('sources', 's', builder.source_pages),
                                  ('people', 'p', builder.person_pages),
                                  ('places', 'l', builder.place_pages),
                                  ('events', 'e', builder.event_views)):
            if kind in self.pages:
                out |= {f'{prefix}:{rid}' for rid in ids}
        types = {page[len(_TYPED_SOURCES):] for page in self.pages if page.startswith(_TYPED_SOURCES)}
        if types:
            out |= {f's:{sid}' for sid in builder.source_pages
                    if _type_key(builder.source_meta[sid]['source_type']) in types}
        return out

    @property
    def photos(self) -> bool:
        return 'photos' in self.pages


def _type_key(source_type) -> str:
    return str(source_type or '').strip().lower()


def known_kind(page) -> bool:
    """Is this a kind of page an entry may name?"""
    return isinstance(page, str) and (
        page in KINDS or bool(re.fullmatch(r'sources:[a-z0-9][a-z0-9-]*', page)))


def read_list(tools: Path) -> list[dict]:
    """The entries of `site_updates.json`, oldest first; none when it cannot
    be read."""
    try:
        entries = json.loads((tools / LIST_FILE).read_text(encoding='utf-8'))['updates']
        return entries if all(isinstance(e, dict) for e in entries) else []
    except (OSError, ValueError, TypeError, KeyError):
        return []


def pages_changed_since(recorded, now: str, tools: Path | None = None) -> Changed | None:
    """What changed between the tools that made a build (`recorded`, its
    record's `tools`) and these (`now`, `fingerprint()`), or None when only a
    full build will do."""
    was, _, _copied = str(recorded or '').partition('-')
    code = now.partition('-')[0]
    if was == code:
        return Changed(())
    entries = read_list(tools or TOOLS_DIR)
    codes = [e.get('code') for e in entries]
    if not was or was not in codes or codes[-1] != code:
        return None
    # The last entry with that hash: the same code makes the same pages.
    since = entries[len(codes) - codes[::-1].index(was):]
    pages: dict[str, None] = {}
    for entry in since:
        named = entry.get('pages')
        if not isinstance(named, list) or not all(map(known_kind, named)) or ALL in named:
            return None
        pages.update(dict.fromkeys(named))
    return Changed(tuple(pages), tuple(str(e.get('what') or '') for e in since))


def in_words(pages) -> str:
    """Kinds of pages as a reader would say them: "the pages of book sources
    and the calendar"."""
    said = []
    for page in pages:
        if page.startswith(_TYPED_SOURCES):
            if 'sources' not in pages:
                said.append(f'the pages of {page[len(_TYPED_SOURCES):].replace("-", " ")} sources')
        else:
            said.append(KINDS[page])
    return ' and '.join([', '.join(said[:-1]), said[-1]] if len(said) > 1 else said)


# - what `fha update-tools` says -

def _sites_built(archive_root: Path) -> list[tuple[str, Path, str, bool]]:
    """(mode, folder, the tools its record names, whether the build finished)
    for every family site and preview of this archive that has been built."""
    import site_journal   # noqa: PLC0415 - only this command reads the records
    out = []
    for path in sorted((archive_root / site_journal.JOURNAL_DIR).glob('journal-*.jsonl')):
        try:
            with open(path, 'rb') as fh:
                head = json.loads(fh.readline())
                done = any(line.startswith(b'{"t":"end"') for line in fh)
        except (OSError, ValueError):
            continue
        if isinstance(head, dict) and head.get('mode') in ('standalone', 'linked'):
            folder = Path(str(head.get('out') or ''))
            if folder.is_dir() or not done:
                out.append((head['mode'], folder, str(head.get('tools')), done))
    return out


def next_build_lines(archive_root: Path, now: str, *, tools: Path | None = None,
                     dry_run: bool = False) -> list[str]:
    """What the next build of each site in this archive will be because of
    the tools, in plain sentences. Nothing for an archive with no site."""
    would = 'would' if dry_run else 'will'
    after = 'After the update, the' if dry_run else 'The'
    said: list[tuple[str, Path, str]] = []
    for mode, folder, recorded, done in _sites_built(archive_root):
        changed = pages_changed_since(recorded, now, tools) if done else None
        if not done and recorded == now:
            line = f'{would} carry on with the build that was stopped.'
        elif changed is None:
            line = f'{would} be a full one, which writes every page.'
        elif changed.pages:
            line = f'{would} rewrite {in_words(changed.pages)}.'
        elif recorded != now:
            line = (f'{would} be a quick one: no page changes, only the scripts, '
                    'styles and drawings the pages use.')
        else:
            line = f'{would} be a quick one: nothing in the new tools changes a page.'
        said.append((mode, folder, line))
    if len({line for _mode, _folder, line in said}) == 1:
        return [f'{after} next site build {said[0][2]}']
    names = {'standalone': 'of the family site', 'linked': 'of your private preview'}
    modes = [mode for mode, _folder, _line in said]
    return [f'{after} next build {names[mode]}'
            + (f' in {folder}' if modes.count(mode) > 1 else
               ' (`fha site`)' if mode == 'standalone' else ' (`fha site --linked`)') + f' {line}'
            for mode, folder, line in sorted(said, key=lambda row: row[0], reverse=True)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Say what the next site build will be.')
    parser.add_argument('--root', required=True)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    for line in next_build_lines(Path(args.root), fingerprint(), dry_run=args.dry_run):
        print(line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
