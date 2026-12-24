#!/usr/bin/env python3
"""
fha - family history archive CLI.

Subcommands live in individual tool files under tools/; each is also
runnable standalone (e.g. python tools/lint.py --root …).

This file is intentionally thin - just a dispatcher.  All logic lives in the
individual tool modules.  Adding a new tool: implement it in tools/newtool.py
with a register(subs) function, then add its command name(s) to COMMANDS and
TOOL_MODULES here.

`fha <command>` imports only the module that registers <command>: agents and
skills run fha dozens of times a session, and importing all ~40 tools (with
jinja2, PIL, http.server behind them) cost every call about half a second
before it did any work. `fha`, `fha --help` and build_commands_doc.py still
build the full parser, so the command list and docs/COMMANDS.md are unchanged.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make sure sibling tool modules are importable when this file is run directly
sys.path.insert(0, str(Path(__file__).parent))

import argparse

COMMANDS = (
    'id', 'index', 'lint', 'check', 'stubs', 'views', 'doctor', 'find', 'search',
    'relate', 'metrics', 'compare', 'brief', 'calendar', 'date', 'repositories', 'photoindex', 'xref', 'cooccur', 'report', 'packet', 'places',
    'gedcom', 'wikitree', 'process', 'capture', 'convert-mining', 'claim', 'confirm',
    'person', 'source', 'event', 'story', 'site', 'serve', 'install', 'update-tools',
    'working-copy',
    'normalize-links', 'backup', 'reconcile', 'media', 'reorganize', 'set-aside', 'helper', 'undo',
)

# Each tool module and the command name(s) its register() adds, in the order
# the full parser registers them (that order is the `fha --help` list and the
# docs/COMMANDS.md order). tests/test_fha_dispatch.py checks every module still
# registers exactly these names, so the table cannot drift from the tools.
TOOL_MODULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('id', ('id',)),
    ('index', ('index',)),
    ('lint', ('lint', 'check')),
    ('stubs', ('stubs',)),
    ('views', ('views',)),
    ('doctor', ('doctor',)),
    ('find', ('find', 'search')),
    ('relate', ('relate',)),
    ('metrics', ('metrics',)),
    ('compare', ('compare',)),
    ('brief', ('brief',)),
    ('anniversaries', ('calendar',)),
    ('dates', ('date',)),
    ('repositories', ('repositories',)),
    ('photoindex', ('photoindex',)),
    ('xref', ('xref',)),
    ('cooccur', ('cooccur',)),
    ('report', ('report',)),
    ('packet', ('packet',)),
    ('places', ('places',)),
    ('gedcom', ('gedcom',)),
    ('wikitree', ('wikitree',)),
    ('process', ('process',)),
    ('capture', ('capture',)),
    ('convert_mining', ('convert-mining',)),
    ('claim', ('claim',)),
    ('confirm', ('confirm',)),
    ('person', ('person',)),
    ('source', ('source',)),
    ('event', ('event',)),
    ('story', ('story',)),
    ('site', ('site',)),
    ('serve', ('serve',)),
    ('scaffold', ('install', 'update-tools')),
    ('working_copy', ('working-copy',)),
    ('normalize_links', ('normalize-links',)),
    ('backup', ('backup',)),
    ('helper', ('helper',)),
    ('reconcile', ('reconcile',)),
    ('media', ('media',)),
    ('reorganize', ('reorganize',)),
    ('set_aside', ('set-aside',)),
    ('undo', ('undo',)),
)

COMMAND_MODULES: dict[str, str] = {
    name: module for module, names in TOOL_MODULES for name in names
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='fha',
        description='Family history archive (fha) tool suite.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            'Run any subcommand with -h/--help for full options.\n'
            'Documentation: TOOLING.md in the archive root.'
        ),
    )
    parser.add_argument(
        '--root', metavar='PATH',
        dest='global_root',
        help='Archive root (default: auto-detect by walking up from CWD)',
    )
    parser.add_argument(
        '--spec-root', metavar='PATH',
        dest='global_spec_root',
        help='Spec docs root when SPEC.md/TOOLING.md are not in the archive '
             '(e.g. running from the public spec repo). '
             '(reserved: only `fha lint` reads it yet)',
    )
    parser.add_argument(
        '--debug',
        action='store_true',
        help='Show Python tracebacks for tool-building diagnostics',
    )
    return parser


def _first_command_token(argv: list[str]) -> str | None:
    """Return the first positional token that should be the subcommand.

    The top-level parser has a few global flags that may appear before the
    command. Looking for the command ourselves lets us replace argparse's terse
    "invalid choice" with a "did you mean" hint before argparse exits.
    """
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ('--root', '--spec-root'):
            i += 2
            continue
        if tok in ('--debug', '-h', '--help'):
            i += 1
            continue
        if tok.startswith('--root=') or tok.startswith('--spec-root='):
            i += 1
            continue
        if tok.startswith('-'):
            return None
        return tok
    return None


def _load_site_module():
    """Import tools/site.py under the private `fha_site` name.

    Thin wrapper over the shared `_lib.load_site_module` (see its docstring for
    the stdlib-`site`-shadow quirk this works around). The importlib loader used
    to live here in full, byte-for-byte duplicated in serve.py; it moved to
    `_lib` so the two front doors cannot drift.
    """
    from _lib import load_site_module
    return load_site_module()


def _unknown_command_exit(command: str) -> int:
    """Print a friendly unknown-command message with a close-match suggestion."""
    import difflib
    match = difflib.get_close_matches(command, COMMANDS, n=1)
    if match:
        print(
            f"ERROR: unknown fha command {command!r}. Did you mean `{match[0]}`?\n"
            f"Run `fha {match[0]} --help` to see that command.",
            file=sys.stderr,
        )
    else:
        print(
            f"ERROR: unknown fha command {command!r}. Run `fha --help` to see the command list.",
            file=sys.stderr,
        )
    return 2


def _intercept_id_check(argv: list[str]) -> int | None:
    """
    Early interception for `fha id check/find <ID> [--root PATH]`.

    The `id check` sub-subparser in id.py does not define --root (id.py stays
    unchanged per TOOLING §4a), so argparse would reject --root when it appears
    after 'check'.  We intercept this specific pattern before argparse sees it
    and dispatch directly to find.find_by_id.

    Returns an exit code when the pattern matches, or None to let normal
    argparse handling proceed.
    """
    # argparse cannot route this alias because id.py intentionally keeps the
    # old implementation unchanged.  Parse just enough of the CLI shape to
    # honor TOOLING §1's dual-position --root convention:
    #   fha --root A id check P-x
    #   fha id --root A check P-x
    #   fha id check P-x --root A
    global_root: str | None = None
    pos = 0
    while pos < len(argv) and argv[pos] in ('--root', '--spec-root', '--debug'):
        if argv[pos] == '--debug':
            pos += 1
            continue
        if pos + 1 >= len(argv):
            return None
        if argv[pos] == '--root':
            global_root = argv[pos + 1]
        pos += 2

    if pos >= len(argv) or argv[pos] != 'id':
        return None

    from _lib import (
        EXIT_FAILURE,
        FhaConfigError,
        load_fha_yaml,
        normalize_id,
        resolve_root_arg,
    )
    from find import find_by_id as _find_by_id

    rest = argv[pos + 1:]

    # Parse only the arguments we care about for this alias.  The first pass
    # accepts id-level --root before the check/find word; the second accepts
    # root after it.
    id_parser = argparse.ArgumentParser(add_help=False)
    id_parser.add_argument('--root', metavar='PATH')
    id_parser.add_argument('--spec-root', metavar='PATH')
    id_parser.add_argument('id_command', nargs='?')
    id_parsed, tail = id_parser.parse_known_args(rest)
    if id_parsed.id_command not in ('check', 'find'):
        return None

    alias_parser = argparse.ArgumentParser(add_help=False)
    alias_parser.add_argument('id_value', nargs='?', default='')
    alias_parser.add_argument('--root', metavar='PATH')
    alias_parser.add_argument('--spec-root', metavar='PATH')
    parsed, _ = alias_parser.parse_known_args(tail)

    # Root resolution and the archive guard (an explicit --root without
    # fha.yaml is almost always a typo'd path, and answering "not found in
    # archive tree" against an empty folder is a false negative the user
    # can't distinguish from a real miss) live in `_lib.resolve_root_arg`,
    # the shared chokepoint. The alias gathers --root from three positions,
    # so hand it over on a minimal namespace.
    root = parsed.root or id_parsed.root or global_root
    archive_root = resolve_root_arg(
        argparse.Namespace(root=root), command='fha id check',
    )
    if archive_root is None:
        return EXIT_FAILURE

    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    return _find_by_id(normalize_id(parsed.id_value), archive_root, fha_config)


def _intercept_doctor(argv: list[str]) -> int | None:
    """
    Early interception for `fha doctor [--root PATH] [--spec-root PATH]`.

    doctor.py guards its own `import yaml` so it can report a missing-PyYAML
    health check cleanly on a fresh machine.  But normal dispatch in main()
    requires PyYAML before it builds a parser, so a missing PyYAML would stop
    there before doctor's guard ever runs.  Intercept 'doctor' here, before
    that check, and hand off straight to doctor.py's own entry point.

    Returns an exit code when the command is doctor, or None to let normal
    argparse handling proceed.
    """
    # Walk argv by hand (rather than stripping every literal 'doctor' token)
    # so a --root value that happens to equal 'doctor' is preserved.
    command_idx: int | None = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == '--debug':
            i += 1
            continue
        if tok in ('--root', '--spec-root'):
            i += 2  # flag + its value
            continue
        if tok.startswith('--root=') or tok.startswith('--spec-root='):
            i += 1
            continue
        command_idx = i
        break

    if command_idx is None or argv[command_idx] != 'doctor':
        return None

    from doctor import _standalone_main as doctor_main
    # doctor's own parser only ever accepted `--root`; the global `--spec-root`
    # is reserved for `fha lint` (see the top-level parser's help text) and
    # must not be forwarded here, or doctor_main's argparse rejects it as
    # unrecognized.
    rest = []
    skip_next = False
    for tok in (argv[:command_idx] + argv[command_idx + 1:]):
        if skip_next:
            skip_next = False
            continue
        if tok == '--debug':
            continue
        if tok == '--spec-root':
            skip_next = True
            continue
        if tok.startswith('--spec-root='):
            continue
        rest.append(tok)
    return doctor_main(rest)


def _intercept_scaffold(argv: list[str]) -> int | None:
    """
    Early interception for `fha install …` and `fha update-tools …`.

    scaffold.py only needs stdlib (json, shutil, pathlib) and never imports
    PyYAML.  Without this intercept a user on a fresh machine (PyYAML not yet
    installed) hits the ModuleNotFoundError at main()'s PyYAML check
    before `fha install` gets a chance to run - which is the very command they
    need to run in order to satisfy that dependency.

    Returns an exit code when the command is install or update-tools, or None
    to let normal argparse handling proceed.
    """
    global_root: str | None = None
    command_idx: int | None = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == '--debug':
            i += 1
            continue
        if tok in ('--root', '--spec-root'):
            if tok == '--root' and i + 1 < len(argv):
                global_root = argv[i + 1]
            i += 2
            continue
        if tok.startswith('--root='):
            global_root = tok[7:]
            i += 1
            continue
        if tok.startswith('--spec-root='):
            i += 1
            continue
        command_idx = i
        break

    if command_idx is None or argv[command_idx] not in (
            'install', 'update-tools'):
        return None

    from scaffold import _standalone_main as scaffold_main
    subargv = list(argv[command_idx:])
    # `update-tools` accepts --root as a subcommand flag;
    # inject the global --root (supplied before the command name) when not
    # already present. `install` uses a positional ARCHIVE-PATH, no injection.
    if (global_root and subargv[0] == 'update-tools'
            and '--root' not in subargv):
        subargv = [subargv[0], '--root', global_root] + subargv[1:]
    return scaffold_main(subargv)


def _intercept_gedcom_import(argv: list[str]) -> int | None:
    """
    Early interception for `fha gedcom import <file.ged> …` (TOOLING §13a2).

    The GEDCOM exporter's parser (gedcom.py) takes a positional P-id, so
    argparse would read 'import' as a (bad) P-id. Rather than disturb the
    exporter's surface, the importer is routed here in the dispatcher before
    argparse ever sees it - the same mechanism `fha id check` uses (TOOLING
    §4a). `fha gedcom <P-id> …` continues to behave exactly as before.

    Returns an exit code when the first two command tokens are `gedcom import`,
    or None to let normal argparse handling proceed.
    """
    global_root: str | None = None
    command_idx: int | None = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == '--debug':
            i += 1
            continue
        if tok in ('--root', '--spec-root'):
            if tok == '--root' and i + 1 < len(argv):
                global_root = argv[i + 1]
            i += 2
            continue
        if tok.startswith('--root='):
            global_root = tok[7:]
            i += 1
            continue
        if tok.startswith('--spec-root='):
            i += 1
            continue
        command_idx = i
        break

    if command_idx is None or argv[command_idx] != 'gedcom':
        return None

    # Skip any flags between 'gedcom' and the next positional (TOOLING §1's
    # dual-position --root convention: `fha gedcom --root A import f.ged`
    # must route here too, not fall through to the exporter's P-id parser).
    j = command_idx + 1
    while j < len(argv):
        tok = argv[j]
        if tok == '--debug':
            j += 1
            continue
        if tok in ('--root', '--spec-root'):
            if tok == '--root' and j + 1 < len(argv):
                global_root = argv[j + 1]
            j += 2
            continue
        if tok.startswith('--root='):
            global_root = tok[7:]
            j += 1
            continue
        if tok.startswith('--spec-root='):
            j += 1
            continue
        break
    if j >= len(argv) or argv[j] != 'import':
        return None

    from gedcom_import import _standalone_main as gedcom_import_main
    subargv = [tok for tok in argv[j + 1:] if tok != '--debug']
    # Honor a --root supplied before the 'import' word when the subcommand
    # didn't set its own.
    if global_root and '--root' not in subargv \
            and not any(t.startswith('--root=') for t in subargv):
        subargv += ['--root', global_root]
    return gedcom_import_main(subargv)


def _intercept_claim_new(argv: list[str]) -> int | None:
    """
    Early interception for `fha claim new …` (SPEC §8.4) and `fha claim list`.

    claim.py's main parser is flat (a positional C-id, plus --status/--value/…
    for the review/field-edit verb). `new` and `list` are not C-ids, so letting the flat
    parser see it would misread 'new' as the positional claim_id and fail with
    a confusing "not a valid claim ID" instead of running the mint verb.
    Routed here first instead, the same mechanism `fha gedcom import` and
    `fha id check` use (TOOLING §13a2 / §4a).

    Returns an exit code when the first two command tokens are one of those, or
    None to let normal argparse handling proceed - so `fha claim <C-id> …` is
    unaffected and still reaches claim.py's registered subparser below.
    """
    global_root: str | None = None
    command_idx: int | None = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == '--debug':
            i += 1
            continue
        if tok in ('--root', '--spec-root'):
            if tok == '--root' and i + 1 < len(argv):
                global_root = argv[i + 1]
            i += 2
            continue
        if tok.startswith('--root='):
            global_root = tok[7:]
            i += 1
            continue
        if tok.startswith('--spec-root='):
            i += 1
            continue
        command_idx = i
        break

    if command_idx is None or argv[command_idx] != 'claim':
        return None

    # Skip any flags between 'claim' and the next positional (mirrors
    # _intercept_gedcom_import's dual-position --root convention).
    j = command_idx + 1
    while j < len(argv):
        tok = argv[j]
        if tok == '--debug':
            j += 1
            continue
        if tok in ('--root', '--spec-root'):
            if tok == '--root' and j + 1 < len(argv):
                global_root = argv[j + 1]
            j += 2
            continue
        if tok.startswith('--root='):
            global_root = tok[7:]
            j += 1
            continue
        if tok.startswith('--spec-root='):
            j += 1
            continue
        break
    if j >= len(argv) or argv[j] not in ('new', 'list'):
        return None

    from claim import SUBCOMMAND_PARSERS
    subargv = [tok for tok in argv[j + 1:] if tok != '--debug']
    # Honor a --root supplied before the 'new' word when the subcommand
    # didn't set its own.
    if global_root and '--root' not in subargv \
            and not any(t.startswith('--root=') for t in subargv):
        subargv += ['--root', global_root]
    args = SUBCOMMAND_PARSERS[argv[j]]().parse_args(subargv)
    return _run(args)


def _intercept_process_refile(argv: list[str]) -> int | None:
    """
    Early interception for `fha process refile …` (the cross-root correction).

    process.py's parser takes a positional FILE plus flags, so argparse would
    read 'refile' as a file path and fail on the S-id that follows. Routed here
    first instead, the same mechanism `fha claim new` and `fha gedcom import`
    use. `fha process <file> …` continues to behave exactly as before.

    Returns an exit code when the first two command tokens are
    `process refile`, or None to let normal argparse handling proceed.
    """
    global_root: str | None = None
    command_idx: int | None = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == '--debug':
            i += 1
            continue
        if tok in ('--root', '--spec-root'):
            if tok == '--root' and i + 1 < len(argv):
                global_root = argv[i + 1]
            i += 2
            continue
        if tok.startswith('--root='):
            global_root = tok[7:]
            i += 1
            continue
        if tok.startswith('--spec-root='):
            i += 1
            continue
        command_idx = i
        break

    if command_idx is None or argv[command_idx] != 'process':
        return None

    # Skip any flags between 'process' and the next positional (mirrors
    # _intercept_claim_new's dual-position --root convention).
    j = command_idx + 1
    while j < len(argv):
        tok = argv[j]
        if tok == '--debug':
            j += 1
            continue
        if tok in ('--root', '--spec-root'):
            if tok == '--root' and j + 1 < len(argv):
                global_root = argv[j + 1]
            j += 2
            continue
        if tok.startswith('--root='):
            global_root = tok[7:]
            j += 1
            continue
        if tok.startswith('--spec-root='):
            j += 1
            continue
        break
    if j >= len(argv) or argv[j] != 'refile':
        return None

    from process import build_process_refile_parser
    subargv = [tok for tok in argv[j + 1:] if tok != '--debug']
    # Honor a --root supplied before the 'refile' word when the subcommand
    # didn't set its own.
    if global_root and '--root' not in subargv \
            and not any(t.startswith('--root=') for t in subargv):
        subargv += ['--root', global_root]
    args = build_process_refile_parser().parse_args(subargv)
    return _run(args)


def _load_register(module: str):
    """Import one tool module and return its register() function."""
    if module == 'site':
        # 'site' shadows Python's stdlib site module (already cached in
        # sys.modules at interpreter startup), so `import site` would find the
        # wrong module. Load tools/site.py by path under a private name.
        return _load_site_module().register
    import importlib
    return importlib.import_module(module).register


def build_full_parser(command: str | None = None) -> argparse.ArgumentParser:
    """The `fha` parser with every subcommand registered.

    main() parses with it, and build_commands_doc.py walks it to write
    docs/COMMANDS.md, so the command reference is always the CLI itself.

    With `command`, only the module that registers that command is imported
    and registered: the parse of `fha find ...` needs nothing else, and the
    other tools' imports were most of every call's startup time. The
    subparser that results is the same one the full parser holds, so its
    --help, errors and defaults are unchanged.
    """
    # Imports stay inside this function (called from main) for the reason
    # main() gives: one broken tool must not stop the others loading.
    if command is not None:
        modules = [COMMAND_MODULES[command]]
    else:
        modules = [module for module, _names in TOOL_MODULES]
    registers = [_load_register(module) for module in modules]

    parser = build_parser()
    subs = parser.add_subparsers(dest='command', metavar='COMMAND')
    for register in registers:
        register(subs)
    return parser


def _wants_top_level_help(argv: list[str]) -> bool:
    """True when -h/--help comes before the command word (`fha -h find`):
    argparse then prints the top-level help, which must list every command."""
    for tok in argv:
        if tok in ('-h', '--help'):
            return True
        if tok in COMMAND_MODULES:
            return False
    return False



def _run(args) -> int | None:
    """Run a parsed command. A `--dry-run` writes nothing, so the scan
    caches `_lib` keeps in `.cache/` are read but not saved."""
    if not getattr(args, 'dry_run', False):
        return args.func(args)
    import _lib
    with _lib.scan_caches_read_only():
        return args.func(args)

def main(argv: list[str] | None = None) -> int:
    """
    Entry point for `fha` (or `python tools/fha.py`).

    A command that writes waits its turn, so it cannot write over what another
    one is doing (turns.py, TOOLING §1). Whatever it changes is remembered, so
    `fha undo` can take it back (undo_log.py, TOOLING §3h). Without those modules
    (an update that stopped half way) the command still runs, and says so.
    """
    argv_list = list(argv) if argv is not None else sys.argv[1:]
    try:
        import turns
        import undo_log
        from _lib import EXIT_FAILURE
    except Exception as e:  # noqa: BLE001 - never let these two stop a command
        print(f'WARNING: `fha undo` will not be able to take this back ({e}).', file=sys.stderr)
        return _dispatch(argv_list)
    with turns.my_turn(argv_list) as refused:
        if refused:
            print(refused, file=sys.stderr, flush=True)
            return EXIT_FAILURE
        with undo_log.recording(argv_list) as change:
            code = _dispatch(argv_list)
            if change is not None:
                change.failed = code == EXIT_FAILURE
            return code


def _dispatch(argv_list: list[str]) -> int:
    """Run one command.

    Tool modules are imported inside this function rather than at the top of
    the file so that a syntax error or missing dependency in one tool doesn't
    prevent the other tools from loading.  Each register() call adds that
    tool's subcommand to the shared parser.

    Alias: `fha id check <ID>` is re-routed through find.find_by_id so both
    commands produce the same structured output.  id.py stays unchanged - the
    re-routing is purely in this dispatcher (TOOLING §4a).
    """
    debug = '--debug' in argv_list

    try:
        # Every other tool module calls this right after its top-of-file
        # imports (see doctor.py, process.py, ...); fha.py can't do that -
        # it deliberately imports NOTHING from _lib at module level, so a
        # missing PyYAML doesn't break `fha install`/`fha doctor` before
        # their own guarded entry points below get a turn. `_lib` itself
        # guards its own `import yaml`, so importing just this one name is
        # safe on a fresh machine; call it first, before anything below can
        # print a byte of output.
        from _lib import configure_utf8_stdout
        configure_utf8_stdout()

        command = _first_command_token(argv_list)
        if command is not None and command not in COMMANDS:
            return _unknown_command_exit(command)

        # Alias interception must happen before argparse because the id check
        # sub-subparser doesn't define --root (id.py is intentionally unchanged).
        result = _intercept_id_check(argv_list)
        if result is not None:
            return result

        # Likewise, intercept 'doctor' before the PyYAML check below so its
        # guarded yaml check (see _intercept_doctor docstring) gets first crack.
        result = _intercept_doctor(argv_list)
        if result is not None:
            return result

        # Intercept 'install' and 'update-tools' before the PyYAML check below.
        # scaffold.py uses only stdlib (json, shutil, pathlib) - it does not need
        # PyYAML.  Without this intercept a user on a fresh machine (PyYAML not yet
        # installed) hits a ModuleNotFoundError before `fha install` can run.
        result = _intercept_scaffold(argv_list)
        if result is not None:
            return result

        # Intercept 'gedcom import' before argparse: the exporter's parser takes
        # a positional P-id and must stay unchanged (TOOLING §13a/§13a2).
        result = _intercept_gedcom_import(argv_list)
        if result is not None:
            return result

        # Intercept 'claim new' and 'claim list' before argparse: the review/field-edit parser
        # takes a positional C-id and must stay unchanged (SPEC §8.4).
        result = _intercept_claim_new(argv_list)
        if result is not None:
            return result

        # Intercept 'process refile' before argparse: the process parser takes
        # a positional FILE and must stay unchanged (TOOLING §6).
        result = _intercept_process_refile(argv_list)
        if result is not None:
            return result

        # Every remaining command needs PyYAML. Importing all the tools used
        # to surface a missing one here (some import yaml directly); with one
        # tool imported, ask for it outright so the install hint below still
        # fires instead of a confused failure deep inside the command.
        import yaml  # noqa: F401

        # Import only the named command's module; with no command (or a
        # top-level -h before it) build the full parser so the help lists all.
        if command is not None and not _wants_top_level_help(argv_list):
            parser = build_full_parser(command)
        else:
            parser = build_full_parser()

        args = parser.parse_args(argv_list)
        debug = bool(getattr(args, 'debug', False))

        if getattr(args, 'root', None) is None:
            args.root = (
                getattr(args, 'views_root', None)
                or getattr(args, 'global_root', None)
            )
        if getattr(args, 'spec_root', None) is None:
            # Only `fha lint` still defines a subcommand --spec-root; every other
            # subcommand's copy was removed (it read nothing). The global
            # `fha --spec-root` position stays, threaded here for lint.
            args.spec_root = getattr(args, 'global_spec_root', None)

        if not args.command:
            parser.print_help()
            return 0

        # Working-copy mode banner: one informational line before any command
        # output so the user knows why asset features are paused.
        # Skip for commands that manage the mode or print their own banner.
        _BANNER_SKIP = {'doctor', 'working-copy', 'install', 'update-tools'}
        if args.command not in _BANNER_SKIP:
            from _lib import find_archive_root, is_working_copy
            _root = getattr(args, 'root', None)
            _ar = Path(_root).resolve() if _root else find_archive_root()
            if _ar and is_working_copy(_ar):
                print(
                    '[working copy] photos and documents live on the main machine'
                    ' - asset features are paused here',
                    file=sys.stderr,
                    flush=True,
                )

        return _run(args) or 0
    except SystemExit:
        raise
    except ModuleNotFoundError as e:
        if e.name == 'yaml':
            # Built from sys.executable, like every other dependency message:
            # the launcher picks the first of python3/python that is new enough,
            # which need not be the one the human installs into. A hardcoded
            # `python -m pip` can update the OTHER interpreter and leave every
            # retry failing identically.
            try:
                from _lib import pip_command
                fix = pip_command('pyyaml')
            except Exception:                     # _lib itself may be unusable
                fix = f'{sys.executable} -m pip install pyyaml'
            print(
                'ERROR: This tool needs PyYAML to read archive YAML files. '
                f'Install it with `{fix}`, then run `fha doctor`.',
                file=sys.stderr,
            )
            return 3
        if debug:
            import traceback
            traceback.print_exc()
        else:
            print(
                f'ERROR: a required Python module is missing: {e.name}. '
                'Run `fha doctor` to check your archive. Re-run with `--debug` '
                'to show the Python traceback.',
                file=sys.stderr,
            )
        return 3
    except Exception as e:  # noqa: BLE001 - top-level guard for CLI users
        if debug:
            import traceback
            traceback.print_exc()
        else:
            print(
                f'ERROR: something went wrong: {e}\n'
                'Run `fha doctor` to check your archive. Re-run with `--debug` '
                'to show the Python traceback.',
                file=sys.stderr,
            )
        return 3


if __name__ == '__main__':
    sys.exit(main())
