#!/usr/bin/env python3
"""
site_code.py - which code and templates make the pages of the site.

For whoever changes the tools; no run in an archive needs it. What it finds is
what lets `fha site` stay quick after an update (`site_updates.py`, which reads
the answer).

HOW IT KNOWS. It starts at `site.py` and follows every other `site*.py` they
import, whole, then every top-level function, class and constant of `_lib.py`
they name, and every one those name, until nothing new comes; then the
templates, the census headings and any other file in tools/ the counted code
names. It reads the source the way `index_code.py` does for the search index
and leaves out the same things: comments, docstrings and help texts.

It counts too much rather than too little. One thing it cannot see is a
function of `_lib.py` reached by a name worked out while the code runs. Counted
code of `_lib.py` that does so counts all of `_lib.py`; the site's own files
import what they use from it by name, and `tests/test_site_code.py` checks that,
and runs real builds to check that every function they call was counted.

WHEN IT RUNS. `python tools/scaffold.py write-manifest --repo .` writes
`site_code.json`, then looks at the last entry of `site_updates.json`. An entry
with an empty `code` is the change being made now and is filled in. When the
code changed and no entry is waiting, it says so, and
`tests/test_site_code.py` fails until there is one.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import site_updates
from index_code import _DEFINITIONS, _changed_names, _defined_names, _parse, _shape, _used_names
from _lib import INDEX_CODE_FILE, code_file_hash

_START = 'site.py'
_SITE_MODULE_RE = re.compile(r'site(_\w+)?\.py')
# Loads `site.py` by its path, past Python's own module of that name: what it
# looks up by text is known.
_KNOWN_LOOKUPS = {'load_site_module'}
# Answers written from the code, never part of it.
_ANSWERS = {INDEX_CODE_FILE, site_updates.CODE_FILE, site_updates.LIST_FILE}

# A function, class or constant with one of these in its name has a say in
# what the shared site leaves out. Not every such decision is in one, so the
# rule for an entry's author stands beside this check (AGENTS_TOOLING.md).
_WITHHOLDS_RE = re.compile(
    r'priva|withh|restrict|redact|living|by_request|publish|held|set_aside|kept_home|sharea|sensitive',
    re.IGNORECASE)
# The frame of every page: its head, menu and footer.
_FRAME = ('templates/base.html', 'templates/_chrome.html')


def _names(node: ast.AST) -> list[str]:
    """What a definition or an assignment is called; nothing for the rest."""
    if isinstance(node, _DEFINITIONS):
        return [node.name]
    targets = node.targets if isinstance(node, ast.Assign) else (
        [node.target] if isinstance(node, ast.AnnAssign) else [])
    return [target.id for target in targets if isinstance(target, ast.Name)]


class SiteCode:
    """What the pages are made from, worked out from the source.

    `names` are the counted top-level names of `_lib.py`, `files` the files of
    the tools folder the answer rests on, `fingerprint` the hash of it all,
    `every_page` the hash of the parts whose change is never a few pages': what
    says who and what stays home, and the frame every page stands in."""

    def __init__(self, tools: Path, design: Path):
        self._tools = tools = Path(tools)
        self._design = design
        lib = _parse(tools / '_lib.py')
        defined = [_defined_names(stmt) for stmt in lib]
        used = [_used_names(stmt) for stmt in lib]
        variables = {name for stmt, names in zip(lib, defined) for name in names
                     if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.ClassDef))}
        changed = [_changed_names(stmt) & variables for stmt in lib]

        self.names: set[str] = set()
        modules: dict[str, list[ast.stmt]] = {}
        wanted: set[str] = set()
        texts = {_START}
        counted: set[int] = set()
        everything = False
        beside = {p.name for p in tools.iterdir() if p.is_file()} - _ANSWERS - {'_lib.py'}
        grew = True
        while grew:
            grew = False
            for name in sorted((texts & beside) - set(modules)):
                # Another tool is followed only when it is the site's own or
                # the site's code imports it; a tool named in a sentence
                # ("run fha.py") is not code the pages use.
                if name.endswith('.py'):
                    if not (_SITE_MODULE_RE.fullmatch(name) or name in self._imported):
                        continue
                    modules[name] = _parse(tools / name)
                    for names, found, _by_text in map(_used_names, modules[name]):
                        wanted |= names
                        texts |= found
                    self._note_imports(modules[name])
                    grew = True
            for i, stmt in enumerate(lib):
                if i in counted or not (everything or not defined[i]
                                        or wanted.intersection(defined[i])
                                        or self.names & changed[i]):
                    continue
                counted.add(i)
                grew = True
                names, found, by_text = used[i]
                self.names.update(defined[i])
                wanted |= names
                texts |= found
                self._note_imports([stmt])
                everything = everything or (by_text and not _KNOWN_LOOKUPS.intersection(defined[i]))

        data = sorted(name for name in texts & beside if not name.endswith('.py'))
        pages = site_updates.page_files(tools)
        self.modules = sorted(modules)
        self.files = sorted({'_lib.py', *modules, *data, *pages})
        self.drawings = site_updates.drawing_names(design)
        whole = [stmt for name in self.modules for stmt in modules[name]]
        shared = [lib[i] for i in sorted(counted)]
        self.fingerprint = _digest([[[name, *map(_shape, modules[name])] for name in self.modules],
                                    [_shape(stmt) for stmt in shared],
                                    [[name, code_file_hash([tools / name])] for name in data + pages],
                                    self.drawings])
        # Every function inside a class counts for itself, and so does every
        # constant; a variable inside a function is that function's business.
        says = [node for stmt in whole + shared
                for node in [stmt, *(stmt.body if isinstance(stmt, ast.ClassDef) else ())]]
        self.every_page = _digest([
            [_shape(node) for node in says if any(map(_WITHHOLDS_RE.search, _names(node)))],
            [code_file_hash([tools / name]) for name in _FRAME]])

    _imported: set[str] = frozenset()

    def _note_imports(self, stmts) -> None:
        found = {f'{module.split(".")[0]}.py' for stmt in stmts for node in ast.walk(stmt)
                 for module in ([a.name for a in node.names] if isinstance(node, ast.Import) else
                                [node.module or ''] if isinstance(node, ast.ImportFrom) else [])}
        self._imported = self._imported | found

    def record(self) -> dict:
        """What `site_code.json` holds (`site_updates.pages_fingerprint`)."""
        return {
            'about': 'Written by `python tools/scaffold.py write-manifest --repo .`. '
                     'It says which code and templates make the pages of the site, so an '
                     'update rebuilds only what it changes. Do not edit it.',
            'fingerprint': self.fingerprint,
            'every_page': self.every_page,
            'drawings': self.drawings,
            'files': {name: code_file_hash([self._tools / name]) for name in self.files},
        }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value).encode('utf-8')).hexdigest()[:16]


def list_problems(entries: list[dict], fingerprint: str) -> list[str]:
    """What is wrong with the list of site updates, in words for whoever is
    changing the tools; none when it is right."""
    problems = []
    for before, entry in zip([None, *entries], entries):
        name = f'The entry "{entry.get("what")}"'
        pages = entry.get('pages')
        if not str(entry.get('what') or '').strip() or not isinstance(pages, list):
            problems.append(f'{name} needs `what` (a sentence) and `pages` (a list).')
            continue
        unknown = [page for page in pages if not site_updates.known_kind(page)]
        if unknown:
            problems.append(f'{name} names pages nobody knows: {unknown}. It may name '
                            f'{", ".join(site_updates.KINDS)} or sources:<source_type>.')
        if (before is not None and entry.get('every_page') != before.get('every_page')
                and site_updates.ALL not in pages):
            problems.append(f'{name} comes with a change to the code that says what the shared site '
                            'leaves out, or to the frame of every page (base.html, _chrome.html), so '
                            'its `pages` must be ["all"].')
    if not entries or entries[-1].get('code') != fingerprint:
        problems.append(
            'What the site\'s pages are made from has changed, and no entry says which pages that '
            'changes. Add one at the end of tools/site_updates.json with `what`, `pages` and an '
            'empty `code` (or, if the last entry is the change you are still making, empty its '
            '`code` and check its `pages`), then run '
            '`python tools/scaffold.py write-manifest --repo .` (AGENTS_TOOLING.md).')
    return problems


def write_site_code(tools: Path, design: Path) -> list[str]:
    """Write `site_code.json`, fill in the entry being worked on, and return
    what is still wrong with the list."""
    found = SiteCode(tools, design)
    _write(tools / site_updates.CODE_FILE, found.record())
    path = tools / site_updates.LIST_FILE
    try:
        kept = json.loads(path.read_text(encoding='utf-8'))
        entries = kept['updates']
        if entries and not entries[-1].get('code'):
            entries[-1].update(code=found.fingerprint, every_page=found.every_page)
            _write(path, kept)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return [f'tools/{site_updates.LIST_FILE} could not be read ({exc}).']
    return list_problems(entries, found.fingerprint)


def _write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n',
                    encoding='utf-8', newline='\n')
