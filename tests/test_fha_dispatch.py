"""test_fha_dispatch.py - `fha <command>` imports only that command's tool.

Agents and skills run fha dozens of times a session, and every call used to
import all ~40 tool modules (jinja2, PIL and http.server behind them) before
doing any work. The dispatcher now imports the one module that registers the
named command. These tests hold the parts a lazy dispatcher could get wrong:

- the command -> module table in fha.py matches what each module registers,
  so a new or renamed command cannot fall out of it;
- every command still parses `--help` and prints exactly the help the full
  parser gives it (the full parser is what docs/COMMANDS.md is built from;
  tests/test_commands_doc.py checks that file regenerates byte-identical);
- `fha --help`, `fha -h <command>` and bare `fha` still list every command;
- a cheap command does not drag in the heavy tools;
- a missing PyYAML still gets the install hint, not a confused failure.

Run: py -3.14 -m pytest tests/test_fha_dispatch.py -q   (from the repo root)
"""

from __future__ import annotations

import argparse
import contextlib
import io
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
sys.path.insert(0, str(TOOLS))

import fha  # noqa: E402


def _choices(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    return {}


class CommandTableTests(unittest.TestCase):

    def test_table_names_every_command_once(self) -> None:
        names = [n for _m, ns in fha.TOOL_MODULES for n in ns]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), set(fha.COMMANDS))

    def test_each_module_registers_exactly_its_table_names(self) -> None:
        for module, names in fha.TOOL_MODULES:
            with self.subTest(module=module):
                parser = argparse.ArgumentParser(prog='fha')
                subs = parser.add_subparsers(dest='command')
                fha._load_register(module)(subs)
                self.assertEqual(set(subs.choices), set(names))

    def test_full_parser_keeps_the_table_order(self) -> None:
        full = list(_choices(fha.build_full_parser()))
        self.assertEqual(full, [n for _m, ns in fha.TOOL_MODULES for n in ns])


class LazyDispatchTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.full = _choices(fha.build_full_parser())

    def test_every_command_help_matches_the_full_parser(self) -> None:
        for command in fha.COMMANDS:
            with self.subTest(command=command):
                lazy = _choices(fha.build_full_parser(command))
                self.assertIn(command, lazy)
                self.assertEqual(lazy[command].format_help(),
                                 self.full[command].format_help())

    def test_every_command_parses_help_through_main(self) -> None:
        for command in fha.COMMANDS:
            with self.subTest(command=command):
                out = io.StringIO()
                with contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        fha.main([command, '--help'])
                self.assertEqual(cm.exception.code, 0)
                self.assertIn('usage: fha', out.getvalue())

    def _top_help(self, argv: list[str]) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                fha.main(argv)
            except SystemExit:
                pass
        return out.getvalue()

    def test_top_level_help_lists_every_command(self) -> None:
        expected = fha.build_full_parser().format_help()
        self.assertIn('reorganize', expected)
        for argv in (['--help'], ['-h', 'find'], ['--root', '.', '--help'], []):
            with self.subTest(argv=argv):
                self.assertEqual(self._top_help(argv), expected)


def _run_python(code: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, '-c', code], capture_output=True,
                          text=True, encoding='utf-8', cwd=str(ROOT))


class ImportCostTests(unittest.TestCase):

    def test_cheap_command_imports_only_its_own_tool(self) -> None:
        code = (
            'import sys, contextlib, io\n'
            f'sys.path.insert(0, {str(TOOLS)!r})\n'
            'import fha\n'
            'with contextlib.redirect_stdout(io.StringIO()):\n'
            '    try:\n'
            "        fha.main(['find', '--help'])\n"
            '    except SystemExit:\n'
            '        pass\n'
            'print(" ".join(sorted(sys.modules)))\n'
        )
        proc = _run_python(code)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        loaded = set(proc.stdout.split())
        self.assertIn('find', loaded)
        heavy = {'fha_site', 'serve', 'places', 'lint', 'index', 'report',
                 'jinja2', 'PIL', 'http.server', 'urllib.request'}
        self.assertEqual(sorted(loaded & heavy), [])

    def test_missing_pyyaml_still_gets_the_install_hint(self) -> None:
        code = (
            'import sys\n'
            "sys.modules['yaml'] = None\n"
            f'sys.path.insert(0, {str(TOOLS)!r})\n'
            'import fha\n'
            "sys.exit(fha.main(['find', 'anything']))\n"
        )
        proc = _run_python(code)
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertIn('PyYAML', proc.stderr)
        self.assertNotIn('Traceback', proc.stderr)


if __name__ == '__main__':
    unittest.main()
