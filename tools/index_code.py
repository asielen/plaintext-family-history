#!/usr/bin/env python3
"""
index_code.py - which code decides what is in the search index.

After `fha update-tools`, an index made by the tools of last week is rebuilt
only when the new tools would put something else in it. Rebuilding a big
archive takes many minutes, and most changes to the tools are to the site, the
views or a command, which the index never sees.

HOW IT KNOWS. The index is made by `index.py` with the help of `_lib.py`, and
`_lib.py` is also where every other tool keeps its shared code. This file
starts at `index.py` (all of it), takes every top-level function, class and
constant of `_lib.py` it names, then every one those name, until nothing new
comes. The hash of that code is the index's fingerprint. Nobody keeps a list
or raises a number: code that is used is found because it is named.

It counts too much rather than too little:
  - it goes by name alone, so a method, a field or a local variable that has
    the name of a function counts that function;
  - a statement of `_lib.py` that runs on import and is more than a plain
    definition (an `if`, a loop, a call) always counts;
  - a function of `_lib.py` that writes a database row counts, whoever calls
    it: `fha views` and `fha person` put a changed line right in the index
    themselves;
  - a function that changes a counted variable of `_lib.py` counts;
  - a file in tools/ that the counted code names (a JSON list, another tool)
    counts whole, and what another tool names in `_lib.py` counts too;
  - code that looks something up by a name worked out while it runs
    (`globals()`, `getattr` with a computed name) counts all of `_lib.py`.
Left out are comments, blank lines, docstrings and the help texts of a
command, none of which can change a row.

WHEN IT RUNS. Reading 40,000 lines takes seconds, too long for every start of
every command. `python tools/scaffold.py write-manifest --repo .`, which every
change of the tools has to run, writes the answer to `index_code.json` beside
this file, with a hash of each file it was worked out from. The tools only
compare those hashes (`_lib.tools_fingerprint`); when one differs, because
somebody edited a tool or an update was cut short, the fingerprint is the hash
of the whole files, so a doubt always means a rebuild.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _lib import INDEX_CODE_FILE, INDEX_CODE_SOURCES, code_file_hash

# Calls that can reach a function by a name no reader of the source can see.
_LOOKS_UP_BY_TEXT = {'globals', 'locals', 'vars', 'eval', 'exec', '__import__',
                     'import_module', 'modules', '__dict__', 'attrgetter', 'methodcaller'}

# SQL that changes a row, wherever it stands in a text.
_WRITES_ROWS_RE = re.compile(
    r'\b(insert|replace)\s+(or\s+\w+\s+)?into\b|\bdelete\s+from\b|\bupdate\s+\S+\s+set\b',
    re.IGNORECASE)

# The argparse calls whose words are shown to a person and to nobody else.
_HELP_CALLS = {'ArgumentParser', 'add_parser', 'add_subparsers', 'add_argument',
               'add_argument_group'}
_HELP_WORDS = {'help', 'description', 'epilog'}

_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _parse(path: Path) -> list[ast.stmt]:
    """A file's top-level statements, without docstrings and help texts.

    Each name of an import is a statement of its own, so one more
    `import html` for the site's sake is not a change to the index."""
    tree = ast.parse(path.read_bytes(), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, *_DEFINITIONS)):
            first = node.body[0] if node.body else None
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                del node.body[0]
        elif isinstance(node, ast.Call) and _last_name(node.func) in _HELP_CALLS:
            node.keywords = [k for k in node.keywords if k.arg not in _HELP_WORDS]
    body: list[ast.stmt] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            body += [ast.Import(names=[a]) for a in stmt.names]
        elif isinstance(stmt, ast.ImportFrom):
            body += [ast.ImportFrom(module=stmt.module, names=[a], level=stmt.level)
                     for a in stmt.names]
        else:
            body.append(stmt)
    return body


def _last_name(node: ast.expr) -> str:
    """`parser.add_argument` → 'add_argument', `len` → 'len', else ''."""
    return getattr(node, 'attr', '') or getattr(node, 'id', '')


def _defined_names(stmt: ast.stmt) -> list[str]:
    """The names a plain definition gives a value to; none for a statement
    that does anything else, which then always counts."""
    if isinstance(stmt, _DEFINITIONS):
        return [stmt.name]
    if isinstance(stmt, ast.Import):
        return [a.asname or a.name.split('.')[0] for a in stmt.names]
    if isinstance(stmt, ast.ImportFrom) and stmt.module != '__future__':
        return [a.asname or a.name for a in stmt.names]
    if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        if all(isinstance(t, ast.Name) for t in targets):
            return [t.id for t in targets]
    return []


def _used_names(stmt: ast.stmt) -> tuple[set[str], set[str], bool]:
    """(every name in a statement, every text in it that could be a file name,
    whether it looks something up by a computed name)."""
    names: set[str] = set()
    texts: set[str] = set()
    by_text = False
    for node in ast.walk(stmt):
        if isinstance(node, (ast.Name, ast.Attribute)):
            names.add(_last_name(node))
        elif isinstance(node, ast.alias):
            names.add(node.name.split('.')[-1])
            texts.add(node.name.split('.')[0] + '.py')
        elif isinstance(node, ast.ImportFrom) and node.module:
            texts.add(node.module.split('.')[0] + '.py')
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            texts.add(node.value)
        elif isinstance(node, ast.Call) and _last_name(node.func) == 'getattr':
            wanted = node.args[1] if len(node.args) > 1 else None
            if isinstance(wanted, ast.Constant):
                names.add(str(wanted.value))
            else:
                by_text = True
    return names, texts, by_text or bool(names & _LOOKS_UP_BY_TEXT)


def _changed_names(stmt: ast.stmt) -> set[str]:
    """The variables a function changes: declared `global`, written into
    (`X[k] = v`, `X.field = v`, `del X[k]`), or changed by a call: one that is
    a statement of its own (`X.update(...)`, `X.append(...)`) or one that
    changes and answers at once (`X.setdefault(...)`, `X.pop(...)`)."""
    changed: set[str] = set()
    for node in ast.walk(stmt):
        target = None
        if isinstance(node, ast.Global):
            changed.update(node.names)
        elif (isinstance(node, (ast.Subscript, ast.Attribute))
                and not isinstance(node.ctx, ast.Load)):
            target = node
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            target = node.value.func
        elif (isinstance(node, ast.Call)
                and _last_name(node.func) in ('setdefault', 'pop', 'popitem')):
            target = node.func
        while isinstance(target, (ast.Subscript, ast.Attribute)):
            target = target.value
            if isinstance(target, ast.Name):
                changed.add(target.id)
    return changed


def _shape(node) -> object:
    """A statement as plain nested lists, the same for every layout of the
    same code and every version of Python (`ast.dump` changes with it)."""
    if isinstance(node, ast.AST):
        return [type(node).__name__, *([field, _shape(value)] for field, value
                                       in ast.iter_fields(node) if value not in (None, []))]
    if isinstance(node, list):
        return [_shape(item) for item in node]
    return repr(node)


class IndexCode:
    """The code that decides the index's rows, worked out from the source.

    `names` are the counted top-level names of `_lib.py`, `files` the files in
    the tools folder the answer rests on, `fingerprint` the hash of it all."""

    def __init__(self, tools_dir: Path):
        self._tools_dir = Path(tools_dir)
        index_stmts = _parse(self._tools_dir / 'index.py')
        lib_stmts = _parse(self._tools_dir / '_lib.py')
        defined = [_defined_names(stmt) for stmt in lib_stmts]
        used = [_used_names(stmt) for stmt in lib_stmts]
        writes_rows = [any(map(_WRITES_ROWS_RE.search, found)) for _names, found, _by in used]
        # `os.replace(...)` changes no variable of the file: only its own
        # variables and classes can be changed by one of its functions.
        variables = {name for stmt, names in zip(lib_stmts, defined) for name in names
                     if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.ClassDef))}
        changed = [_changed_names(stmt) & variables for stmt in lib_stmts]

        self.names: set[str] = set()
        wanted: set[str] = set()     # every name the counted code mentions
        texts: set[str] = set()
        everything = False
        for names, found, by_text in map(_used_names, index_stmts):
            wanted |= names
            texts |= found
            everything = everything or by_text

        counted: set[int] = set()
        followed = set(INDEX_CODE_SOURCES)   # the .py files whose names are in `wanted`
        grew = True
        while grew:
            grew = False
            for i in range(len(lib_stmts)):
                if i in counted or not (
                        everything or not defined[i] or writes_rows[i]
                        or wanted.intersection(defined[i])
                        or self.names & changed[i]):
                    continue
                counted.add(i)
                grew = True
                names, found, by_text = used[i]
                self.names.update(defined[i])
                wanted |= names
                texts |= found
                everything = everything or by_text
            for name in self._files_named(texts) - followed:
                followed.add(name)
                if name.endswith('.py'):
                    grew = True
                    for names, found, by_text in map(_used_names, _parse(self._tools_dir / name)):
                        wanted |= names
                        texts |= found
                        everything = everything or by_text

        self.files = sorted({*INDEX_CODE_SOURCES, *self._files_named(texts)})
        others = [name for name in self.files if name not in INDEX_CODE_SOURCES]
        code = [[_shape(stmt) for stmt in index_stmts],
                [_shape(lib_stmts[i]) for i in sorted(counted)],
                [[name, code_file_hash([self._tools_dir / name])] for name in others]]
        self.fingerprint = hashlib.sha256(
            json.dumps(code).encode('utf-8')).hexdigest()[:16]

    def _files_named(self, texts: set[str]) -> set[str]:
        """The files in the tools folder a text names, and every file of a
        folder it names."""
        found: set[str] = set()
        for path in self._tools_dir.iterdir():
            if path.name in texts and path.name != INDEX_CODE_FILE:
                inside = [path] if path.is_file() else path.rglob('*')
                found.update(p.relative_to(self._tools_dir).as_posix() for p in inside
                             if p.is_file() and '__pycache__' not in p.parts)
        return found

    def record(self) -> dict:
        """What `index_code.json` holds (`_lib.tools_fingerprint` reads it)."""
        return {
            'about': 'Written by `python tools/scaffold.py write-manifest --repo .`. '
                     'It says which code decides the search index, so the index is '
                     'rebuilt only when that code changed. Do not edit it.',
            'fingerprint': self.fingerprint,
            'files': {name: code_file_hash([self._tools_dir / name]) for name in self.files},
        }


def write_index_code(tools_dir: Path) -> None:
    """Work the fingerprint out and write `index_code.json` beside the tools."""
    text = json.dumps(IndexCode(tools_dir).record(), indent=2) + '\n'
    (Path(tools_dir) / INDEX_CODE_FILE).write_text(text, encoding='utf-8', newline='\n')
