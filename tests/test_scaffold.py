"""
Tests for tools/scaffold.py - `fha install` and `fha update-tools` (TOOLING §13c).

Two layers:
  1. A manifest-sync guard that recomputes the operating-layer manifest from the
     real repo and asserts the committed manifest.json still matches it - so a PR
     that changes a tool/doc/skeleton file but forgets to regenerate fails here.
  2. Behavior tests against a small, hand-built FAKE repo (no .git/, proving the
     git-free / zip install path) and throwaway archives, exercising install,
     re-install refusal, the four update outcomes (add/stock/customized/retired),
     the critical skeleton-is-never-touched safety property, dry-run no-ops, and
     the friendly error paths.

Run: py -3.14 -m pytest tests/test_scaffold.py -q
"""

import argparse
import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import scaffold
from _lib import EXIT_CLEAN, EXIT_FAILURE, EXIT_WARNINGS


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


_MD_LINK = re.compile(r'\[[^\]]*\]\(([^)\s]+)(?:\s+"[^"]*")?\)')
_FENCED_CODE = re.compile(r'^```.*?^```', re.MULTILINE | re.DOTALL)
_CODE_SPAN = re.compile(r'`[^`\n]*`')


def _strip_code(text: str) -> str:
    """Blank out fenced blocks and inline code spans before hunting for links.

    A link shape inside code is an EXAMPLE, not a link: tools/README.md's
    allowlist row documents `[text](url)` in backticks, and a fenced block may
    show a snippet of markdown. Neither is something a reader clicks, so neither
    should be resolved against the shipped file set. Replaced with blank lines
    rather than deleted so nothing outside the code accidentally joins up.
    """
    text = _FENCED_CODE.sub(lambda m: '\n' * m.group(0).count('\n'), text)
    return _CODE_SPAN.sub(' ', text)


def _dead_relative_links(archive_path: str, text: str,
                         shipped: set[str]) -> list[str]:
    """Relative markdown links in `text` that no installed archive can follow.

    `archive_path` is where the document LANDS in an archive, which is what the
    links resolve against - not where its source sits in this repo. A shipped
    document may legitimately point at a folder (`../design/`), so a target is
    also accepted when it is an ancestor of some shipped file. Absolute URLs,
    bare fragments and protocol-relative links are somebody else's problem.
    """
    text = _strip_code(text)
    directories = set()
    for path in shipped:
        parts = path.split('/')
        for depth in range(1, len(parts)):
            directories.add('/'.join(parts[:depth]))

    dead: list[str] = []
    for target in _MD_LINK.findall(text):
        if target.startswith(('#', '//')) or re.match(r'^[a-z][a-z0-9+.-]*:', target):
            continue
        bare = target.split('#')[0]
        if not bare:
            continue
        # Resolve textually. PurePosixPath keeps '..' segments, and the real
        # question is where a reader's file browser ends up, not what exists on
        # the machine running the tests.
        segments: list[str] = []
        for part in f'{pathlib.PurePosixPath(archive_path).parent}/{bare}'.split('/'):
            if part == '..':
                if segments:
                    segments.pop()
                else:
                    segments.append('..')
            elif part not in ('.', ''):
                segments.append(part)
        resolved = '/'.join(segments)
        if resolved not in shipped and resolved not in directories:
            dead.append(f'{target} -> {resolved}')
    return dead


def _make_fake_repo(repo: Path) -> Path:
    """Build a minimal public-repo clone: 3 operating files + 3 skeleton seeds.

    Deliberately tiny so the tests are fast and every file's role is obvious. No
    .git/ is created anywhere - install/update working against this directory is
    itself the proof of the zip-based, git-free path (TOOLING §13c).
    """
    _write(repo / 'SPEC.md', '# SPEC\n\n**Version 9.9 - 2026-01-01**\n\nbody\n')
    _write(repo / 'tools' / 'atool.py', 'print("a tool")\n')
    _write(repo / 'docs' / 'guide.md', '# Guide\n')
    # bytecode that must NOT enter the manifest
    _write(repo / 'tools' / '__pycache__' / 'atool.cpython-312.pyc', 'junk\n')
    # skeleton (remapped from archive-template/ → archive root)
    _write(repo / 'archive-template' / 'fha.yaml', 'roots:\n  photos: photos\n')
    _write(repo / 'archive-template' / 'places' / 'places.yaml', '# places\n')
    _write(repo / 'archive-template' / 'sources' / '.gitkeep', '')
    _write(repo / 'archive-template' / 'README.md', 'template readme - excluded\n')
    # The install-once skeleton override that lives UNDER an operating subtree,
    # so it is the one seed whose archive path moves with the vendor layout.
    _write(repo / 'design' / 'custom.css', '/* stock */\n')
    scaffold._write_manifest(repo)
    return repo


def _make_fake_repo_with_asset_dirs(repo: Path) -> Path:
    """`_make_fake_repo` plus a documents/photos/inbox skeleton seed.

    The base fixture omits all three (its skeleton is deliberately tiny) so
    the ordinary install/update tests stay minimal and fast. The roots:-
    external scaffolding tests (#124) need all three present so there is a
    real placeholder folder to skip creating, or to prune later.

    inbox/ gets a SECOND seed file with no leading dot
    (`_TEMPLATE.notes.md`), mirroring the real archive-template/inbox/ - the
    real skeleton is not dotfiles-only, so the prune logic has to recognize
    this as ITS OWN litter by name, not just by a leading dot.
    """
    _make_fake_repo(repo)
    for alias in ('documents', 'photos', 'inbox'):
        _write(repo / 'archive-template' / alias / '.gitkeep', '')
    _write(repo / 'archive-template' / 'inbox' / '_TEMPLATE.notes.md', '# staging notes\n')
    scaffold._write_manifest(repo)
    return repo


class ManifestSyncTest(unittest.TestCase):
    """The committed manifest.json must match what the repo currently contains."""

    @unittest.skipIf(sys.platform == 'win32',
                     'git core.autocrlf rewrites tracked LF files (e.g. '
                     'design/custom.css, serve.cmd) to CRLF on a Windows '
                     'checkout, so regenerated byte-hashes differ from the '
                     'LF-based committed manifest; CI (Linux) checks currency.')
    def test_committed_manifest_is_current(self):
        committed = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
        regenerated = scaffold.generate_manifest(ROOT)
        # `generated` is a date stamp that legitimately changes day to day; the
        # contract is the file set + checksums + versions.
        self.assertEqual(committed['manifest_version'], regenerated['manifest_version'])
        self.assertEqual(committed['spec_version'], regenerated['spec_version'])
        self.assertEqual(
            committed['files'], regenerated['files'],
            'manifest.json is out of date - run '
            '`python tools/scaffold.py write-manifest --repo .` and commit the result.',
        )

    def test_manifest_excludes_repo_furniture(self):
        paths = {e['path'] for e in scaffold.generate_manifest(ROOT)['files']}
        # Public-repo furniture that must never enter an archive: PRIVACY.md is the
        # "no real data" policy (contradictory inside a real archive), and the
        # release checklist / packing list / template's own readme are spec-repo
        # maintenance.
        for furniture in ('PRIVACY.md', 'RELEASE_CHECKLIST.md',
                          'manifest.json', 'archive-template/README.md'):
            self.assertNotIn(furniture, paths)
        # No bytecode, no example/test furniture.
        self.assertFalse(any('__pycache__' in p or p.endswith('.pyc') for p in paths))
        self.assertFalse(any(p.startswith(('example-archive/', 'tests/', 'archive-template/'))
                             for p in paths))

    def test_manifest_includes_operating_extras(self):
        paths = {e['path'] for e in scaffold.generate_manifest(ROOT)['files']}
        # The owner's entry point + the agent's workflow procedures ship into
        # archives. (The project README does NOT - see
        # test_no_readme_ships_into_an_archive.)
        self.assertIn('START_HERE.md', paths)
        self.assertIn('docs/GETTING_STARTED.md', paths)
        self.assertIn('.claude/skills/README.md', paths)
        # but the spec-repo's own agent config does not.
        self.assertNotIn('.claude/settings.json', paths)

    def test_manifest_excludes_builder_docs(self):
        # The tool-BUILDING docs are not vendored into an archive: no tool reads
        # them at run time and a genealogist never needs them (workshop-only).
        paths = {e['path'] for e in scaffold.generate_manifest(ROOT)['files']}
        for builder in ('TOOLING_INGESTION.md', 'TOOLING_INTERFACE.md',
                        'AGENTS_TOOLING.md'):
            self.assertNotIn(builder, paths, builder)
        # The operating spec/agent docs that DO ship stay.
        for shipped in ('docs/SPEC.md', 'docs/TOOLING.md', 'AGENTS.md', 'CLAUDE.md',
                        'docs/GETTING_STARTED.md', 'docs/CHEATSHEET.md'):
            self.assertIn(shipped, paths, shipped)

    def test_manifest_vendors_the_browser_companion(self):
        # The capture extension is a front-end tool like the serve workbench
        # (owner decision 2026-07-26): it has no build step, so its source tree
        # IS the loadable artifact and every archive carries it ready for
        # chrome://extensions "Load unpacked" at .fha/browser-companion/.
        entries = {e['path']: e for e in scaffold.generate_manifest(ROOT)['files']}
        for shipped in ('.fha/browser-companion/manifest.json',
                        '.fha/browser-companion/src/background.js',
                        '.fha/browser-companion/src/panel.html',
                        '.fha/browser-companion/src/lib/capture-json.js',
                        '.fha/browser-companion/icons/icon128.png',
                        '.fha/browser-companion/README.md'):
            self.assertIn(shipped, entries, shipped)
            self.assertEqual(entries[shipped]['category'], 'operating')
        # The src/path seam records the repo-flat source for vendored files -
        # except the README, which is deliberately a DIFFERENT document in an
        # archive than in the project (see the next test).
        for shipped, src in entries.items():
            if not shipped.startswith('.fha/browser-companion/'):
                continue
            if shipped == '.fha/browser-companion/README.md':
                continue
            self.assertEqual(src['src'], shipped.removeprefix('.fha/'), shipped)
        # Dev furniture never enters an archive: the node test-suite, its
        # capture-bundle fixtures, the npm manifest, the hand-test walkthrough.
        paths = set(entries)
        self.assertFalse(any('browser-companion/tests/' in p for p in paths))
        self.assertFalse(any('browser-companion/test-bundle/' in p for p in paths))
        self.assertNotIn('.fha/browser-companion/package.json', paths)
        self.assertNotIn('.fha/browser-companion/ANCESTRY-AUTOFETCH-TEST.md', paths)

    def test_the_installed_capture_readme_is_the_owner_one(self):
        # The extension's project README is written for whoever WORKS ON the
        # extension: it points at ../TOOLING_INGESTION.md, the node test-suite,
        # test-bundle/ and the hand-test walkthrough, none of which an installed
        # archive carries. Shipping it handed the owner a guide of dead links and
        # a test command that cannot run, so the archive gets its own README.
        entries = {e['path']: e for e in scaffold.generate_manifest(ROOT)['files']}
        installed = entries['.fha/browser-companion/README.md']
        self.assertEqual(installed['src'], 'browser-companion/README-ARCHIVE.md')
        # The project README stays home - and would still be a dead-link guide.
        self.assertNotIn('browser-companion/README.md',
                         {e.get('src', e['path'])
                          for e in scaffold.generate_manifest(ROOT)['files']})
        text = (ROOT / 'browser-companion' / 'README-ARCHIVE.md').read_text(
            encoding='utf-8')
        # It has to answer the four questions an owner actually has.
        self.assertIn('Load unpacked', text)
        self.assertIn('fha capture --ingest', text)
        self.assertIn('.fha', text)
        # And none of the workshop-only references that made the old one useless.
        for absent in ('TOOLING_INGESTION', 'ANCESTRY-AUTOFETCH-TEST',
                       'test-bundle', 'test_browser_companion', 'package.json'):
            self.assertNotIn(absent, text, absent)

    def test_the_installed_capture_readme_links_only_to_shipped_files(self):
        # The rule the old README broke, enforced: every relative link in the
        # document an archive receives has to land on something the installer
        # actually put there. An owner following a dead link has no way to tell
        # whether the file is missing or they are.
        manifest = scaffold.generate_manifest(ROOT)['files']
        shipped = {e['path'] for e in manifest}
        dead = _dead_relative_links(
            '.fha/browser-companion/README.md',
            (ROOT / 'browser-companion' / 'README-ARCHIVE.md').read_text(
                encoding='utf-8'),
            shipped)
        self.assertEqual(dead, [], f'links to files no archive has: {dead}')

    def test_manifest_includes_launchers(self):
        # plan 17 + archive-layout: the double-clickable workbench launcher AND
        # the terminal CLI shims all ship into every archive - BOTH platforms'
        # shims regardless of the installing OS, because an archive is a portable
        # folder that may well be opened on a different machine than it was made
        # on. All are layout-agnostic - they probe .fha/tools/ first, then
        # tools/ - so one vendored file works flat or consolidated under .fha/.
        entries = {e['path']: e for e in scaffold.generate_manifest(ROOT)['files']}
        for launcher in ('serve.cmd', 'fha.cmd', 'fha'):
            self.assertIn(launcher, entries, launcher)
            self.assertEqual(entries[launcher]['category'], 'operating')
        serve = (ROOT / 'serve.cmd').read_text(encoding='utf-8')
        self.assertIn(r'.fha\tools\fha.py', serve)         # consolidated
        self.assertIn(r'tools\fha.py', serve)               # flat fallback
        fha_cmd = (ROOT / 'fha.cmd').read_text(encoding='utf-8')
        self.assertIn(r'.fha\tools\fha.py', fha_cmd)

    def test_double_click_launcher_never_shows_a_raw_error(self):
        # serve.cmd is the file a NON-TECHNICAL owner double-clicks, so it must
        # never flash a raw interpreter error and vanish. fha.cmd already guards
        # both failure modes; serve.cmd must too - by delegating to it, or (for an
        # archive predating the launchers) by checking the same two things itself.
        serve = (ROOT / 'serve.cmd').read_text(encoding='utf-8')
        self.assertIn('fha.cmd', serve, 'should hand over to the hardened shim')
        self.assertIn('version_info >= (3, 14)', serve,
                      'a standalone fallback must still check the Python version')
        self.assertIn(':no_tools', serve,
                      'a missing toolset must produce guidance, not a raw error')
        # Every exit path a double-click can reach has to hold the window open.
        for label in (':no_tools', ':no_python', ':trouble'):
            # Split on the label DEFINITION (start of line), not the goto above it.
            tail = serve.split(f'\n{label}\n', 1)[1].split('exit /b', 1)[0]
            self.assertIn('pause', tail,
                          f'{label} must pause so the message can be read')

    def test_posix_launcher_is_usable(self):
        # Without this file, every `fha ...` example in the guides is a
        # `command not found` on macOS and Linux - including the very first
        # post-install health check.
        posix = ROOT / 'fha'
        self.assertTrue(posix.is_file(), 'the POSIX `fha` launcher must ship')
        text = posix.read_text(encoding='utf-8')
        self.assertTrue(text.startswith('#!/bin/sh'), 'needs a shebang')
        self.assertIn('.fha/tools/fha.py', text)   # consolidated, probed first
        self.assertIn('tools/fha.py', text)        # flat fallback
        # LF-only: .gitattributes pins it so a Windows checkout cannot produce a
        # CRLF script that /bin/sh chokes on (and that would break its checksum).
        self.assertNotIn(b'\r\n', posix.read_bytes())
        if os.name != 'nt':
            self.assertTrue(os.access(posix, os.X_OK),
                            'the POSIX launcher must be executable')
        # The tool suite is tested on 3.14 only, so an older python3 must be
        # REJECTED rather than handed the code - otherwise the user gets a raw
        # SyntaxError instead of the launcher's install guidance. Both candidates
        # are probed for the real version, not trusted by name.
        self.assertEqual(text.count('version_info >= (3, 14)'), 1)
        self.assertIn('for candidate in python3 python', text)
        # The missing-tools message must name a command that can actually run:
        # `fha update-tools` alone loops back here, and update-tools needs both
        # --repo and --root when driven from outside the archive.
        recovery = text.split('cannot find the tools')[1]
        self.assertIn('--repo', recovery)
        self.assertIn('--root', recovery)

    @unittest.skipIf(os.name == 'nt', 'POSIX launcher; /bin/sh not available')
    def test_posix_launcher_rejects_old_python_and_guides(self):
        # Behavioural, not just textual: stand up a fake `python3` that reports
        # older than 3.14 and confirm the launcher refuses it with guidance.
        with tempfile.TemporaryDirectory() as td:
            box = Path(td)
            shutil.copy2(ROOT / 'fha', box / 'fha')
            os.chmod(box / 'fha', 0o755)
            _write(box / 'tools' / 'fha.py', 'print("SHOULD NOT RUN")\n')
            fakebin = box / 'bin'
            for name in ('python3', 'python'):
                _write(fakebin / name,
                       '#!/bin/sh\ncase "$*" in *version_info*) exit 1 ;; esac\n'
                       'echo SHOULD-NOT-RUN\n')
                os.chmod(fakebin / name, 0o755)
            # PATH holds ONLY the fake interpreters, so neither candidate can
            # satisfy the version probe and the guidance path must be taken.
            proc = subprocess.run(
                [str(box / 'fha'), 'lint'], capture_output=True, text=True,
                env={**os.environ, 'PATH': str(fakebin)})
            self.assertEqual(proc.returncode, EXIT_FAILURE)
            self.assertIn('3.14', proc.stderr)
            self.assertNotIn('SHOULD-NOT-RUN', proc.stdout)

    @unittest.skipIf(os.name == 'nt', 'POSIX launcher; /bin/sh not available')
    def test_posix_launcher_missing_tools_message_is_actionable(self):
        with tempfile.TemporaryDirectory() as td:
            box = Path(td)
            shutil.copy2(ROOT / 'fha', box / 'fha')
            os.chmod(box / 'fha', 0o755)
            proc = subprocess.run([str(box / 'fha'), 'lint'],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, EXIT_FAILURE)
            # Names the archive it could not repair, and a runnable command.
            self.assertIn(str(box), proc.stderr)
            self.assertIn('update-tools', proc.stderr)
            self.assertIn('--repo', proc.stderr)
            self.assertIn('--root', proc.stderr)

    def test_windows_launcher_validates_python(self):
        # A machine with no `py` launcher, or one whose `py -3` is older than
        # 3.14, otherwise gets a bare "not recognized" or a raw SyntaxError -
        # neither of which tells a non-technical owner what to do. The POSIX
        # launcher already guides them; Windows must match.
        text = (ROOT / 'fha.cmd').read_text(encoding='utf-8')
        # py -3.14 first (an older default `py -3` must not hide an installed
        # 3.14), then py -3, then python.
        self.assertEqual(text.count('sys.version_info >= (3, 14)'), 3)
        self.assertNotIn('(3, 10)', text)
        self.assertLess(text.index('py -3.14 -c'), text.index('py -3 -c'))
        self.assertIn('python.org/downloads', text)
        self.assertIn(':no_python', text)
        # cmd expands %VAR% when it PARSES a parenthesised block, so a variable
        # set and read in one block reads a stale value. The interpreter choice
        # must therefore not be made inside an if-block.
        self.assertNotIn('if not defined FHA_PY (', text)

    def test_windows_launcher_handles_missing_tools(self):
        # Parity with the POSIX launcher: without this, a damaged archive hands
        # the missing path straight to Python and the Windows user gets a raw
        # interpreter error with no recovery step.
        text = (ROOT / 'fha.cmd').read_text(encoding='utf-8')
        self.assertIn(r'if exist "%~dp0tools\fha.py"', text)
        self.assertIn('cannot find the tools', text)
        recovery = text.split('cannot find the tools')[1]
        self.assertIn('update-tools', recovery)
        self.assertIn('--repo', recovery)
        self.assertIn('--root', recovery)
        self.assertIn('exit /b 3', text)

    def test_shipped_rulebooks_do_not_link_relatively_to_unshipped_docs(self):
        # AGENTS.md/CLAUDE.md tell an agent to read AGENTS_TOOLING.md, which this
        # PR stopped vendoring. In an installed archive a relative link there is a
        # dead end, so the mandated checklist cannot be followed. Every reference
        # from a SHIPPED file to an UNSHIPPED doc must be an absolute URL.
        manifest = scaffold.generate_manifest(ROOT)['files']
        shipped = {e['path'] for e in manifest}
        unshipped = ('AGENTS_TOOLING.md', 'TOOLING_INGESTION.md',
                     'TOOLING_INTERFACE.md')
        for doc in unshipped:
            self.assertNotIn(doc, shipped, f'{doc} is workshop-only')
        offenders = []
        # Read each doc through its manifest `src`, not its archive path: a
        # vendored file's archive path (.fha/browser-companion/README.md) does
        # not exist in this repo, so resolving by path skipped every vendored
        # document silently - which is how the capture extension's README kept
        # its ../TOOLING_INGESTION.md link through this very check.
        for entry in sorted(manifest, key=lambda e: e['path']):
            rel = entry['path']
            src = ROOT / entry.get('src', rel)
            if src.suffix != '.md' or not src.is_file():
                continue
            text = src.read_text(encoding='utf-8', errors='replace')
            for doc in unshipped:
                for form in (f']({doc})', f'](../{doc})', f'](../../{doc})'):
                    if form in text:
                        offenders.append(f'{rel} -> {form}')
        self.assertEqual(offenders, [], f'relative links to workshop-only docs: {offenders}')

    def test_no_shipped_markdown_has_a_dead_relative_link(self):
        # The general form of the check above, and the one that catches the whole
        # class: EVERY markdown file the installer copies, resolved at the path it
        # LANDS on, must have every relative link land on something the installer
        # also copied. The narrow version only looked for six named workshop docs,
        # so a guide pointing at `../archive-template/` or `../example-archive/` -
        # repo folders no archive receives - sailed through, and the owner
        # following it hit a folder that does not exist with no way to tell
        # whether the archive was broken or they were.
        manifest = scaffold.generate_manifest(ROOT)['files']
        shipped = {e['path'] for e in manifest}
        offenders: list[str] = []
        # Read through the manifest `src`, not the archive path: a vendored file's
        # archive path (.fha/tools/README.md) does not exist in this repo, so
        # resolving by path would skip every vendored document silently.
        for entry in sorted(manifest, key=lambda e: e['path']):
            rel = entry['path']
            src = ROOT / entry.get('src', rel)
            if src.suffix != '.md' or not src.is_file():
                continue
            for dead in _dead_relative_links(
                    rel, src.read_text(encoding='utf-8', errors='replace'),
                    shipped):
                offenders.append(f'{rel}: {dead}')
        self.assertEqual(
            offenders, [],
            'links an installed archive cannot follow:\n  '
            + '\n  '.join(offenders))

    def test_the_owner_guides_keep_their_repo_path_in_the_archive(self):
        # The installer does no link rewriting, so a doc whose repo depth differs
        # from its archive depth has relative links that can only be right in
        # one of the two places. The owner's two day-one guides therefore live in
        # docs/ in the repo too, and install there unremapped (plan 19 D10).
        by_path = {e['path']: e for e in scaffold.generate_manifest(ROOT)['files']}
        for doc in ('docs/GETTING_STARTED.md', 'docs/CHEATSHEET.md'):
            self.assertIn(doc, by_path, f'{doc} must install under docs/')
            self.assertEqual(by_path[doc]['category'], 'operating')
            self.assertNotIn('src', by_path[doc],
                             f'{doc} must not be remapped - repo path == install path')
            self.assertTrue((ROOT / doc).is_file(), f'{doc} must live in the repo docs/')

    def test_spec_and_tooling_are_never_linked_relatively(self):
        # SPEC.md and TOOLING.md are the one exception to repo path == install
        # path (repo root -> docs/), so any relative link to or from them is
        # right in only one of repo and archive. They are named in plain text.
        manifest = scaffold.generate_manifest(ROOT)['files']
        offenders = []
        link = re.compile(r'\]\((?:\.\./)*(?:docs/)?(SPEC|TOOLING)\.md[)#]')
        for entry in manifest:
            src = ROOT / entry.get('src', entry['path'])
            if src.suffix != '.md' or not src.is_file():
                continue
            text = _strip_code(src.read_text(encoding='utf-8', errors='replace'))
            if link.search(text):
                offenders.append(entry['path'])
            if entry['path'] in ('docs/SPEC.md', 'docs/TOOLING.md'):
                for target in _MD_LINK.findall(text):
                    if not (target.startswith(('#', '//'))
                            or re.match(r'^[a-z][a-z0-9+.-]*:', target)):
                        offenders.append(f'{entry["path"]} -> {target}')
        self.assertEqual(offenders, [])

    def test_no_readme_ships_into_an_archive(self):
        # The repo README is repo-facing: badges, status, contributing,
        # and links to example-archive/, quickstart-template/, obsidian-templater/
        # - none of which an archive has. START_HERE.md is the archive's
        # entry point, and its name says what to do with it.
        by_path = {e['path'] for e in scaffold.generate_manifest(ROOT)['files']}
        self.assertNotIn('README.md', by_path)

    def test_skeleton_and_operating_categories(self):
        files = scaffold.generate_manifest(ROOT)['files']
        by_path = {e['path']: e for e in files}
        # Skeleton seeds present, remapped, and carry a src that differs.
        self.assertEqual(by_path['fha.yaml']['category'], 'skeleton')
        self.assertEqual(by_path['fha.yaml']['src'], 'archive-template/fha.yaml')
        self.assertEqual(by_path['places/places.yaml']['category'], 'skeleton')
        # The five floor docs (TOOLING §13c) ship: only the machinery (tools/,
        # design/) is vendored under .fha/. The owner's manual, the two day-one
        # guides included, is in docs/, which stays put so its two-way link graph
        # with the root keeps resolving - see
        # test_owner_docs_stay_at_root_and_project_docs_are_vendored.
        self.assertEqual(by_path['START_HERE.md']['category'], 'skeleton')
        for doc in ('docs/GETTING_STARTED.md', 'docs/CHEATSHEET.md',
                    'docs/SETUP_FROM_ZIP.md', 'docs/TROUBLESHOOTING.md',
                    'docs/FILING_CABINET.md'):
            self.assertIn(doc, by_path, doc)
            self.assertEqual(by_path[doc]['category'], 'operating')
        # A vendored operating entry carries a src remap (repo-flat -> archive
        # .fha/), as do the two rulebooks that move into docs/; a root-pinned
        # operating entry (AGENTS.md) carries none.
        self.assertEqual(by_path['.fha/tools/scaffold.py']['src'], 'tools/scaffold.py')
        self.assertEqual(by_path['docs/SPEC.md']['src'], 'SPEC.md')
        self.assertEqual(by_path['docs/TOOLING.md']['src'], 'TOOLING.md')
        self.assertNotIn('src', by_path['AGENTS.md'])

    def test_owner_docs_stay_at_root_and_project_docs_are_vendored(self):
        # Owner-facing docs are the manual someone reaches for when something is
        # wrong - exactly when a hidden folder helps least - and they sit in a
        # two-way link graph with the root docs and rulebooks
        # (`AGENTS.md` -> `docs/GETTING_STARTED.md`; docs -> `../AGENTS.md`), which
        # only survives if both ends stay put. Project docs (the visual-language reference, the
        # roadmap) are not owner material and ride with the machinery instead.
        by_path = {e['path']: e for e in scaffold.generate_manifest(ROOT)['files']}
        doc_paths = [p for p in by_path if p.split('/')[0] == 'docs']
        self.assertTrue(doc_paths, 'docs/ must ship')
        for p in doc_paths:
            if p in scaffold._ROOT_DOC_RENAMES.values():
                continue   # SPEC.md / TOOLING.md: see test_spec_and_tooling_are_never_linked_relatively
            self.assertNotIn('src', by_path[p], f'{p} must not be remapped')
        # Exactly the declared project docs are vendored - nothing else drifts in.
        self.assertEqual(
            sorted(p for p in by_path if p.startswith('.fha/docs/')),
            sorted(f'.fha/{d}' for d in scaffold._VENDORED_DOCS),
            'only the declared project docs may live under .fha/docs/')
        # A vendored doc must not also ship at the root, or an archive holds two
        # copies and the owner edits whichever they find first.
        for d in scaffold._VENDORED_DOCS:
            self.assertNotIn(d, by_path, f'{d} must not also install at the root')
        # Both ends of the link graph land where the links expect them.
        self.assertIn('docs/GETTING_STARTED.md', by_path)
        self.assertIn('docs/FAQ.md', by_path)
        # Meanwhile the machinery IS vendored.
        self.assertTrue([p for p in by_path if p.startswith('.fha/tools/')])
        self.assertTrue([p for p in by_path if p.startswith('.fha/design/')])


class ReaderEntryPointTest(unittest.TestCase):
    """A grandchild opening the archive folder with no tools finds one page.

    Plan 19 Wave 4a / D10: the archive root holds START_HERE.md, fha.yaml,
    AGENTS.md, CLAUDE.md and the launchers; every other doc (SPEC.md,
    TOOLING.md, GETTING_STARTED.md, CHEATSHEET.md) lives in docs/. START_HERE.md
    is the owner's once written: installed once, delivered to an archive that
    lacks one, never overwritten.
    """

    _MOVED = ('SPEC.md', 'TOOLING.md', 'GETTING_STARTED.md', 'CHEATSHEET.md')

    def test_the_archive_root_holds_only_the_entry_page_config_and_rulebooks(self):
        by_path = {e['path']: e for e in scaffold.generate_manifest(ROOT)['files']}
        self.assertIn('START_HERE.md', by_path)
        self.assertEqual(by_path['START_HERE.md']['category'], 'skeleton',
                         'START_HERE.md is the owner\'s once written - install-once')
        root_docs = sorted(p for p in by_path if '/' not in p and p.endswith('.md'))
        self.assertEqual(root_docs, ['AGENTS.md', 'CLAUDE.md', 'START_HERE.md'])
        for doc in self._MOVED:
            self.assertIn(f'docs/{doc}', by_path, f'{doc} must install under docs/')
            self.assertEqual(by_path[f'docs/{doc}']['category'], 'operating')
            self.assertNotIn(doc, by_path, f'{doc} must not also install at the root')

    def test_install_puts_start_here_at_the_root_and_the_docs_in_docs(self):
        # The repo's own layout in miniature: SPEC.md and TOOLING.md at the repo
        # root, the owner guides in docs/, START_HERE.md in archive-template/.
        with tempfile.TemporaryDirectory() as td:
            repo = _make_fake_repo(Path(td) / 'repo')
            _write(repo / 'TOOLING.md', '# TOOLING\n')
            _write(repo / 'docs' / 'GETTING_STARTED.md', '# Getting started\n')
            _write(repo / 'docs' / 'CHEATSHEET.md', '# Cheat sheet\n')
            _write(repo / 'archive-template' / 'START_HERE.md', '# Start here\n')
            scaffold._write_manifest(repo)
            archive = Path(td) / 'archive'
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_install(archive, repo)
            self.assertTrue((archive / 'START_HERE.md').is_file())
            for doc in self._MOVED:
                self.assertTrue((archive / 'docs' / doc).is_file(), doc)
                self.assertFalse((archive / doc).exists(), doc)

    def test_update_tools_never_overwrites_an_edited_start_here(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_fake_repo(Path(td) / 'repo')
            _write(repo / 'archive-template' / 'START_HERE.md', '# Start here\n')
            scaffold._write_manifest(repo)
            archive = Path(td) / 'archive'
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_install(archive, repo)
            mine = '# Start here\n\nThe Sample family, centred on Richard Sample.\n'
            _write(archive / 'START_HERE.md', mine)
            # Upstream improves the stock page.
            _write(repo / 'archive-template' / 'START_HERE.md', '# Start here v2\n')
            scaffold._write_manifest(repo)
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_update_tools(archive, repo)
            self.assertEqual((archive / 'START_HERE.md').read_text(encoding='utf-8'), mine)
            self.assertFalse((archive / '.plaintext-backup').exists())

    def test_update_tools_gives_an_older_archive_its_start_here(self):
        # An archive installed before START_HERE.md existed gets one on its next
        # update; it was never delivered there, so nothing of the owner's is lost.
        with tempfile.TemporaryDirectory() as td:
            repo = _make_fake_repo(Path(td) / 'repo')
            archive = Path(td) / 'archive'
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_install(archive, repo)
            self.assertFalse((archive / 'START_HERE.md').exists())
            _write(repo / 'archive-template' / 'START_HERE.md', '# Start here\n')
            scaffold._write_manifest(repo)
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_update_tools(archive, repo)
            self.assertEqual((archive / 'START_HERE.md').read_text(encoding='utf-8'),
                             '# Start here\n')

    def test_start_here_explains_the_archive_to_a_reader_with_no_tools(self):
        text = (ROOT / 'archive-template' / 'START_HERE.md').read_text(encoding='utf-8')
        # The family part the setup interview fills in.
        self.assertIn('<!-- FAMILY', text)
        # Every ID prefix, explained.
        for prefix in ('`p-`', '`s-`', '`c-`', '`l-`', '`h-`', '`e-`'):
            self.assertIn(prefix, text, prefix)
        # How an alias path maps to a folder.
        self.assertIn('roots:', text)
        self.assertIn('fha.yaml', text)
        self.assertIn('documents/', text)
        self.assertIn('photos/', text)
        # Where the rest lives.
        self.assertIn('docs/GETTING_STARTED.md', text)
        self.assertIn('docs/SPEC.md', text)

    def test_every_claim_key_start_here_names_is_a_spec_claim_key(self):
        # The one-screen key table must not teach a key SPEC does not define.
        text = (ROOT / 'archive-template' / 'START_HERE.md').read_text(encoding='utf-8')
        spec = (ROOT / 'SPEC.md').read_text(encoding='utf-8')
        claim_ref = spec.split('### 8.4 Claim field reference', 1)[1].split('### 8.5', 1)[0]
        table = text.split('<!-- claim-keys -->', 1)[1].split('<!-- /claim-keys -->', 1)[0]
        keys = re.findall(r'^\| `([a-z_]+)`', table, re.MULTILINE)
        self.assertGreaterEqual(len(keys), 10, keys)
        for key in keys:
            self.assertRegex(claim_ref, rf'\b{key}:', f'{key} is not a SPEC §8.4 claim key')

    def test_fha_yaml_names_only_docs_an_archive_has(self):
        # The template once sent the owner to a README.md no archive carries.
        shipped = {e['path'] for e in scaffold.generate_manifest(ROOT)['files']}
        text = (ROOT / 'archive-template' / 'fha.yaml').read_text(encoding='utf-8')
        named = set(re.findall(r'\b((?:docs/)?[A-Z][A-Z_]+\.md)\b', text))
        self.assertTrue(named, 'fha.yaml should point the reader at a doc')
        for doc in named:
            self.assertIn(doc, shipped, f'fha.yaml names {doc}, which no archive has')


class GeneratedFilesWriteLfTests(unittest.TestCase):
    """The files scaffold.py generates are written with LF line endings.

    A Windows contributor who regenerated manifest.json got a file full of
    CRLF line endings that git then warned about and that had to be fixed by
    hand before committing. The repo pins *.json to LF (.gitattributes), so
    the generated file must match on every platform. The version stamp an
    archive keeps (and may commit) follows the same rule.
    """

    def test_write_manifest_writes_lf_only(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_fake_repo(Path(td) / 'repo')
            path = scaffold._write_manifest(repo)
            data = path.read_bytes()
        self.assertIn(b'\n', data)
        self.assertNotIn(b'\r\n', data)

    def test_version_stamp_writes_lf_only(self):
        with tempfile.TemporaryDirectory() as td:
            archive = Path(td)
            scaffold._write_version_stamp(archive, {'tools_version': 'x', 'spec_version': '1'})
            data = (archive / scaffold.VERSION_FILE).read_bytes()
        self.assertIn(b'\n', data)
        self.assertNotIn(b'\r\n', data)


@unittest.skipUnless((ROOT / '.git').exists(), 'requires a git checkout')
class ManifestChecksumMatchesGitBlobTests(unittest.TestCase):
    """Postmortem for a manifest checksum that disagreed with git itself.

    The repo's root `.gitattributes` pins `eol=lf` for every text extension
    it ships (`*.md`, `*.py`, `*.json`, `*.yaml`, even `.gitignore`) so
    `write-manifest` computes the same byte-hash on every platform - but it
    had never pinned `.gitattributes` itself. On a Windows checkout that left
    `archive-template/.gitattributes` (and any other file literally named
    `.gitattributes`) falling through to `* text=auto`, which normalized it
    to CRLF in the working tree. `write-manifest` hashes the working-tree
    file, so the committed manifest entry silently drifted from what git's
    own object store (and every LF platform) agrees the file's content is -
    exactly #57's defect shape: a coverage rule that fails to cover the one
    thing it's about, corrupting committed data nothing else checks.

    A wrong checksum here is not cosmetic: `scaffold.generate_manifest`
    (`_sha256_file`) feeds the checksums `fha install`/`fha update-tools`
    compare against an archive's files to decide stock-vs-customized
    (scaffold.py's reconcile logic) - a wrong hash can read a pristine stock
    file as user-modified, or the reverse, on the next update.

    This pins every manifest checksum against git's OWN stored blob
    (`HEAD:<path>`), bypassing the working tree entirely, so a future missing
    `eol=lf` pin is caught the moment the manifest is regenerated - on any
    platform - rather than silently re-committed."""

    @staticmethod
    def _manifest_entries() -> list[dict]:
        return json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))['files']

    @staticmethod
    def _checkout_bytes(srcs: list[str]) -> dict[str, bytes]:
        """{src: the bytes a checkout of HEAD gives that file}, read with one
        `git cat-file --batch` and one `git check-attr --stdin` rather than
        two git processes per file (several hundred files; a process start
        is slow on Windows). A src not committed at HEAD (a brand-new file)
        is left out: there is nothing to compare it with."""
        batch = subprocess.run(
            ['git', 'cat-file', '--batch'], cwd=ROOT, capture_output=True, check=True,
            input=''.join(f'HEAD:{src}\n' for src in srcs).encode('utf-8'),
        ).stdout
        blobs: dict[str, bytes] = {}
        pos = 0
        for src in srcs:
            nl = batch.index(b'\n', pos)
            header = batch[pos:nl].split()
            pos = nl + 1
            if header[-1] == b'missing':
                continue
            size = int(header[2])
            blobs[src] = batch[pos:pos + size]
            pos += size + 1     # the content, then its closing newline
        attrs = subprocess.run(
            ['git', 'check-attr', '--stdin', '-z', 'eol'], cwd=ROOT, capture_output=True,
            check=True, input=''.join(f'{src}\0' for src in blobs).encode('utf-8'),
        ).stdout.split(b'\0')
        # -z output is path NUL attribute NUL value NUL, once per path.
        crlf = {attrs[i].decode('utf-8') for i in range(0, len(attrs) - 2, 3)
                if attrs[i + 2] == b'crlf'}
        # git stores every text blob LF-normalized, but a file pinned
        # `eol=crlf` (the Windows launchers, `*.cmd`) is CHECKED OUT with
        # CRLF on every platform - and the checkout is what ships into an
        # archive, so the CRLF hash is the correct manifest value there.
        # Compare against the bytes a checkout produces, not the raw blob,
        # or this test demands that a deliberately-pinned file be wrong.
        return {src: (content.replace(b'\n', b'\r\n') if src in crlf else content)
                for src, content in blobs.items()}

    def test_every_manifest_checksum_matches_its_git_blob(self):
        """Every entry, including `.gitattributes` and `.gitignore`, the two
        files whose `eol=lf` pin was first found missing. A check of those two
        alone would not have caught the recurrence: `tools/README.md` was
        authored with CRLF, `.gitattributes` normalized it to LF on commit
        (so `git status` stayed clean), and `write-manifest` recorded the
        working tree's CRLF hash - a value no other platform reproduces.
        Three separate audits missed it because they compared the manifest
        against the WORKING TREE, which is circular: it passes on exactly
        this bug. Only git's stored blob is an independent answer.

        Reports every drifted entry at once rather than dying on the first,
        because the failure mode is "whoever regenerated the manifest last
        was on Windows" - which tends to move several files together."""
        entries = self._manifest_entries()
        checkout = self._checkout_bytes([e.get('src', e['path']) for e in entries])
        drifted, compared = [], set()
        for entry in entries:
            src = entry.get('src', entry['path'])
            if src not in checkout:
                continue     # not committed at HEAD (a brand-new file): nothing to compare
            compared.add(entry['path'])
            actual = hashlib.sha256(checkout[src]).hexdigest()
            if entry['sha256'] != actual:
                drifted.append(f"  {entry['path']} (src: {src})\n"
                               f"    manifest: {entry['sha256']}\n"
                               f"    git blob: {actual}")
        self.assertEqual(
            [], drifted,
            "manifest.json records checksums that disagree with git's own stored "
            "bytes for these entries:\n" + '\n'.join(drifted) + '\n'
            "This checkout produced different bytes than the committed blob - "
            "almost always CRLF in the working tree (a missing `eol=lf` pin, or a "
            "file authored with CRLF that git normalized on commit). Fix the line "
            "endings, then regenerate the manifest - never hand-edit a checksum, "
            "and never audit the manifest against the working tree, which cannot "
            "detect this.")
        self.assertLessEqual({'.gitattributes', '.gitignore'}, compared)


class ManifestChecksumMatchesGitBlobSkipGuardTests(unittest.TestCase):
    """PR #60 review finding 3, kept in its own class - not inside
    `ManifestChecksumMatchesGitBlobTests` - because these tests reload and
    re-run that class via `TestLoader`; a meta-test living inside the class
    it reloads would load and run itself too, recursing forever."""

    def test_class_skips_without_a_git_checkout_instead_of_erroring(self) -> None:
        """Unlike the two sibling classes this PR adds
        (test_gitignore.ArchiveTemplateAnchoringTests and
        ExampleArchiveGeneratedIgnoreTests, both
        `@unittest.skipUnless((ROOT / '.git').exists(), 'requires a git
        checkout')`), `ManifestChecksumMatchesGitBlobTests` had no skip
        guard - `git show HEAD:...` (`check=True`) raises an uncaught
        CalledProcessError when there is no `.git` (a zip download, say),
        an ERROR rather than the graceful skip every other git-dependent
        class in this PR gives.

        Reloads test_scaffold with `.git` faked absent - the same condition
        the sibling idiom checks - so the class-level decorator (evaluated
        at class-body execution time, i.e. at reload) bakes in the skip,
        then runs the reloaded class in isolation and checks the result:
        its test must be skipped, not errored or actually run."""
        mod = sys.modules[self.__class__.__module__]
        git_path = str(ROOT / '.git')
        orig_exists = Path.exists

        def _fake_exists(path_self):
            if str(path_self) == git_path:
                return False
            return orig_exists(path_self)

        with mock.patch.object(Path, 'exists', _fake_exists):
            importlib.reload(mod)
        try:
            cls = mod.ManifestChecksumMatchesGitBlobTests
            suite = unittest.TestLoader().loadTestsFromTestCase(cls)
            result = unittest.TestResult()
            suite.run(result)
        finally:
            importlib.reload(mod)      # restore the real (git-present) module state

        self.assertEqual(result.errors, [],
                         f'must skip without a .git checkout, not error: {result.errors}')
        self.assertEqual(result.failures, [])
        self.assertEqual(
            len(result.skipped), suite.countTestCases(),
            'the checksum test must be skipped, not actually run, without a .git checkout')

    def test_genuine_checksum_mismatch_still_fails(self) -> None:
        """The skip guard must not weaken the assertion it guards: a real
        checksum drift (the CRLF-vs-LF postmortem `ManifestChecksumMatches
        GitBlobTests` exists for) has to still fail the test, not be
        swallowed alongside the skip case. Feeds a deliberately wrong
        manifest entry straight into the comparison, bypassing disk/git
        I/O entirely."""
        cls = ManifestChecksumMatchesGitBlobTests
        case = cls('test_every_manifest_checksum_matches_its_git_blob')
        entries = [{'path': '.gitattributes', 'sha256': hashlib.sha256(b'a\n').hexdigest()},
                   {'path': '.gitignore', 'src': 'archive-template/.gitignore', 'sha256': '0' * 64}]
        with mock.patch.object(cls, '_manifest_entries', return_value=entries), \
                mock.patch.object(cls, '_checkout_bytes',
                                  return_value={'.gitattributes': b'a\n',
                                                'archive-template/.gitignore': b'b\n'}):
            with self.assertRaisesRegex(AssertionError,
                                        r'\.gitignore \(src: archive-template/\.gitignore\)'):
                case.test_every_manifest_checksum_matches_its_git_blob()


class InstallTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'

    def tearDown(self):
        self._tmp.cleanup()

    def test_install_copies_files_and_stamps(self):
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        # operating + skeleton landed, remapped correctly
        self.assertTrue((self.archive / 'docs' / 'SPEC.md').is_file())
        self.assertTrue((self.archive / '.fha' / 'tools' /'atool.py').is_file())
        self.assertTrue((self.archive / 'docs' / 'guide.md').is_file())
        self.assertTrue((self.archive / 'fha.yaml').is_file())
        self.assertTrue((self.archive / 'places' / 'places.yaml').is_file())
        self.assertTrue((self.archive / 'sources' / '.gitkeep').is_file())
        # archive-template/ folder itself is never created in the archive
        self.assertFalse((self.archive / 'archive-template').exists())
        # stamp records every copied file's checksum
        stamp = json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))
        self.assertIn('docs/SPEC.md', stamp['files'])
        self.assertIn('fha.yaml', stamp['files'])
        self.assertEqual(stamp['manifest_version'], scaffold.MANIFEST_VERSION)

    def test_install_dry_run_writes_nothing(self):
        rc = scaffold.run_install(self.archive, self.repo, dry_run=True)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse(self.archive.exists())

    def test_reinstall_refused(self):
        scaffold.run_install(self.archive, self.repo)
        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_install(self.archive, self.repo)
        self.assertIn('already', str(ctx.exception).lower())

    def test_missing_source_refused_before_writing(self):
        (self.repo / 'tools' / 'atool.py').unlink()  # manifest still lists it
        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_install(self.archive, self.repo)
        self.assertIn('missing', str(ctx.exception).lower())
        # nothing half-written
        self.assertFalse(self.archive.exists())

    def test_missing_manifest_is_friendly(self):
        (self.repo / 'manifest.json').unlink()
        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_install(self.archive, self.repo)
        self.assertIn('manifest.json', str(ctx.exception))

    def test_python_too_old_is_a_hard_stop(self):
        with mock.patch.object(scaffold.sys, 'version_info', (3, 13, 9)):
            rc = scaffold._cmd_install(argparse.Namespace(
                archive_path=str(self.archive), repo=str(self.repo), dry_run=False))
        self.assertEqual(rc, EXIT_FAILURE)
        self.assertFalse(self.archive.exists())

    def test_exiftool_missing_is_only_advisory(self):
        with mock.patch('scaffold.shutil.which', return_value=None):
            rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)  # install still succeeds
        self.assertTrue((self.archive / 'docs' / 'SPEC.md').is_file())


class ExecBitRepairTest(unittest.TestCase):
    """A chmod is a mutation: it must be previewed and it must be audited."""

    def setUp(self):
        if os.name == 'nt':
            self.skipTest('POSIX permission bits only')
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        _write(self.repo / 'fha', '#!/bin/sh\necho hi\n')
        (self.repo / 'fha').chmod(0o755)
        scaffold._write_manifest(self.repo)
        self.archive = self.tmp / 'archive'
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(self.archive, self.repo)
        # Bytes stay current; only the mode is lost - as a Windows round trip,
        # a zip without Unix modes, or a sync service would leave it.
        (self.archive / 'fha').chmod(0o644)

    def tearDown(self):
        self._tmp.cleanup()

    def test_dry_run_previews_the_repair_and_changes_nothing(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            scaffold.run_update_tools(self.archive, self.repo, dry_run=True)
        self.assertIn('would restore the executable permission', buf.getvalue())
        # And the preview really was a preview.
        self.assertFalse((self.archive / 'fha').stat().st_mode & 0o111,
                         'a dry run must not chmod')

    def test_the_repair_is_recorded_in_changed(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertTrue((self.archive / 'fha').stat().st_mode & 0o111,
                        'the live run must repair the bit')
        self.assertTrue(
            any(c.endswith('/fha') for c in rc.changed),
            'a repaired launcher is a mutation and belongs in changed')


class FlatArchiveRefusalTest(unittest.TestCase):
    """Both install AND update must refuse an unstamped flat archive.

    update-tools is the command an owner of a hand-copied archive reaches for,
    so the refusal install got is worth little if this one silently vendors a
    second copy and switches the first off.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        # A hand-copied pre-.fha archive: tools at the root, no stamp.
        _write(self.archive / 'tools' / 'fha.py', 'print("legacy")\n')
        _write(self.archive / 'design' / 'custom.css', '/* my colours */\n')
        _write(self.archive / 'fha.yaml', 'roots: {}\n')

    def tearDown(self):
        self._tmp.cleanup()

    def test_update_refuses_and_writes_nothing(self):
        with self.assertRaises(scaffold.ScaffoldError) as caught:
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_update_tools(self.archive, self.repo)
        msg = str(caught.exception)
        self.assertIn('tools', msg)
        self.assertIn('custom.css', msg, 'the stylesheet is the thing most '
                                         'likely to be lost, so name it')
        # Nothing vendored, nothing stamped, the owner's files untouched.
        self.assertFalse((self.archive / '.fha').exists())
        self.assertFalse((self.archive / '.plaintext-version').exists())
        self.assertEqual(
            (self.archive / 'design' / 'custom.css').read_text(encoding='utf-8'),
            '/* my colours */\n')

    def test_a_stamp_with_no_usable_file_map_is_treated_as_unstamped(self):
        # `{"files": []}` is a perfectly good object that records nothing. A
        # `stamp is None` check waves it past while _plan_update still finds no
        # flat files to retire - so the guard has to ask "does anything record
        # what is on disk?", not "is there a file?".
        for broken in ({'files': []}, {'files': {}}, {'files': 'nope'}, {}):
            with self.subTest(stamp=broken):
                _write(self.archive / '.plaintext-version', json.dumps(broken))
                with self.assertRaises(scaffold.ScaffoldError):
                    with contextlib.redirect_stdout(io.StringIO()):
                        scaffold.run_update_tools(self.archive, self.repo)
                self.assertFalse((self.archive / '.fha').exists())
                self.assertEqual(
                    (self.archive / 'design' / 'custom.css').read_text(
                        encoding='utf-8'), '/* my colours */\n')

    def test_a_stamped_archive_is_unaffected(self):
        # The guard keys on the ABSENCE of a stamp; a normal archive must update.
        shutil.rmtree(self.archive)
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(self.archive, self.repo)
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_CLEAN)


class ResumeInterruptedInstallTest(unittest.TestCase):
    """An interrupted install must accept the bytes it copied itself."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')

    def tearDown(self):
        self._tmp.cleanup()

    def test_resume_accepts_source_bytes_that_differ_from_the_manifest(self):
        # The packaged source differs from the manifest's prediction, as a zip
        # built from repository blobs does for CRLF-pinned launchers.
        manifest = json.loads((self.repo / 'manifest.json').read_text(encoding='utf-8'))
        entry = next(e for e in manifest['files'] if e.get('category') == 'operating')
        src = self.repo / entry.get('src', entry['path'])
        _write(src, 'packaged bytes\n')          # manifest still holds the old sha

        archive = self.tmp / 'archive'
        archive.mkdir()
        # Interrupted: this file was copied, the stamp was never written.
        dest = archive / entry['path']
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)

        with contextlib.redirect_stdout(io.StringIO()):
            rc = scaffold.run_install(archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_CLEAN,
                         'resuming must not refuse the bytes install copied')


class FlatLayoutRefusalTest(unittest.TestCase):
    """A flat archive is refused whatever its stamp says.

    The case that matters is an archive installed by the PREVIOUS release: a
    perfectly valid populated stamp AND flat tools. Guards keyed on the stamp
    let it through, and the retire-and-add path then performs the layout
    conversion this project decided not to build.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        _write(self.archive / 'tools' / 'fha.py', 'print("previous release")\n')
        _write(self.archive / 'design' / 'custom.css', '/* my colours */\n')
        _write(self.archive / 'fha.yaml', 'roots: {}\n')

    def tearDown(self):
        self._tmp.cleanup()

    def _stamps(self):
        """Every stamp shape a flat archive can plausibly carry."""
        populated = {'manifest_version': '1', 'files': {
            'tools/fha.py': scaffold._sha256_file(self.archive / 'tools' / 'fha.py'),
            'design/custom.css': 'whatever'}}
        return [None, {}, {'files': []}, {'files': {}}, populated]

    def test_every_stamp_shape_is_refused(self):
        for stamp in self._stamps():
            with self.subTest(stamp='none' if stamp is None else str(stamp)[:30]):
                stamp_file = self.archive / '.plaintext-version'
                if stamp is None:
                    stamp_file.unlink(missing_ok=True)
                else:
                    _write(stamp_file, json.dumps(stamp))
                with self.assertRaises(scaffold.ScaffoldError):
                    with contextlib.redirect_stdout(io.StringIO()):
                        scaffold.run_update_tools(self.archive, self.repo)
                self.assertFalse((self.archive / '.fha').exists())
                self.assertEqual(
                    (self.archive / 'design' / 'custom.css').read_text(
                        encoding='utf-8'), '/* my colours */\n',
                    'the owner styling must never be swapped for stock')


class CrlfLauncherTest(unittest.TestCase):
    """A ZIP carries repository blobs, so .cmd arrives LF whatever git says."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        (self.repo / 'fha.cmd').write_bytes(b'@echo off\ngoto :run\n:run\n')
        (self.repo / 'serve.cmd').write_bytes(b'@echo off\ngoto :run\n:run\n')
        scaffold._write_manifest(self.repo)

    def tearDown(self):
        self._tmp.cleanup()

    def test_install_normalizes_launchers_to_crlf(self):
        archive = self.tmp / 'archive'
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(archive, self.repo)
        for name in ('fha.cmd', 'serve.cmd'):
            raw = (archive / name).read_bytes()
            self.assertIn(b'\r\n', raw, f'{name} must be CRLF in the archive')
            self.assertNotIn(b'\n\n', raw.replace(b'\r\n', b''),
                             f'{name} must not keep bare LF endings')

    def test_the_stamp_records_the_normalized_bytes(self):
        archive = self.tmp / 'archive'
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(archive, self.repo)
        stamp = json.loads(
            (archive / '.plaintext-version').read_text(encoding='utf-8'))
        self.assertEqual(stamp['files']['fha.cmd'],
                         scaffold._sha256_file(archive / 'fha.cmd'),
                         'the baseline must match what is really on disk')
        # And a follow-up update must not call the untouched launcher edited.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            scaffold.run_update_tools(archive, self.repo)
        self.assertNotIn('has been backed up', buf.getvalue())


class SymlinkDestinationTest(unittest.TestCase):
    """Writing through a link changes whatever it points at, possibly outside."""

    def setUp(self):
        if os.name == 'nt':
            self.skipTest('POSIX symlinks')
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.outside = self.tmp / 'SECRET.txt'
        _write(self.outside, 'private\n')

    def tearDown(self):
        self._tmp.cleanup()

    def test_a_symlinked_destination_is_refused(self):
        (self.archive / 'sources').mkdir(parents=True)
        os.symlink(self.outside, self.archive / 'sources' / '.gitkeep')
        with self.assertRaises(scaffold.ScaffoldError) as caught:
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_install(self.archive, self.repo)
        self.assertIn('symbolic link', str(caught.exception))
        self.assertEqual(self.outside.read_text(encoding='utf-8'), 'private\n')

    def test_a_symlinked_ANCESTOR_is_refused(self):
        # The subtler half: nothing is a link at the destination itself, but a
        # parent directory puts every path beneath it somewhere else.
        elsewhere = self.tmp / 'elsewhere'
        elsewhere.mkdir()
        self.archive.mkdir()
        os.symlink(elsewhere, self.archive / 'sources')
        with self.assertRaises(scaffold.ScaffoldError) as caught:
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_install(self.archive, self.repo)
        self.assertIn('symbolic link', str(caught.exception))
        self.assertFalse(list(elsewhere.iterdir()), 'nothing may be written there')

    def test_update_refuses_too(self):
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(self.archive, self.repo)
        target = self.archive / 'docs' / 'guide.md'
        target.unlink()
        os.symlink(self.outside, target)
        with self.assertRaises(scaffold.ScaffoldError):
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(self.outside.read_text(encoding='utf-8'), 'private\n')


class CrlfFailureIsReportedTest(unittest.TestCase):
    """A launcher that cannot be normalized is a failure, not a shrug.

    Mock-driven: the real trigger is a read-only destination, which is a no-op
    for root - so a permission-based test would silently skip in exactly the
    environments most likely to run as root.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        (self.repo / 'fha.cmd').write_bytes(b'@echo off\ngoto :r\n:r\n')
        scaffold._write_manifest(self.repo)

    def tearDown(self):
        self._tmp.cleanup()

    def test_install_surfaces_a_normalization_failure(self):
        with mock.patch.object(scaffold, '_normalize_crlf',
                               side_effect=OSError(13, 'Permission denied')):
            with self.assertRaises(scaffold.ScaffoldError):
                with contextlib.redirect_stdout(io.StringIO()):
                    scaffold.run_install(self.tmp / 'archive', self.repo)

    def test_update_reports_it_and_keeps_the_old_launcher(self):
        archive = self.tmp / 'archive'
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(archive, self.repo)
        before = (archive / 'fha.cmd').read_bytes()
        (self.repo / 'fha.cmd').write_bytes(b'@echo off\ngoto :new\n:new\n')
        scaffold._write_manifest(self.repo)

        buf = io.StringIO()
        with mock.patch.object(scaffold, '_normalize_crlf',
                               side_effect=OSError(13, 'Permission denied')):
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = scaffold.run_update_tools(archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)
        self.assertIn('fha.cmd', str(rc.data.get('failures', '')))
        # Normalized before the swap, so a failure leaves the OLD launcher whole
        # rather than a half-right new one.
        self.assertEqual((archive / 'fha.cmd').read_bytes(), before)


class DuplicateManifestPathTest(unittest.TestCase):
    """One archive file, one source, one lifecycle."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')

    def tearDown(self):
        self._tmp.cleanup()

    def test_a_repeated_destination_is_refused(self):
        manifest = json.loads((self.repo / 'manifest.json').read_text(encoding='utf-8'))
        dupe = dict(manifest['files'][0])
        dupe['src'] = 'docs/guide.md'
        manifest['files'].append(dupe)
        _write(self.repo / 'manifest.json', json.dumps(manifest))
        with self.assertRaises(scaffold.ScaffoldError) as caught:
            scaffold.load_manifest(self.repo)
        self.assertIn('twice', str(caught.exception))


class DirectoryDestinationTest(unittest.TestCase):
    """A contained path can still name the human's records folder.

    `people` is contained, ordinary-looking, and is where the genealogy lives.
    Treated as a file it gets moved wholesale into .plaintext-backup/ and
    replaced - the records being the collateral of a damaged packing list.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(self.archive, self.repo)
        # The owner's records.
        _write(self.archive / 'people' / 'P-abcd.md', '# Margaret\n')
        manifest = json.loads((self.repo / 'manifest.json').read_text(encoding='utf-8'))
        manifest['files'].append({'path': 'people', 'category': 'operating',
                                  'src': 'tools/atool.py', 'sha256': 'x'})
        _write(self.repo / 'manifest.json', json.dumps(manifest))

    def tearDown(self):
        self._tmp.cleanup()

    def test_update_refuses_and_the_records_survive(self):
        with self.assertRaises(scaffold.ScaffoldError) as caught:
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_update_tools(self.archive, self.repo)
        self.assertIn('people', str(caught.exception))
        self.assertTrue((self.archive / 'people').is_dir())
        self.assertEqual(
            (self.archive / 'people' / 'P-abcd.md').read_text(encoding='utf-8'),
            '# Margaret\n')
        self.assertFalse((self.archive / '.plaintext-backup').exists(),
                         'nothing may be moved aside before the refusal')

    def test_install_refuses_too(self):
        fresh = self.tmp / 'fresh'
        (fresh / 'people').mkdir(parents=True)
        _write(fresh / 'people' / 'P-abcd.md', '# Margaret\n')
        with self.assertRaises(scaffold.ScaffoldError):
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_install(fresh, self.repo)
        self.assertEqual(
            (fresh / 'people' / 'P-abcd.md').read_text(encoding='utf-8'),
            '# Margaret\n')


class ManifestCategoryTest(unittest.TestCase):
    """An unrecognized category installs and is then never managed again."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        self.pristine = (self.repo / 'manifest.json').read_text(encoding='utf-8')

    def tearDown(self):
        self._tmp.cleanup()

    def test_missing_or_unknown_category_is_refused(self):
        for value in (None, 'operatng', 'data', ''):
            with self.subTest(category=value):
                manifest = json.loads(self.pristine)
                if value is None:
                    manifest['files'][0].pop('category', None)
                else:
                    manifest['files'][0]['category'] = value
                _write(self.repo / 'manifest.json', json.dumps(manifest))
                with self.assertRaises(scaffold.ScaffoldError) as caught:
                    scaffold.load_manifest(self.repo)
                self.assertIn('category', str(caught.exception))

    def test_the_real_manifest_still_loads(self):
        self.assertTrue(scaffold.load_manifest(ROOT)['files'])


class ManifestContainmentTest(unittest.TestCase):
    """A manifest is a downloaded file; it must not be able to reach outside."""

    ESCAPES = ('../outside.txt', 'a/../../b', '/etc/passwd', 'C:\\Windows\\x',
               '\\\\server\\share\\x', 'tools\\fha.py', '..')

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        self.pristine = (self.repo / 'manifest.json').read_text(encoding='utf-8')

    def tearDown(self):
        self._tmp.cleanup()

    def test_escaping_paths_are_refused(self):
        for field in ('path', 'src'):
            for bad in self.ESCAPES:
                with self.subTest(field=field, value=bad):
                    _write(self.repo / 'manifest.json', self.pristine)
                    manifest = json.loads(self.pristine)
                    manifest['files'][0][field] = bad
                    _write(self.repo / 'manifest.json', json.dumps(manifest))
                    with self.assertRaises(scaffold.ScaffoldError):
                        scaffold.load_manifest(self.repo)

    def test_ordinary_paths_still_load(self):
        # The guard must not refuse the manifest the project actually ships.
        manifest = scaffold.load_manifest(self.repo)
        self.assertTrue(manifest['files'])
        real = scaffold.load_manifest(ROOT)
        self.assertTrue(real['files'])

    def test_install_cannot_write_outside_the_archive(self):
        victim = self.tmp / 'VICTIM.txt'
        _write(victim, 'do not touch\n')
        manifest = json.loads(self.pristine)
        manifest['files'].append({'path': '../VICTIM.txt', 'category': 'operating',
                                  'src': 'tools/atool.py', 'sha256': 'x'})
        _write(self.repo / 'manifest.json', json.dumps(manifest))
        with self.assertRaises(scaffold.ScaffoldError):
            with contextlib.redirect_stdout(io.StringIO()):
                scaffold.run_install(self.tmp / 'archive', self.repo)
        self.assertEqual(victim.read_text(encoding='utf-8'), 'do not touch\n')


class InstallBaselineTest(unittest.TestCase):
    """The stamp must record the bytes that actually landed."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')

    def tearDown(self):
        self._tmp.cleanup()

    def test_baseline_is_the_installed_bytes_not_the_manifest_prediction(self):
        # A package built from the repository blobs can carry different bytes
        # than the checkout the manifest was generated in - LF vs CRLF launchers
        # being the case in hand. Trusting the manifest's prediction makes the
        # next release that touches the file call an untouched copy "customized".
        scaffold._write_manifest(self.repo)
        manifest = json.loads((self.repo / 'manifest.json').read_text(encoding='utf-8'))
        target = next(e for e in manifest['files']
                      if e.get('category') == 'operating')
        # Source on disk differs from what the manifest recorded, as a
        # differently-packaged download would.
        src = self.repo / target.get('src', target['path'])
        _write(src, 'packaged differently\n')
        _write(self.repo / 'manifest.json', json.dumps(manifest))

        archive = self.tmp / 'archive'
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(archive, self.repo)

        stamp = json.loads(
            (archive / '.plaintext-version').read_text(encoding='utf-8'))
        on_disk = scaffold._sha256_file(archive / target['path'])
        self.assertEqual(
            stamp['files'][target['path']], on_disk,
            'the recorded baseline must be the installed bytes')
        self.assertNotEqual(
            stamp['files'][target['path']], target['sha256'],
            'and NOT the manifest prediction when the two differ')

        # The consequence that matters: the next update sees no customization.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            scaffold.run_update_tools(archive, self.repo)
        self.assertNotIn('has been backed up', buf.getvalue(),
                         'an untouched file must never be reported as edited')


class InstallUnreadableTargetTest(unittest.TestCase):
    """An unreadable file must refuse plainly, not raise out of the CLI.

    Driven with a mocked read failure rather than chmod 0o000: the real
    permission trick is a no-op for root, so a privilege-dependent test would
    silently skip in exactly the environments most likely to run as root - and a
    test that does not run is not a guard.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')

    def tearDown(self):
        self._tmp.cleanup()

    def test_unreadable_target_file_is_a_plain_refusal(self):
        archive = self.tmp / 'archive'
        archive.mkdir()
        _write(archive / 'docs' / 'SPEC.md', 'mine\n')

        real_sha = scaffold._sha256_file

        def unreadable(path, *a, **kw):
            if Path(path).name == 'SPEC.md' and archive in Path(path).parents:
                raise OSError(13, 'Permission denied')
            return real_sha(path, *a, **kw)

        with mock.patch.object(scaffold, '_sha256_file', side_effect=unreadable):
            with self.assertRaises(scaffold.ScaffoldError) as caught:
                scaffold.run_install(archive, self.repo)
        # A ScaffoldError is what _cmd_install knows how to print; an OSError
        # escaping here is the traceback this guard exists to prevent.
        self.assertIn('SPEC.md', str(caught.exception))
        self.assertIn('permission', str(caught.exception).lower())


class ZipWorkshopLauncherTest(unittest.TestCase):
    """A workshop unzipped from a download has no Unix modes at all.

    Deriving "should this be executable?" from the source copy's mode then
    concludes no, installs a launcher nobody can run, and leaves the repair pass
    agreeing there is nothing to repair - so `./fha` fails with "Permission
    denied" and no amount of update-tools fixes it. The requirement belongs to
    the archive contract, not to whichever copy of the repo we install from.
    """

    def setUp(self):
        if os.name == 'nt':
            self.skipTest('POSIX permission bits only')
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        _write(self.repo / 'fha', '#!/bin/sh\necho hi\n')
        (self.repo / 'fha').chmod(0o644)      # as a zip extraction leaves it
        scaffold._write_manifest(self.repo)

    def tearDown(self):
        self._tmp.cleanup()

    def test_install_from_a_zip_workshop_yields_a_runnable_launcher(self):
        archive = self.tmp / 'archive'
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(archive, self.repo)
        self.assertTrue((archive / 'fha').stat().st_mode & 0o111,
                        'the installed launcher must be runnable even when the '
                        'source copy carries no execute bit')

    def test_update_repairs_it_even_when_the_source_lacks_the_bit(self):
        archive = self.tmp / 'archive'
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(archive, self.repo)
        (archive / 'fha').chmod(0o644)
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_update_tools(archive, self.repo)
        self.assertTrue((archive / 'fha').stat().st_mode & 0o111,
                        'the repair pass must not take the zip source as '
                        'authority on whether the launcher is executable')


class PipCommandTest(unittest.TestCase):
    """The recovery command must run as printed, for the interpreter it names."""

    def test_a_spaced_interpreter_path_is_quoted(self):
        import _lib
        with mock.patch.object(_lib.sys, 'executable', '/home/u/Family Tools/python'):
            cmd = _lib.pip_command('pyyaml')
        # Pasteable: the shell must see one argument, not two.
        self.assertEqual(shlex.split(cmd)[0], '/home/u/Family Tools/python')
        self.assertEqual(shlex.split(cmd)[1:], ['-m', 'pip', 'install', 'pyyaml'])

    def test_a_spaced_requirements_path_is_quoted_too(self):
        # Quoting the interpreter but not the `-r` argument just moves the split
        # one argument to the right - and an archive called "Family Archive" is
        # an entirely ordinary thing to have.
        import _lib
        with mock.patch.object(_lib.sys, 'executable', '/home/u/py env/bin/python'):
            cmd = _lib.pip_command('-r /home/u/Family Archive/.fha/tools/requirements.txt')
        self.assertEqual(
            shlex.split(cmd),
            ['/home/u/py env/bin/python', '-m', 'pip', 'install', '-r',
             '/home/u/Family Archive/.fha/tools/requirements.txt'])

    def test_it_names_the_running_interpreter(self):
        # pip_command quotes platform-appropriately (POSIX single quotes,
        # Windows double quotes), so unwrap whichever style arrived rather than
        # assert one of them - asserting shlex.quote() here fails on any
        # Windows interpreter installed under a spaced path
        # (C:\Program Files\...), where double quotes are correct.
        import _lib
        cmd = _lib.pip_command('pyyaml')
        head, sep, _rest = cmd.partition(' -m pip install ')
        self.assertTrue(sep, f'unexpected shape: {cmd}')
        self.assertEqual(head.strip('\'"'), _lib.sys.executable)

    def test_the_pypdf_cap_reads_the_same_on_every_shell(self):
        # Someone who pastes the printed pypdf command must get the same
        # version cap requirements.txt sets, or a fresh pypdf splits words in
        # his PDF text apart. `<` unquoted is a redirect in every shell, and
        # the generated command reference must not differ between machines,
        # so the requirement is double-quoted on Mac, Linux and Windows alike.
        import _lib
        for os_name in ('posix', 'nt'):
            with self.subTest(os_name=os_name), \
                 mock.patch.object(_lib.os, 'name', os_name):
                cmd = _lib.pip_command(_lib.PYPDF_REQUIREMENT)
            self.assertTrue(cmd.endswith(f' -m pip install "{_lib.PYPDF_REQUIREMENT}"'), cmd)
        self.assertEqual(shlex.split(cmd)[-1], _lib.PYPDF_REQUIREMENT)

    def test_the_pypdf_cap_matches_requirements_txt(self):
        import _lib
        reqs = (ROOT / 'tools' / 'requirements.txt').read_text(encoding='utf-8')
        pinned = [line.strip() for line in reqs.splitlines()
                  if line.strip().startswith('pypdf>')]
        self.assertEqual(pinned, [_lib.PYPDF_REQUIREMENT])


def _windows_quote(word: str) -> str:
    """shell_quote's Windows spelling, on any machine: the branch is pure text
    (list2cmdline is plain Python), so CI on Linux pins it too."""
    import _lib
    with mock.patch.object(_lib.os, 'name', 'nt'):
        return _lib.shell_quote(word)


class ShellQuotePowerShellTest(unittest.TestCase):
    """#400: a command printed for him to paste into Windows PowerShell must
    run the first time, with the place name or caption exactly as written.

    PowerShell 5.1 hands an argument to `fha.cmd` without escaping the double
    quotes inside it, and treats `$` and a backtick inside double quotes as
    its own. A value carrying any of those is printed in single quotes around
    a double-quoted value with each inner `"` doubled, the one spelling that
    reached fha intact in the PowerShell 5.1 paste tests on #400."""

    def test_a_double_quote_gets_the_powershell_spelling(self):
        cases = {
            'Springfield, "Old Town", Ohio': '\'"Springfield, ""Old Town"", Ohio"\'',
            'Calvin "Cal" Hartley': '\'"Calvin ""Cal"" Hartley"\'',
            'O\'Brien "Farm"': '\'"O\'\'Brien ""Farm"""\'',
            'a"b': '\'"a""b"\'',
            '"': '\'""""\'',
        }
        for word, expected in cases.items():
            with self.subTest(word=word):
                self.assertEqual(_windows_quote(word), expected)

    def test_dollar_backtick_and_curly_double_quotes_get_it_too(self):
        # Inside PowerShell double quotes `$5` is an (empty) variable, a
        # backtick escapes the next letter, and a curly double quote closes
        # the string: each one saved different words, or split the value.
        cases = {
            'Cost $5 total': '\'"Cost $5 total"\'',
            '$HOME': '\'"$HOME"\'',
            'a`b c': '\'"a`b c"\'',
            'The \u201cOld Manse\u201d': '\'"The \u201cOld Manse\u201d"\'',
        }
        for word, expected in cases.items():
            with self.subTest(word=word):
                self.assertEqual(_windows_quote(word), expected)

    def test_a_cmd_symbol_with_no_space_keeps_its_quotes_through_powershell(self):
        # With no space in the value PowerShell strips the double quotes,
        # so fha.cmd met a bare `A&B` and ran `B` as a second command.
        for word in ('A&B', 'a|b', 'a<b', 'a>b', 'a^b'):
            with self.subTest(word=word):
                self.assertEqual(_windows_quote(word), f'\'"{word}"\'')

    def test_curly_apostrophes_are_doubled_inside_the_single_quotes(self):
        # PowerShell closes a single-quoted string on a curly apostrophe too.
        self.assertEqual(_windows_quote('O\u2019Brien "Farm"'),
                         '\'"O\u2019\u2019Brien ""Farm"""\'')

    def test_backslashes_next_to_a_quote_or_at_the_end_are_doubled(self):
        # The program reading the line takes `\"` as a literal quote and a
        # trailing `\` as escaping the closing quote; doubling keeps both.
        self.assertEqual(_windows_quote('a\\"b'), '\'"a\\\\""b"\'')
        self.assertEqual(_windows_quote('C:\\Old "Town"\\'), '\'"C:\\Old ""Town""\\\\"\'')

    def test_a_value_both_shells_take_keeps_the_double_quote_spelling(self):
        # Command Prompt reads single quotes as part of the value, so the
        # PowerShell-only spelling is kept to values that need it.
        cases = {
            'Old Town': '"Old Town"',
            'A & B': '"A & B"',
            'plain': 'plain',
            "O'Brien-Farm_(1950).tif": '"O\'Brien-Farm_(1950).tif"',
            'O\u2019Brien': '"O\u2019Brien"',
            '#4': '"#4"',
            'C:\\Old Town\\': '"C:\\Old Town\\\\"',
        }
        for word, expected in cases.items():
            with self.subTest(word=word):
                self.assertEqual(_windows_quote(word), expected)

    def test_the_pip_line_keeps_the_command_prompt_spelling(self):
        # The "install the missing package" line starts with a quoted
        # interpreter path, which only Command Prompt runs, so an archive
        # folder like `D:\Smith&Jones` must not get the PowerShell spelling:
        # pip would be told to read a file named with apostrophes round it.
        import _lib
        with mock.patch.object(_lib.os, 'name', 'nt'), \
                mock.patch.object(_lib.sys, 'executable', 'C:\\Program Files\\Py\\python.exe'):
            cmd = _lib.pip_command('-r D:\\Smith&Jones\\requirements.txt')
        self.assertEqual(cmd, '"C:\\Program Files\\Py\\python.exe" -m pip install '
                              '-r "D:\\Smith&Jones\\requirements.txt"')

    @unittest.skipIf(os.name == 'nt', 'POSIX branch')
    def test_posix_shells_still_get_shlex_quoting(self):
        import _lib
        for word in ('Springfield, "Old Town", Ohio', 'Cost $5', 'A&B', 'a`b'):
            with self.subTest(word=word):
                self.assertEqual(_lib.shell_quote(word), shlex.quote(word))


class PrintedCommandLauncherTest(unittest.TestCase):
    """#400, owner's call: a printed command whose value may carry the
    PowerShell-only spelling starts `.\\fha` on Windows, a line PowerShell
    runs, never a bare `fha`, which only Command Prompt runs and which there
    would save the value with stray apostrophes."""

    BARE_FHA = re.compile(r'(?<![\\/.\w-])fha [a-z]')

    def test_fha_launcher_is_the_spelling_each_shell_runs(self):
        import _lib
        with mock.patch.object(_lib.os, 'name', 'nt'):
            self.assertEqual(_lib.fha_launcher(), '.\\fha')
        with mock.patch.object(_lib.os, 'name', 'posix'):
            self.assertEqual(_lib.fha_launcher(), './fha')

    def test_no_command_built_with_shell_quote_starts_with_a_bare_fha(self):
        # The class sweep: every statement in tools/ that quotes a value with
        # shell_quote must spell the launcher, not type `fha ` by hand.
        import ast
        offenders = []
        for path in sorted((ROOT / 'tools').glob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for stmt in ast.walk(tree):
                if not isinstance(stmt, ast.stmt) or isinstance(
                        stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                               ast.If, ast.For, ast.While, ast.With, ast.Try,
                               ast.Match)):
                    continue
                calls = [n for n in ast.walk(stmt) if isinstance(n, ast.Call)
                         and getattr(n.func, 'id', getattr(n.func, 'attr', None))
                         == 'shell_quote']
                if not calls:
                    continue
                texts = [n.value for n in ast.walk(stmt)
                         if isinstance(n, ast.Constant) and isinstance(n.value, str)]
                if any(self.BARE_FHA.search(t) for t in texts):
                    offenders.append(f'{path.name}:{stmt.lineno}')
        self.assertEqual(offenders, [], 'print these with _lib.fha_launcher()')


@unittest.skipUnless(os.name == 'nt' and shutil.which('powershell.exe')
                     and (shutil.which('py') or shutil.which('python')),
                     'pastes into Windows PowerShell 5.1 and Command Prompt')
class ShellQuotePasteRoundTripTest(unittest.TestCase):
    """#400, for real: paste the printed command into PowerShell 5.1 and into
    Command Prompt, through the archive's own fha.cmd, and check what fha
    receives. CI runs Linux, so this runs on a Windows machine only."""

    POWERSHELL_WORDS = [
        'Springfield, "Old Town", Ohio', 'Calvin "Cal" Hartley', 'O\'Brien "Farm"', 'a"b', '"',
        'Cost $5 total', '$HOME', 'a`b c', 'The \u201cOld Manse\u201d', 'A&B', 'a|b',
        '\u0141\u00f3d\u017a "\u00e9" \u4e2d', 'C:\\Old "Town"\\', 'O\u2019Brien "Farm"',
        'a "b & c" d', 'x;y & "z" $w `v\'',
    ]
    BOTH_SHELL_WORDS = [
        'Old Town', 'A & B', 'plain', "O'Brien-Farm_(1950).tif", 'O\u2019Brien',
        '\u0141\u00f3d\u017a \u00e9 \u4e2d', 'C:\\Old Town\\', 'a;b', '-leading', '#4 Main St',
    ]

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        shutil.copyfile(ROOT / 'fha.cmd', self.tmp / 'fha.cmd')
        (self.tmp / 'tools').mkdir()
        # Stands in for the real entrypoint: records the argv fha.cmd handed it.
        (self.tmp / 'tools' / 'fha.py').write_text(
            'import json, os, sys\n'
            "with open(os.environ['ARGV_OUT'], 'w', encoding='utf-8') as f:\n"
            '    json.dump(sys.argv[1:], f)\n', encoding='utf-8')

    def tearDown(self):
        self._tmp.cleanup()

    def _cases(self, words):
        for word in words:
            q = _windows_quote(word)
            yield f'place --name={q}', ['place', '--name=' + word]
            yield f'place --name {q} --root x', ['place', '--name', word, '--root', 'x']

    def _received(self, i):
        out = self.tmp / f'{i}.json'
        return json.loads(out.read_text(encoding='utf-8')) if out.exists() else None

    def test_powershell_5_1_receives_every_value_intact(self):
        cases = list(self._cases(self.POWERSHELL_WORDS + self.BOTH_SHELL_WORDS))
        lines = self.tmp / 'lines.txt'
        lines.write_text('\n'.join('.\\fha ' + args for args, _ in cases) + '\n', encoding='utf-8')
        # Invoke-Expression parses each line exactly as a paste at the prompt.
        script = (
            f"Set-Location -LiteralPath '{self.tmp}'\n"
            f"$lines = [IO.File]::ReadAllLines('{lines}', [Text.Encoding]::UTF8)\n"
            'for ($i = 0; $i -lt $lines.Length; $i++) {\n'
            f"  $env:ARGV_OUT = '{self.tmp}\\' + $i + '.json'\n"
            '  try { Invoke-Expression $lines[$i] } catch { }\n'
            '}\n')
        (self.tmp / 'paste.ps1').write_bytes(b'\xef\xbb\xbf' + script.encode('utf-8'))
        subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                        '-File', str(self.tmp / 'paste.ps1')], capture_output=True, timeout=300)
        for i, (args, expected) in enumerate(cases):
            with self.subTest(line=args):
                self.assertEqual(self._received(i), expected)

    def test_command_prompt_still_receives_the_values_both_shells_take(self):
        for i, (args, expected) in enumerate(self._cases(self.BOTH_SHELL_WORDS)):
            env = dict(os.environ, ARGV_OUT=str(self.tmp / f'{i}.json'))
            subprocess.run(f'cmd.exe /d /s /c ".\\fha {args}"', cwd=self.tmp, env=env,
                           capture_output=True, timeout=60)
            with self.subTest(line=args):
                self.assertEqual(self._received(i), expected)


class InstallTemplateHandCopyTest(unittest.TestCase):
    """The documented zip on-ramp: copy archive-template/, then run install.

    SETUP_FROM_ZIP.md tells people to do exactly this, so install's preflight has
    to accept bytes that are already sitting at a destination when they are
    pristine stock - the permissive half of `_acceptable` - while still refusing
    bytes the owner has started editing. Without a test here, tightening that set
    passes the whole suite while silently blocking every hand-copy user.

    (`_acceptable`'s third branch - "what the TEMPLATE ships at this path" -
    existed for README.md, the one operating file whose archive-template
    counterpart differed by design. README.md no longer ships, and any other
    archive-template file at an operating path would be a duplicate manifest
    entry, so that branch now only ever agrees with the source branch. It is left
    in place as the guard for the hand-copy path; nothing currently exercises it
    on its own.)
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')

    def tearDown(self):
        self._tmp.cleanup()

    def test_install_accepts_a_pristine_hand_copied_template(self):
        archive = self.tmp / 'archive'
        archive.mkdir()
        # What the guide tells the user to do: copy the template across first.
        for rel in ('fha.yaml', 'places/places.yaml'):
            _write(archive / rel,
                   (self.repo / 'archive-template' / rel).read_text(encoding='utf-8'))

        with contextlib.redirect_stdout(io.StringIO()):
            rc = scaffold.run_install(archive, self.repo)

        self.assertEqual(rc.exit_code, EXIT_CLEAN)
        # The operating layer landed alongside the copy, and the stamp knows it.
        self.assertTrue((archive / 'docs' / 'SPEC.md').is_file())
        stamp = json.loads(
            (archive / '.plaintext-version').read_text(encoding='utf-8'))
        self.assertIn('fha.yaml', stamp['files'])

    def test_install_still_refuses_an_edited_operating_file(self):
        # The refusal side must survive the permissive branch: bytes that are
        # neither stock nor the template are the owner's own work.
        archive = self.tmp / 'archive'
        archive.mkdir()
        _write(archive / 'docs' / 'SPEC.md', '# my own notes, do not clobber\n')
        with self.assertRaises(scaffold.ScaffoldError) as caught:
            scaffold.run_install(archive, self.repo)
        self.assertIn('SPEC.md', str(caught.exception))


class UpdateToolsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        scaffold.run_install(self.archive, self.repo)

    def tearDown(self):
        self._tmp.cleanup()

    def _stamp(self):
        return json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))

    def test_malformed_stamp_files_value_does_not_traceback(self):
        # A hand-mangled stamp whose `files` is valid JSON but not an object used
        # to raise AttributeError from .items() mid-run.
        stamp = self._stamp()
        stamp['files'] = 'not-an-object'
        _write(self.archive / '.plaintext-version', json.dumps(stamp))
        with contextlib.redirect_stdout(io.StringIO()):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertIn(rc.exit_code, (EXIT_CLEAN, EXIT_WARNINGS))
        self.assertIsInstance(self._stamp()['files'], dict)

    def test_manifest_entry_with_a_null_field_refuses_plainly(self):
        # `path` alone is not the whole contract: repo_root / None is a
        # TypeError traceback mid-preflight rather than a refusal. An explicit
        # null is the case that matters - .get(k, fallback) returns None when the
        # key is THERE holding a null, so "absent" and "null" are not the same.
        pristine = (self.repo / 'manifest.json').read_text(encoding='utf-8')
        for field in ('src', 'category', 'sha256'):
            with self.subTest(field=field):
                _write(self.repo / 'manifest.json', pristine)
                manifest = json.loads(pristine)
                manifest['files'][0][field] = None
                _write(self.repo / 'manifest.json', json.dumps(manifest))
                with self.assertRaises(scaffold.ScaffoldError) as caught:
                    scaffold.load_manifest(self.repo)
                self.assertIn(field, str(caught.exception))

    def test_noop_when_current(self):
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_stock_change_overwrites_silently(self):
        # Upstream improved atool.py; the archive's copy is still pristine.
        _write(self.repo / 'tools' / 'atool.py', 'print("a tool v2")\n')
        scaffold._write_manifest(self.repo)
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertEqual((self.archive / '.fha' / 'tools' /'atool.py').read_text(encoding='utf-8'),
                         'print("a tool v2")\n')
        self.assertFalse((self.archive / '.plaintext-backup').exists())
        # stamp now records the new checksum
        self.assertEqual(self._stamp()['files']['.fha/tools/atool.py'],
                         scaffold._sha256_file(self.repo / 'tools' / 'atool.py'))

    def test_customized_file_is_backed_up_then_updated(self):
        # Archive owner edited their atool.py; upstream also moved on.
        _write(self.archive / '.fha' / 'tools' /'atool.py', 'print("MY EDIT")\n')
        _write(self.repo / 'tools' / 'atool.py', 'print("a tool v2")\n')
        scaffold._write_manifest(self.repo)
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        # live file is the new stock
        self.assertEqual((self.archive / '.fha' / 'tools' /'atool.py').read_text(encoding='utf-8'),
                         'print("a tool v2")\n')
        # the edit survives in the backup
        backups = list((self.archive / '.plaintext-backup').rglob('atool.py'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding='utf-8'), 'print("MY EDIT")\n')

    def test_skeleton_files_are_never_touched(self):
        # The critical safety property: a user's fha.yaml/places.yaml is data, not
        # operating layer - update-tools must leave it exactly as-is, even if
        # upstream's template changed.
        _write(self.archive / 'fha.yaml', 'roots:\n  photos: D:/MyPhotos\n')
        _write(self.archive / 'places' / 'places.yaml', '- id: L-abc\n  name: MyTown\n')
        _write(self.repo / 'archive-template' / 'fha.yaml', 'roots:\n  photos: changed\n')
        scaffold._write_manifest(self.repo)
        scaffold.run_update_tools(self.archive, self.repo)
        self.assertIn('MyPhotos', (self.archive / 'fha.yaml').read_text(encoding='utf-8'))
        self.assertIn('MyTown', (self.archive / 'places' / 'places.yaml').read_text(encoding='utf-8'))
        # never even backed up
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_a_newer_starter_welcome_leaves_his_home_page_words_alone(self):
        # `notes/home.md` is what his readers see first. A newer starter text
        # upstream must not replace it, not even when his file is still the old
        # starter, word for word.
        home = self.archive / 'notes' / 'home.md'
        for words in ('This archive holds the family\'s people.\n\nStart below.\n',
                      'We are the Hartleys of Fairview.\n'):
            _write(home, words)
            _write(self.repo / 'archive-template' / 'notes' / 'home.md', 'A new starter.\n')
            scaffold._write_manifest(self.repo)
            scaffold.run_update_tools(self.archive, self.repo)
            self.assertEqual(home.read_text(encoding='utf-8'), words)

    def test_the_starter_welcome_is_one_paragraph_with_no_heading(self):
        # The home page already has its title; a heading here makes two.
        words = (Path(__file__).resolve().parents[1] / 'archive-template' / 'notes'
                 / 'home.md').read_text(encoding='utf-8').strip()
        self.assertTrue(words)
        self.assertNotIn('\n', words)
        self.assertFalse(words.startswith('#'))

    def test_dry_run_does_not_say_a_folder_getting_new_files_will_be_removed(self):
        # The preview told him the fonts folder would be removed as "now
        # empty" when the update was retiring the old fonts AND adding the new
        # ones to that same folder. The real run kept the new fonts; only the
        # preview was wrong, and it read as if his site would lose its fonts.
        old = self.archive / '.fha' / 'tools' / 'fonts' / 'old.woff2'
        _write(old, 'old font')
        stamp = self._stamp()
        stamp['files']['.fha/tools/fonts/old.woff2'] = 'deadbeef'
        _write(self.archive / '.plaintext-version', json.dumps(stamp))
        _write(self.repo / 'tools' / 'fonts' / 'new.woff2', 'new font')
        scaffold._write_manifest(self.repo)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            scaffold.run_update_tools(self.archive, self.repo, dry_run=True)
        self.assertNotIn('would remove the now-empty folder .fha/tools/fonts/', out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_update_tools(self.archive, self.repo)
        self.assertTrue((self.archive / '.fha' / 'tools' / 'fonts' / 'new.woff2').is_file())
        self.assertFalse(old.exists())

    def test_dry_run_still_names_a_folder_left_truly_empty(self):
        old = self.archive / '.fha' / 'tools' / 'fonts' / 'old.woff2'
        _write(old, 'old font')
        stamp = self._stamp()
        stamp['files']['.fha/tools/fonts/old.woff2'] = 'deadbeef'
        _write(self.archive / '.plaintext-version', json.dumps(stamp))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            scaffold.run_update_tools(self.archive, self.repo, dry_run=True)
        self.assertIn('would remove the now-empty folder .fha/tools/fonts/', out.getvalue())

    def test_retired_file_moved_to_backup(self):
        # Inject a recorded tool that the manifest no longer lists.
        retired = self.archive / '.fha' / 'tools' /'oldtool.py'
        _write(retired, 'print("old")\n')
        stamp = self._stamp()
        stamp['files']['.fha/tools/oldtool.py'] = 'deadbeef'
        _write(self.archive / '.plaintext-version', json.dumps(stamp))
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse(retired.exists())
        moved = list((self.archive / '.plaintext-backup').rglob('oldtool.py'))
        self.assertEqual(len(moved), 1)
        # and it's dropped from the refreshed stamp
        self.assertNotIn('.fha/tools/oldtool.py', self._stamp()['files'])

    def _retire_a_playbook(self):
        """The archive has a playbook folder the next version folds into another."""
        old = self.repo / '.claude' / 'skills' / 'old-letter'
        _write(old / 'SKILL.md', '# old letter\n')
        _write(old / 'scripts' / 'helper.py', 'print("old")\n')
        _write(self.repo / '.claude' / 'skills' / 'keeper' / 'SKILL.md', '# keeper\n')
        scaffold._write_manifest(self.repo)
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_update_tools(self.archive, self.repo)
        shutil.rmtree(old)
        _write(self.repo / '.claude' / 'skills' / 'keeper' / 'letter.md', '# letter\n')
        scaffold._write_manifest(self.repo)

    def test_a_retired_playbook_folder_goes_from_both_assistants(self):
        self._retire_a_playbook()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        for home in ('.claude', '.agents'):
            with self.subTest(home=home):
                skills = self.archive / home / 'skills'
                self.assertFalse((skills / 'old-letter').exists())
                self.assertTrue((skills / 'keeper' / 'letter.md').is_file())
        self.assertEqual(len(list((self.archive / '.plaintext-backup').rglob('helper.py'))), 2)
        self.assertNotIn('changes of your own', out.getvalue())

    def test_a_retired_playbook_he_changed_is_kept_and_he_is_told(self):
        self._retire_a_playbook()
        mine = self.archive / '.claude' / 'skills' / 'old-letter' / 'SKILL.md'
        _write(mine, '# old letter\nAlways sign it with my full name.\n')
        for dry_run in (True, False):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                scaffold.run_update_tools(self.archive, self.repo, dry_run=dry_run)
            told = [ln for ln in out.getvalue().splitlines() if 'changes of your own' in ln]
            self.assertEqual(len(told), 1, out.getvalue())
            self.assertIn('.claude/skills/old-letter/SKILL.md', told[0])
        self.assertFalse(mine.exists())
        kept = [p.read_text(encoding='utf-8')
                for p in (self.archive / '.plaintext-backup').rglob('SKILL.md')]
        self.assertIn('# old letter\nAlways sign it with my full name.\n', kept)

    def test_a_file_he_added_to_a_retired_playbook_is_not_touched(self):
        self._retire_a_playbook()
        note = self.archive / '.claude' / 'skills' / 'old-letter' / 'my-addresses.md'
        _write(note, 'the county office\n')
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(note.read_text(encoding='utf-8'), 'the county office\n')
        self.assertEqual([p.name for p in note.parent.iterdir()], ['my-addresses.md'])

    def test_added_file_copied_in(self):
        _write(self.repo / 'tools' / 'newtool.py', 'print("new")\n')
        scaffold._write_manifest(self.repo)
        scaffold.run_update_tools(self.archive, self.repo)
        self.assertTrue((self.archive / '.fha' / 'tools' /'newtool.py').is_file())
        self.assertIn('.fha/tools/newtool.py', self._stamp()['files'])

    def test_dry_run_writes_nothing(self):
        _write(self.archive / '.fha' / 'tools' /'atool.py', 'print("MY EDIT")\n')
        _write(self.repo / 'tools' / 'atool.py', 'print("v2")\n')
        scaffold._write_manifest(self.repo)
        rc = scaffold.run_update_tools(self.archive, self.repo, dry_run=True)
        self.assertEqual(rc, EXIT_CLEAN)
        # the customized file is left exactly as the user had it; no backup made
        self.assertEqual((self.archive / '.fha' / 'tools' /'atool.py').read_text(encoding='utf-8'),
                         'print("MY EDIT")\n')
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_broken_clone_refused_before_any_mutation(self):
        # A file the manifest lists but the clone no longer ships must abort the
        # update before anything is copied or backed up.
        _write(self.archive / '.fha' / 'tools' /'atool.py', 'print("MY EDIT")\n')  # would be customized
        _write(self.repo / 'tools' / 'newtool.py', 'print("new")\n')
        scaffold._write_manifest(self.repo)            # manifest now lists newtool.py
        (self.repo / 'tools' / 'newtool.py').unlink()  # ...then the source vanishes
        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_update_tools(self.archive, self.repo)
        self.assertIn('missing', str(ctx.exception).lower())
        # the customized file was NOT moved to backup
        self.assertFalse((self.archive / '.plaintext-backup').exists())
        self.assertEqual((self.archive / '.fha' / 'tools' /'atool.py').read_text(encoding='utf-8'),
                         'print("MY EDIT")\n')

    def test_partial_failure_does_not_claim_success(self):
        # A per-file failure must not produce a success message or inflate the
        # summary counts (the output stays honest), and must surface the failure.
        _write(self.archive / '.fha' / 'tools' /'atool.py', 'print("MY EDIT")\n')  # customized
        _write(self.repo / 'tools' / 'atool.py', 'print("v2")\n')
        scaffold._write_manifest(self.repo)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch('scaffold.shutil.move', side_effect=OSError('locked')):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_WARNINGS)
        self.assertNotIn('has been backed up', out.getvalue())          # no false success
        self.assertIn('Done: 0 added, 0 updated, 0 backed up', out.getvalue())  # honest counts
        self.assertIn('could not be updated', err.getvalue())           # failure surfaced
        # the edit is intact (the move failed before touching it); nothing backed up
        self.assertEqual((self.archive / '.fha' / 'tools' /'atool.py').read_text(encoding='utf-8'),
                         'print("MY EDIT")\n')
        self.assertEqual(list((self.archive / '.plaintext-backup').rglob('atool.py')), [])

    def test_failed_update_keeps_edit_safe_on_retry(self):
        # Regression: a failed customized-file update must NOT record the edited
        # bytes as the installed baseline. If it did, the retry would see
        # disk == recorded, classify the file as pristine stock, and silently
        # overwrite the human's edit with no backup (data loss).
        _write(self.archive / '.fha' / 'tools' /'atool.py', 'print("MY EDIT")\n')
        _write(self.repo / 'tools' / 'atool.py', 'print("v2")\n')
        scaffold._write_manifest(self.repo)
        # Run 1: move fails.
        with mock.patch('scaffold.shutil.move', side_effect=OSError('locked')):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(scaffold.run_update_tools(self.archive, self.repo), EXIT_WARNINGS)
        self.assertEqual((self.archive / '.fha' / 'tools' /'atool.py').read_text(encoding='utf-8'),
                         'print("MY EDIT")\n')
        # Run 2: move works. The edit must be BACKED UP, not silently overwritten.
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(scaffold.run_update_tools(self.archive, self.repo), EXIT_CLEAN)
        self.assertEqual((self.archive / '.fha' / 'tools' /'atool.py').read_text(encoding='utf-8'),
                         'print("v2")\n')
        backups = list((self.archive / '.plaintext-backup').rglob('atool.py'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding='utf-8'), 'print("MY EDIT")\n')

    def test_failed_retired_move_is_retried_next_run(self):
        # A retired file whose move fails must stay recorded so the next run
        # re-detects and retries it (a successful move drops it from the stamp).
        retired = self.archive / '.fha' / 'tools' /'oldtool.py'
        _write(retired, 'print("old")\n')
        stamp = json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))
        stamp['files']['.fha/tools/oldtool.py'] = 'deadbeef'
        _write(self.archive / '.plaintext-version', json.dumps(stamp))
        with mock.patch('scaffold.shutil.move', side_effect=OSError('locked')):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(scaffold.run_update_tools(self.archive, self.repo), EXIT_WARNINGS)
        self.assertTrue(retired.exists())  # move failed, file still there
        # still recorded → still detectable as retired
        new_stamp = json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))
        self.assertIn('.fha/tools/oldtool.py', new_stamp['files'])
        # retry succeeds and moves it to backup
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(scaffold.run_update_tools(self.archive, self.repo), EXIT_CLEAN)
        self.assertFalse(retired.exists())
        self.assertEqual(len(list((self.archive / '.plaintext-backup').rglob('oldtool.py'))), 1)

    def test_no_version_stamp_treats_existing_as_customized(self):
        # An archive whose tools were hand-copied (no install) still must not lose
        # a hand-edit on update.
        (self.archive / '.plaintext-version').unlink()
        _write(self.archive / '.fha' / 'tools' /'atool.py', 'print("HAND EDIT")\n')
        scaffold.run_update_tools(self.archive, self.repo)
        backups = list((self.archive / '.plaintext-backup').rglob('atool.py'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding='utf-8'), 'print("HAND EDIT")\n')


class UpdateToolsNewPagesTest(unittest.TestCase):
    """`fha update-tools` names each optional site page an update brings in
    and says whether it is on in this archive (TOOLING §13c)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')
        for name in ('_lib.py', 'site_optional.py'):
            shutil.copy(ROOT / 'tools' / name, self.repo / 'tools' / name)
        scaffold._write_manifest(self.repo)
        self.archive = self.tmp / 'archive'
        with contextlib.redirect_stdout(io.StringIO()):
            scaffold.run_install(self.archive, self.repo)

    def tearDown(self):
        self._tmp.cleanup()

    def _ship(self, *names):
        for name in names:
            _write(self.repo / 'tools' / 'templates' / name, '<p>page</p>\n')
        scaffold._write_manifest(self.repo)

    def _site(self, text):
        with open(self.archive / 'fha.yaml', 'a', encoding='utf-8') as f:
            f.write('site:\n' + text)

    def _update(self, dry_run=False):
        out = io.StringIO()
        args = argparse.Namespace(repo=str(self.repo), root=str(self.archive),
                                  dry_run=dry_run, verbose=False)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = scaffold._cmd_update_tools(args)
        self.assertEqual(code, EXIT_CLEAN)
        return out.getvalue()

    def _named(self, out):
        return [line for line in out.splitlines() if 'optional page' in line]

    def test_a_new_page_that_is_off_is_named_once_after_the_report(self):
        self._ship('statistics.html')
        out = self._update()
        self.assertEqual(self._named(out), [
            'New optional page: Family statistics. It is off in this archive. Turn it on '
            'with `fha site set statistics true`, then run `fha index` and `fha site`.'])
        self.assertLess(out.index('Done: '), out.index('New optional page'))
        # The helper only reads: not even bytecode lands beside the tools.
        self.assertEqual(list((self.archive / '.fha').rglob('*.pyc')), [])
        # The next update brings nothing new, so it says nothing.
        self.assertEqual(self._named(self._update()), [])

    def test_a_new_page_that_is_already_on(self):
        self._site('  calendar: yes\n')
        self._ship('calendar.html')
        self.assertEqual(self._named(self._update()), [
            'New optional page: Family calendar. It is on in this archive and will be '
            'built the next time you run `fha site`.'])

    def test_the_family_map_has_no_switch(self):
        self._ship('map.html')
        self.assertEqual(self._named(self._update()), [
            'New optional page: Family map. It is built once an accepted fact is at a '
            'place with a map position.'])

    def test_dry_run_says_would_and_writes_nothing(self):
        self._site('  whats_new: true\n')
        self._ship('map.html', 'statistics.html', 'whats-new.html')
        out = self._update(dry_run=True)
        self.assertEqual(self._named(out), [
            'Would add a new optional page: Family map. It would be built once an accepted '
            'fact is at a place with a map position.',
            'Would add a new optional page: Family statistics. It would be off in this '
            'archive. After the update, turn it on with `fha site set statistics true`, '
            'then run `fha index` and `fha site`.',
            "Would add a new optional page: What's new. It would be on in this archive and "
            'would be built the next time you run `fha site`.'])
        self.assertLess(out.index('Nothing was written'), out.index('optional page'))
        self.assertFalse((self.archive / '.fha' / 'tools' / 'templates').exists())
        self.assertEqual(list(self.repo.rglob('__pycache__/*lib*')), [])

    def test_a_page_template_put_back_is_not_called_new(self):
        self._ship('statistics.html')
        self._update()
        (self.archive / '.fha' / 'tools' / 'templates' / 'statistics.html').unlink()
        out = self._update()
        self.assertIn('Added .fha/tools/templates/statistics.html', out)
        self.assertEqual(self._named(out), [])

    def test_an_update_with_no_optional_page_says_nothing(self):
        self._ship('person.html')
        self.assertEqual(self._named(self._update()), [])

    def test_a_missing_or_failing_helper_does_not_fail_the_update(self):
        self._ship('statistics.html')
        helper = self.repo / 'tools' / 'site_optional.py'
        for text in ('raise SystemExit("broken")\n', 'print("half"); raise ValueError\n', None):
            with self.subTest(helper=text):
                if text is None:
                    helper.unlink()
                else:
                    _write(helper, text)
                scaffold._write_manifest(self.repo)
                for dry_run in (True, False):
                    out = self._update(dry_run=dry_run)
                    self.assertEqual(self._named(out), [])
                    self.assertNotIn('half', out)
                template = self.archive / '.fha' / 'tools' / 'templates' / 'statistics.html'
                self.assertTrue(template.is_file())
                # Deliver it as new again for the next case.
                template.unlink()
                stamp_path = self.archive / '.plaintext-version'
                stamp = json.loads(stamp_path.read_text(encoding='utf-8'))
                del stamp['files']['.fha/tools/templates/statistics.html']
                _write(stamp_path, json.dumps(stamp))

    def test_every_optional_page_is_known_by_its_template(self):
        import site_optional
        for page in site_optional.PAGES:
            self.assertTrue((ROOT / 'tools' / 'templates' / page.file).is_file(), page.file)

    def test_on_and_off_are_read_as_the_site_build_reads_them(self):
        import site_optional
        spec = importlib.util.spec_from_file_location('fha_site_new_pages_tests',
                                                      ROOT / 'tools' / 'site.py')
        site = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = site
        spec.loader.exec_module(site)
        for raw in (True, False, None, 'yes', ' On ', 'TRUE', 'no', '', 1, 'maybe'):
            with self.subTest(raw=raw):
                self.assertEqual(site_optional.is_on(raw), site._site_switch({'k': raw}, 'k')[0])


class ExternalRootScaffoldingTest(unittest.TestCase):
    """`roots:` pointing documents/photos/inbox OUTSIDE the archive must never
    leave a purposeless empty placeholder folder behind - at install time, or
    lingering from before a later `fha update-tools` (#124). A genealogist who
    keeps documents/photos on an external drive should never see an empty
    documents/ or photos/ folder inside the archive with nothing in it and no
    explanation for why it's there.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        # A real folder outside both repo/ and archive/ - genuinely external.
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)
        (self.external / 'pix').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _stamp(self):
        return json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))

    # ── (a) fresh install, multiple aliases external ────────────────────────

    def test_fresh_install_skips_every_configured_external_placeholder(self):
        docs_ext = (self.external / 'docs').as_posix()
        pix_ext = (self.external / 'pix').as_posix()
        _write(self.repo / 'archive-template' / 'fha.yaml',
               f'roots:\n  documents: {docs_ext}\n  photos: {pix_ext}\n')
        scaffold._write_manifest(self.repo)
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'documents').exists())
        self.assertFalse((self.archive / 'photos').exists())
        # inbox was left at its internal default - scaffolded as normal.
        self.assertTrue((self.archive / 'inbox' / '.gitkeep').is_file())
        stamp = self._stamp()
        self.assertNotIn('documents/.gitkeep', stamp['files'])
        self.assertNotIn('photos/.gitkeep', stamp['files'])
        self.assertIn('inbox/.gitkeep', stamp['files'])

    # ── (b) fresh install, only one alias external ──────────────────────────

    def test_fresh_install_skips_only_the_external_alias(self):
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.repo / 'archive-template' / 'fha.yaml',
               f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'documents').exists())
        self.assertTrue((self.archive / 'photos' / '.gitkeep').is_file())

    def test_install_dry_run_previews_the_skip(self):
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.repo / 'archive-template' / 'fha.yaml',
               f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_install(self.archive, self.repo, dry_run=True)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse(self.archive.exists())  # dry run writes nothing
        self.assertIn('documents', out.getvalue())

    # ── (c) already-installed empty placeholder is pruned once external ─────

    def test_update_prunes_an_already_empty_placeholder_once_external(self):
        scaffold.run_install(self.archive, self.repo)  # everything internal
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'documents').exists())
        self.assertTrue((self.archive / 'photos').exists())  # still internal, untouched
        self.assertNotIn('documents/.gitkeep', self._stamp()['files'])
        # never backed up - a prune is not a customization
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_update_prunes_inbox_despite_its_non_dotfile_template_seed(self):
        # inbox/ ships _TEMPLATE.notes.md alongside .gitkeep - no leading dot,
        # but still the install's own seed, not the human's. The prune must
        # recognize it as litter by NAME, not assume "no dot = real content".
        scaffold.run_install(self.archive, self.repo)
        self.assertTrue((self.archive / 'inbox' / '_TEMPLATE.notes.md').is_file())
        (self.external / 'inbox_ext').mkdir()
        inbox_ext = (self.external / 'inbox_ext').as_posix()
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: documents\n  photos: photos\n  inbox: {inbox_ext}\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'inbox').exists())
        self.assertNotIn('inbox/.gitkeep', self._stamp()['files'])
        self.assertNotIn('inbox/_TEMPLATE.notes.md', self._stamp()['files'])

    def test_inbox_with_real_content_alongside_its_template_seed_is_kept(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'inbox' / 'grandmas-letter.jpg', 'not really a jpeg')
        (self.external / 'inbox_ext').mkdir()
        inbox_ext = (self.external / 'inbox_ext').as_posix()
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: documents\n  photos: photos\n  inbox: {inbox_ext}\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'inbox' / 'grandmas-letter.jpg').is_file())
        self.assertTrue((self.archive / 'inbox' / '_TEMPLATE.notes.md').is_file())
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_update_dry_run_previews_the_prune_without_touching_disk(self):
        scaffold.run_install(self.archive, self.repo)
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo, dry_run=True)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())  # untouched
        self.assertIn('would remove the now-purposeless documents/', out.getvalue())

    def test_reverting_to_internal_recreates_the_placeholder(self):
        scaffold.run_install(self.archive, self.repo)
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        scaffold.run_update_tools(self.archive, self.repo)
        self.assertFalse((self.archive / 'documents').exists())
        _write(self.archive / 'fha.yaml', 'roots:\n  documents: documents\n  photos: photos\n')
        scaffold.run_update_tools(self.archive, self.repo)
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())

    def test_still_external_placeholder_is_not_recreated_on_repeat_updates(self):
        scaffold.run_install(self.archive, self.repo)
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        scaffold.run_update_tools(self.archive, self.repo)  # prunes it
        self.assertFalse((self.archive / 'documents').exists())
        scaffold.run_update_tools(self.archive, self.repo)  # must NOT bring it back
        self.assertFalse((self.archive / 'documents').exists())

    # ── (d) a placeholder with real, unexpected content is left alone ───────

    def test_placeholder_with_real_content_is_left_completely_alone(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'documents' / 'grandpas_notes.txt', 'do not lose this')
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertEqual(
            (self.archive / 'documents' / 'grandpas_notes.txt').read_text(encoding='utf-8'),
            'do not lose this')
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())
        self.assertFalse((self.archive / '.plaintext-backup').exists())
        self.assertNotIn('now-purposeless', out.getvalue())

    # ── design question 1: a rename that stays inside the archive ───────────

    def test_internal_rename_is_not_treated_as_external(self):
        # documents: archive-docs is a RENAME, still inside the archive - the
        # internal-folder concept still applies (TOOLING §13c), but under the
        # RENAMED name: the placeholder belongs at archive-docs/, not at the
        # literal documents/ nothing ever points at (#124 review - the PR's
        # own test used to codify the opposite, wrong, behavior).
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())
        self.assertFalse((self.archive / 'documents').exists())
        self.assertIn('archive-docs/.gitkeep', self._stamp()['files'])
        self.assertNotIn('documents/.gitkeep', self._stamp()['files'])

    def test_internal_rename_placeholder_survives_repeat_updates(self):
        # The renamed placeholder must not flip-flop: update-tools must never
        # recreate the literal documents/ folder alongside (or instead of)
        # archive-docs/, on the first update OR the fifth (#124 review - the
        # stamp-carry-over path needs the same rename map install used).
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        for _ in range(3):
            rc = scaffold.run_update_tools(self.archive, self.repo)
            self.assertEqual(rc, EXIT_CLEAN)
            self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())
            self.assertFalse((self.archive / 'documents').exists())
            self.assertIn('archive-docs/.gitkeep', self._stamp()['files'])
            self.assertNotIn('documents/.gitkeep', self._stamp()['files'])

    def test_renaming_further_after_install_relocates_the_placeholder(self):
        # Installed with the default documents/, then the owner renames it to
        # archive-docs INSIDE fha.yaml (still internal) before ever running
        # update-tools - the never-delivered-seed path must recognize the
        # renamed destination as where delivery is still owed, and NOT keep
        # offering (or requiring) it at the old literal name.
        scaffold.run_install(self.archive, self.repo)  # documents/.gitkeep
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())

    def test_unsafe_rename_value_falls_back_to_the_literal_alias(self):
        # sub/../archive-docs resolves to the SAME internal folder as
        # archive-docs (so it is not external), but its `..` segment fails
        # `_contained_relative` - the same guard the manifest's own paths are
        # checked against - so it is not guessed at: the literal documents/
        # placeholder is the safe fallback rather than writing a skeleton file
        # under a name this walk cannot vouch for.
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: sub/../archive-docs\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())

    # ── (e) a normal, fully-internal archive is unaffected ──────────────────

    def test_fully_internal_archive_is_completely_unaffected(self):
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        for alias in ('documents', 'photos', 'inbox'):
            self.assertTrue((self.archive / alias / '.gitkeep').is_file())
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        for alias in ('documents', 'photos', 'inbox'):
            self.assertTrue((self.archive / alias / '.gitkeep').is_file())
        self.assertFalse((self.archive / '.plaintext-backup').exists())


class ExternalRootPruneSafetyTest(unittest.TestCase):
    """The #124 prune must never destroy a human's real data (PR #189 review).

    The prune's whole premise is "this folder holds nothing but scaffold
    litter" - a name-only check (a leading dot, or a filename that matches a
    known seed) cannot actually prove that: a human can edit a shipped seed IN
    PLACE (same name, her own words inside it), and a hidden subfolder can hold
    real files the old check never looked inside. Both must survive a prune
    that only ever fires on genuinely, recursively, byte-for-byte empty
    litter.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)
        (self.external / 'inbox_ext').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _point_documents_external(self):
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {docs_ext}\n  photos: photos\n')

    def test_edited_seed_file_survives_prune(self):
        # A genealogist added her own notes to inbox/_TEMPLATE.notes.md,
        # keeping the shipped filename - the old name-only check could not
        # tell that apart from the pristine seed and would rmtree the whole
        # folder, destroying her edit. The sha256 check must catch this.
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'inbox' / '_TEMPLATE.notes.md',
               '# staging notes\n\nCall Aunt Carol about the 1952 photo box.\n')
        inbox_ext = (self.external / 'inbox_ext').as_posix()
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: documents\n  photos: photos\n  inbox: {inbox_ext}\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'inbox').exists())
        self.assertEqual(
            (self.archive / 'inbox' / '_TEMPLATE.notes.md').read_text(encoding='utf-8'),
            '# staging notes\n\nCall Aunt Carol about the 1952 photo box.\n')
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_edited_dotfile_seed_survives_prune(self):
        # The old check treated EVERY dotfile as automatically disposable,
        # regardless of content - a human-edited .gitkeep (however unlikely a
        # place to write real notes) must now be caught by the same
        # byte-identity rule as any other seed.
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'documents' / '.gitkeep', 'not actually empty\n')
        self._point_documents_external()
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents').exists())
        self.assertEqual(
            (self.archive / 'documents' / '.gitkeep').read_text(encoding='utf-8'),
            'not actually empty\n')
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_hidden_directory_with_real_content_survives_prune(self):
        # The old check only inspected the alias folder's own top-level
        # entries - a hidden subfolder's contents were invisible to it, so
        # real files nested inside a dotted directory were swept away by the
        # same rmtree that removed genuine litter. Must now be caught by
        # recursing into every directory, hidden or not.
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'documents' / '.private' / 'grandmas-will.txt',
               'irreplaceable')
        self._point_documents_external()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents').exists())
        self.assertEqual(
            (self.archive / 'documents' / '.private' / 'grandmas-will.txt').read_text(
                encoding='utf-8'),
            'irreplaceable')
        self.assertFalse((self.archive / '.plaintext-backup').exists())
        self.assertNotIn('now-purposeless', out.getvalue())

    def test_hidden_empty_directory_does_not_block_prune(self):
        # The safety fix must not become OVER-cautious: a hidden directory
        # that is itself genuinely (recursively) empty holds nothing to
        # protect, and must not be enough on its own to keep the whole
        # placeholder around forever.
        scaffold.run_install(self.archive, self.repo)
        (self.archive / 'documents' / '.empty').mkdir()
        self._point_documents_external()
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'documents').exists())

    def test_nested_real_file_several_levels_deep_survives_prune(self):
        # Depth beyond one hidden layer must still be walked - a real file
        # two directories down is exactly as protected as one at the top.
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'documents' / '.a' / 'b' / 'c' / 'deed.txt', 'real')
        self._point_documents_external()
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue(
            (self.archive / 'documents' / '.a' / 'b' / 'c' / 'deed.txt').is_file())


class ExternalRootYamlMissingTest(unittest.TestCase):
    """`install`/`update-tools` are deliberately usable before PyYAML is on the
    machine (PR #189 review, finding #2) - so the #124 external-root check
    must degrade to a clearly-reported gap, never a silent no-op that leaves a
    genealogist's real `roots:` unrecognized with no explanation.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_update_without_pyyaml_warns_and_skips_the_check(self):
        scaffold.run_install(self.archive, self.repo)  # everything internal
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        import _lib
        buf = io.StringIO()
        with mock.patch.object(_lib, 'yaml', None):
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = scaffold.run_update_tools(self.archive, self.repo)
        # The primary job (refreshing the operating layer) still ran fine, but
        # the #124 check could not, and that gap is reported, not swallowed.
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)
        self.assertIn('PyYAML', buf.getvalue())
        # Never silently treated as "nothing configured": the still-internal
        # placeholder folder is untouched either way.
        self.assertTrue((self.archive / 'documents').exists())

    def test_update_without_pyyaml_still_updates_the_operating_layer(self):
        # The bootstrap-usability promise: the REST of update-tools must not
        # be blocked by the #124 check being unavailable.
        scaffold.run_install(self.archive, self.repo)
        (self.repo / 'tools' / 'atool.py').write_text('print("a newer tool")\n',
                                                       encoding='utf-8')
        scaffold._write_manifest(self.repo)
        import _lib
        with mock.patch.object(_lib, 'yaml', None):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)  # the #124 gap alone
        self.assertEqual(
            (self.archive / '.fha' / 'tools' / 'atool.py').read_text(encoding='utf-8'),
            'print("a newer tool")\n')

    def test_install_without_pyyaml_advises_but_still_installs(self):
        import _lib
        buf = io.StringIO()
        with mock.patch.object(_lib, 'yaml', None):
            with contextlib.redirect_stdout(buf):
                rc = scaffold.run_install(self.archive, self.repo)
        # Matches the exiftool advisory precedent: install itself is the one
        # command that must keep working before its own dependencies are all
        # in place, so a missing PyYAML is a reported advisory, not a failure.
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertIn('PyYAML', buf.getvalue())
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())


class ExternalRootPruneFailureReportingTest(unittest.TestCase):
    """A prune (or the stamp write right after one) that fails must surface as
    a reported, non-clean run - never a silent no-op (PR #189 review, findings
    #4 and #5).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _point_documents_external(self):
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')

    def test_failed_removal_is_reported_not_swallowed(self):
        scaffold.run_install(self.archive, self.repo)
        self._point_documents_external()
        buf = io.StringIO()
        with mock.patch.object(scaffold.shutil, 'rmtree',
                               side_effect=OSError(13, 'Permission denied')):
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)
        self.assertIn('documents', buf.getvalue())
        # Eligible for removal but the removal itself failed - left in place,
        # not half-removed.
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())

    def test_stamp_write_failure_after_prune_restores_the_placeholder(self):
        scaffold.run_install(self.archive, self.repo)
        self._point_documents_external()
        buf = io.StringIO()
        with mock.patch.object(scaffold, '_write_version_stamp',
                               side_effect=OSError(28, 'No space left on device')):
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)
        # The prune succeeded but the stamp that was supposed to record its
        # removal did not write - disk must be put back in agreement with the
        # stamp that is ACTUALLY still on disk (the old one), not left with a
        # gone folder the old stamp still claims is there.
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())

    def test_recovers_cleanly_after_a_stamp_write_failure(self):
        # The real proof: after the transient failure above clears up, normal
        # operation resumes exactly as if the folder had never been pruned -
        # prune succeeds this time, and a later revert to internal recreates
        # the placeholder (the guarantee findings #5 exists to protect).
        scaffold.run_install(self.archive, self.repo)
        self._point_documents_external()
        with mock.patch.object(scaffold, '_write_version_stamp',
                               side_effect=OSError(28, 'No space left on device')):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                scaffold.run_update_tools(self.archive, self.repo)
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())
        with contextlib.redirect_stdout(io.StringIO()):
            rc = scaffold.run_update_tools(self.archive, self.repo)  # stamp write now succeeds
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'documents').exists())
        _write(self.archive / 'fha.yaml', 'roots:\n  documents: documents\n  photos: photos\n')
        with contextlib.redirect_stdout(io.StringIO()):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())


class PartialRmtreeFailureRestoresContentTest(unittest.TestCase):
    """`shutil.rmtree` deletes one entry at a time - a locked file (antivirus,
    a cloud-sync client, an open editor: all common on Windows specifically,
    this project's own maintainer OS) can make it fail PARTWAY through,
    after it has already deleted some of the placeholder folder's real
    content. The old code only recorded a warning and left the folder
    half-deleted - some content gone, the stamp still claiming the seed was
    delivered intact, recoverable by neither a retry nor pointing the root
    back. A partial failure must roll back to the pre-rmtree state instead
    (#124 review round 6, finding 3).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _point_documents_external(self):
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')

    def _partial_rmtree(self, path, *args, **kwargs):
        """Stand in for `shutil.rmtree`: delete one real entry, as a real
        rmtree walk would, then fail as though it hit a locked file next.
        """
        target = Path(path) / '.gitkeep'
        target.unlink()
        raise OSError(13, 'Permission denied')

    def test_partial_failure_restores_the_deleted_content(self):
        scaffold.run_install(self.archive, self.repo)
        original_bytes = (self.archive / 'documents' / '.gitkeep').read_bytes()
        self._point_documents_external()

        buf = io.StringIO()
        with mock.patch.object(scaffold.shutil, 'rmtree',
                               side_effect=self._partial_rmtree):
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)
        self.assertIn('documents', buf.getvalue())

        # The folder must not be left half-deleted: the file rmtree actually
        # removed before failing is put back, with the exact bytes it had.
        restored = self.archive / 'documents' / '.gitkeep'
        self.assertTrue(restored.is_file())
        self.assertEqual(restored.read_bytes(), original_bytes)

    def test_partial_failure_does_not_claim_success_in_the_stamp(self):
        # The failed alias must not silently vanish from the stamp's record
        # of what this archive still has - it was rolled back, not removed.
        scaffold.run_install(self.archive, self.repo)
        self._point_documents_external()
        with mock.patch.object(scaffold.shutil, 'rmtree',
                               side_effect=self._partial_rmtree):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                scaffold.run_update_tools(self.archive, self.repo)
        stamp = json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))
        self.assertIn('documents/.gitkeep', stamp['files'])

    def test_recovers_cleanly_once_the_lock_clears(self):
        # The real proof: once whatever was locking the file clears up, a
        # normal retry finds the (restored) placeholder exactly as it was
        # and prunes it cleanly - nothing was lost in between.
        scaffold.run_install(self.archive, self.repo)
        self._point_documents_external()
        with mock.patch.object(scaffold.shutil, 'rmtree',
                               side_effect=self._partial_rmtree):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                scaffold.run_update_tools(self.archive, self.repo)
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())
        with contextlib.redirect_stdout(io.StringIO()):
            rc = scaffold.run_update_tools(self.archive, self.repo)  # rmtree unmocked now
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'documents').exists())


class RestorePrunedPlaceholderUsesOldBytesTest(unittest.TestCase):
    """A stamp-write failure right after a prune must restore the exact bytes
    THIS RUN removed - not today's release, which can differ from what this
    archive actually received if a skeleton seed changed upstream since its
    last update (PR #189 round 4, finding 1).

    Restoring the wrong bytes is doubly bad: the (still unwritten) OLD stamp's
    checksum for this path describes the OLD bytes, so the next run's
    litter-check reads the restored-with-new-bytes file as human-edited and
    leaves the now-purposeless folder in place forever - and it silently
    updates content this project's install-once contract promises never
    changes on its own.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_restore_uses_the_bytes_this_run_removed_not_todays_repo(self):
        scaffold.run_install(self.archive, self.repo)
        original_bytes = (self.archive / 'documents' / '.gitkeep').read_bytes()

        # The seed changes upstream after this archive was installed - a
        # later release ships different content for documents/.gitkeep than
        # what this archive actually received.
        _write(self.repo / 'archive-template' / 'documents' / '.gitkeep',
               'a newer release seed\n')
        scaffold._write_manifest(self.repo)
        self.assertNotEqual(
            (self.repo / 'archive-template' / 'documents' / '.gitkeep').read_bytes(),
            original_bytes)

        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        with mock.patch.object(scaffold, '_write_version_stamp',
                               side_effect=OSError(28, 'No space left on device')):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                scaffold.run_update_tools(self.archive, self.repo)

        restored = self.archive / 'documents' / '.gitkeep'
        self.assertTrue(restored.is_file())
        self.assertEqual(
            restored.read_bytes(), original_bytes,
            'the restore wrote the CURRENT repo bytes instead of the bytes '
            'this run actually removed')

    def test_a_restored_placeholder_still_reads_as_pristine_next_run(self):
        # The real proof this matters: with the OLD bytes back in place, the
        # recorded (still-old) stamp checksum agrees with disk again, so a
        # later revert-to-internal recreates the placeholder normally instead
        # of finding a "human-edited" file it refuses to touch.
        scaffold.run_install(self.archive, self.repo)
        _write(self.repo / 'archive-template' / 'documents' / '.gitkeep',
               'a newer release seed\n')
        scaffold._write_manifest(self.repo)
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        with mock.patch.object(scaffold, '_write_version_stamp',
                               side_effect=OSError(28, 'No space left on device')):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                scaffold.run_update_tools(self.archive, self.repo)
        # Stamp write now succeeds - the prune should complete cleanly, since
        # the restored file still matches what the (old, still-recorded)
        # stamp says was delivered.
        with contextlib.redirect_stdout(io.StringIO()):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'documents').exists())


class AbsoluteInternalRootRenameTest(unittest.TestCase):
    """A `roots:` value that is a VALID ABSOLUTE path resolving INSIDE the
    archive must land its placeholder at the folder it actually names, not at
    a bogus destination built by string-stripping the absolute value before
    ever checking whether it was absolute at all (PR #189 round 3, finding 1).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'

    def tearDown(self):
        self._tmp.cleanup()

    def _stamp(self):
        return json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))

    def test_absolute_internal_rename_lands_at_the_real_relative_folder(self):
        # An absolute path that happens to resolve INSIDE the archive
        # (external_asset_roots already classifies this as internal, not
        # external) - the placeholder belongs at the folder it actually
        # names, `archive-docs/`, resolved for real rather than guessed at by
        # stripping characters off the configured text.
        abs_target = (self.archive / 'archive-docs').as_posix()
        _write(self.repo / 'archive-template' / 'fha.yaml',
               f'roots:\n  documents: {abs_target}\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())
        self.assertFalse((self.archive / 'documents').exists())
        stamp_files = self._stamp()['files']
        self.assertIn('archive-docs/.gitkeep', stamp_files)
        self.assertNotIn('documents/.gitkeep', stamp_files)

    def test_absolute_internal_rename_survives_a_later_update(self):
        # The same map install used must still agree on update - a renamed
        # placeholder installed via an absolute value must not flip-flop or
        # duplicate on a later `fha update-tools`.
        abs_target = (self.archive / 'archive-docs').as_posix()
        _write(self.repo / 'archive-template' / 'fha.yaml',
               f'roots:\n  documents: {abs_target}\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {abs_target}\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())
        self.assertFalse((self.archive / 'documents').exists())

    def test_absolute_value_pointing_at_the_archive_root_itself_falls_back_safely(self):
        # An edge case the resolution can legitimately produce: an absolute
        # value that resolves to THE ARCHIVE ROOT ITSELF (a relative form of
        # ''), which _contained_relative correctly refuses (no empty
        # segment) - this must fall back to the literal placeholder rather
        # than raise or write somewhere unexpected.
        abs_target = self.archive.as_posix()
        _write(self.repo / 'archive-template' / 'fha.yaml',
               f'roots:\n  documents: {abs_target}\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())


class OrphanedInternalRenameFolderTest(unittest.TestCase):
    """An INTERNAL rename (`documents: archive-docs`) must not leave the OLD
    literal `documents/` folder sitting beside the renamed one - TOOLING §13c
    promises the placeholder lives ONLY at the renamed folder, and a folder
    left behind holding nothing but scaffold litter is exactly as purposeless
    as one whose alias went external (PR #189 round 3, finding 2).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'

    def tearDown(self):
        self._tmp.cleanup()

    def _stamp(self):
        return json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))

    def test_update_prunes_the_orphaned_literal_folder_after_a_rename(self):
        scaffold.run_install(self.archive, self.repo)  # documents/.gitkeep, plain internal
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())
        self.assertFalse((self.archive / 'documents').exists())
        self.assertNotIn('documents/.gitkeep', self._stamp()['files'])
        # a prune is not a customization
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_real_content_in_the_orphaned_folder_survives(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'documents' / 'grandpas_notes.txt', 'do not lose this')
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertEqual(
            (self.archive / 'documents' / 'grandpas_notes.txt').read_text(encoding='utf-8'),
            'do not lose this')
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())
        self.assertFalse((self.archive / '.plaintext-backup').exists())
        self.assertNotIn('now-orphaned', out.getvalue())

    def test_edited_seed_in_the_orphaned_folder_survives(self):
        # Same edited-in-place hazard the external-root prune already guards
        # against - a human's edit to the shipped seed, keeping its name,
        # must not be mistaken for litter just because the folder is the
        # ORPHANED one rather than the externalized one.
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'documents' / '.gitkeep', 'not actually empty\n')
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertEqual(
            (self.archive / 'documents' / '.gitkeep').read_text(encoding='utf-8'),
            'not actually empty\n')
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_dry_run_previews_the_orphan_prune_without_touching_disk(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo, dry_run=True)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())  # untouched
        self.assertIn('would remove the now-orphaned documents/', out.getvalue())

    def test_alias_still_at_its_literal_name_is_unaffected(self):
        # The base case: no rename at all, so there is nothing to orphan.
        scaffold.run_install(self.archive, self.repo)
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())
        self.assertFalse((self.archive / '.plaintext-backup').exists())


class PlaceholderPruneBaselineTest(unittest.TestCase):
    """The litter check must compare on-disk bytes against what THIS ARCHIVE
    actually received (its own `.plaintext-version` stamp), not blindly
    against today's manifest - the seed's shipped content can legitimately
    change upstream between an archive's install and a later run that prunes
    its placeholder (PR #189 round 3, finding 3).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _point_documents_external(self):
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {docs_ext}\n  photos: photos\n')

    def test_untouched_seed_still_prunes_after_the_upstream_seed_changes(self):
        scaffold.run_install(self.archive, self.repo)  # receives the ORIGINAL (empty) bytes
        original = (self.archive / 'documents' / '.gitkeep').read_text(encoding='utf-8')
        self.assertEqual(original, '')
        # A LATER release changes the seed's own content - legitimate upstream
        # churn that has nothing to do with what THIS archive actually got.
        _write(self.repo / 'archive-template' / 'documents' / '.gitkeep',
               '# updated placeholder note\n')
        scaffold._write_manifest(self.repo)
        self._point_documents_external()
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        # Untouched since install - comparing against the ARCHIVE's own
        # baseline (not today's manifest) recognizes it as litter and prunes
        # it, exactly as it would have before the upstream content changed.
        self.assertFalse((self.archive / 'documents').exists())

    def test_edit_that_happens_to_match_the_new_stock_bytes_still_survives(self):
        scaffold.run_install(self.archive, self.repo)
        new_stock_text = '# updated placeholder note\n'
        original = (self.archive / 'documents' / '.gitkeep').read_text(encoding='utf-8')
        self.assertNotEqual(original, new_stock_text)
        _write(self.repo / 'archive-template' / 'documents' / '.gitkeep', new_stock_text)
        scaffold._write_manifest(self.repo)
        # The "coincidence": a human's edit happens to land on the exact
        # bytes the NEW release would ship - it still differs from what THIS
        # archive actually received at install, so it must not be swept away
        # as "still pristine".
        _write(self.archive / 'documents' / '.gitkeep', new_stock_text)
        self._point_documents_external()
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents').exists())
        self.assertEqual(
            (self.archive / 'documents' / '.gitkeep').read_text(encoding='utf-8'),
            new_stock_text)
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_baseline_also_applies_to_the_orphaned_internal_rename_prune(self):
        # The same fix, exercised through _prune_orphaned_literal_root_folders
        # (finding 2) rather than the external-root prune - both share
        # _alias_seed_shas, so both must honor the archive's own baseline.
        scaffold.run_install(self.archive, self.repo)
        original = (self.archive / 'documents' / '.gitkeep').read_text(encoding='utf-8')
        self.assertEqual(original, '')
        _write(self.repo / 'archive-template' / 'documents' / '.gitkeep',
               '# updated placeholder note\n')
        scaffold._write_manifest(self.repo)
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'documents').exists())
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())


class RenameHistoryRetentionTest(unittest.TestCase):
    """A documents/photos/inbox alias renamed MORE THAN ONCE must not have its
    EARLIER rename target swept into `.plaintext-backup/` by the generic
    retired-file path, which never even compares bytes - only a
    litter-VERIFIED prune may remove a folder like this, and none of them
    ever considers a non-current, non-literal alias name (PR #189 round 3,
    finding 4).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'

    def tearDown(self):
        self._tmp.cleanup()

    def _stamp(self):
        return json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))

    def _install_with_first_inbox_rename(self):
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: documents\n  photos: photos\n  inbox: old-inbox\n')
        scaffold._write_manifest(self.repo)
        scaffold.run_install(self.archive, self.repo)
        self.assertTrue((self.archive / 'old-inbox' / '_TEMPLATE.notes.md').is_file())

    def test_earlier_rename_target_with_real_notes_survives_a_second_rename(self):
        self._install_with_first_inbox_rename()
        _write(self.archive / 'old-inbox' / '_TEMPLATE.notes.md',
               '# staging notes\n\nCall Aunt Carol about the 1952 photo box.\n')
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: documents\n  photos: photos\n  inbox: new-inbox\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        # The new location is delivered normally...
        self.assertTrue((self.archive / 'new-inbox' / '_TEMPLATE.notes.md').is_file())
        # ...and the earlier one, with the owner's real notes, is left
        # completely alone - never swept into .plaintext-backup/.
        self.assertEqual(
            (self.archive / 'old-inbox' / '_TEMPLATE.notes.md').read_text(encoding='utf-8'),
            '# staging notes\n\nCall Aunt Carol about the 1952 photo box.\n')
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_earlier_rename_target_with_only_litter_also_survives(self):
        # Even untouched litter at the earlier rename target must not be
        # silently swept by the unverified retired path - left alone is the
        # correct, safe outcome, matching the project's own "never destroy
        # without being sure" rule.
        self._install_with_first_inbox_rename()
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: documents\n  photos: photos\n  inbox: new-inbox\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'old-inbox' / '_TEMPLATE.notes.md').is_file())
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_new_location_is_recorded_and_the_old_key_drops_out(self):
        self._install_with_first_inbox_rename()
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: documents\n  photos: photos\n  inbox: new-inbox\n')
        scaffold.run_update_tools(self.archive, self.repo)
        stamp_files = self._stamp()['files']
        self.assertIn('new-inbox/_TEMPLATE.notes.md', stamp_files)
        self.assertIn('new-inbox/.gitkeep', stamp_files)
        self.assertNotIn('old-inbox/_TEMPLATE.notes.md', stamp_files)
        self.assertNotIn('old-inbox/.gitkeep', stamp_files)

    def test_operating_layer_retirement_is_unaffected(self):
        # The fix must not become so broad that it stops retiring genuinely
        # abandoned OPERATING files - only documents/photos/inbox-shaped
        # tails are protected.
        self._install_with_first_inbox_rename()
        (self.repo / 'tools' / 'atool.py').unlink()
        scaffold._write_manifest(self.repo)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / '.fha' / 'tools' / 'atool.py').exists())
        self.assertTrue((self.archive / '.plaintext-backup').exists())


class RootsConfigBrokenTest(unittest.TestCase):
    """A SYNTAX ERROR in fha.yaml - with PyYAML installed - must not be read
    as "nothing configured": that silently defaults to internal roots and can
    RECREATE an already-pruned external placeholder the moment an unrelated
    edit happens to break the file's YAML syntax (PR #189 round 3, finding 5).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _break_fha_yaml(self):
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: [unterminated\n  photos: photos\n')

    def test_broken_yaml_does_not_recreate_an_already_pruned_placeholder(self):
        scaffold.run_install(self.archive, self.repo)
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        scaffold.run_update_tools(self.archive, self.repo)  # prunes it
        self.assertFalse((self.archive / 'documents').exists())
        self._break_fha_yaml()  # an unrelated edit introduces a syntax error
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)
        self.assertIn('fha.yaml', buf.getvalue())
        self.assertFalse((self.archive / 'documents').exists())

    def test_broken_yaml_leaves_a_still_internal_placeholder_untouched(self):
        scaffold.run_install(self.archive, self.repo)
        self._break_fha_yaml()
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())

    def test_broken_yaml_still_updates_the_operating_layer(self):
        scaffold.run_install(self.archive, self.repo)
        self._break_fha_yaml()
        (self.repo / 'tools' / 'atool.py').write_text('print("a newer tool")\n',
                                                       encoding='utf-8')
        scaffold._write_manifest(self.repo)
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)  # the #124 gap alone
        self.assertEqual(
            (self.archive / '.fha' / 'tools' / 'atool.py').read_text(encoding='utf-8'),
            'print("a newer tool")\n')

    def test_broken_yaml_dry_run_previews_the_gap_without_writing(self):
        scaffold.run_install(self.archive, self.repo)
        self._break_fha_yaml()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo, dry_run=True)
        self.assertEqual(rc, EXIT_CLEAN)  # dry run always reports clean
        self.assertIn('fha.yaml', out.getvalue())
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())

    def test_broken_yaml_note_is_distinct_from_the_missing_pyyaml_note(self):
        scaffold.run_install(self.archive, self.repo)
        self._break_fha_yaml()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            scaffold.run_update_tools(self.archive, self.repo)
        self.assertNotIn('PyYAML is not installed', buf.getvalue())

    def test_valid_yaml_is_unaffected(self):
        # The strict read must not become stricter than the permissive one -
        # a perfectly ordinary fha.yaml still updates cleanly.
        scaffold.run_install(self.archive, self.repo)
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'documents').exists())


class RootsShapeInvalidTest(unittest.TestCase):
    """A `roots:` value that parses as valid YAML but is the WRONG SHAPE - a
    list instead of a mapping, or a mapping with a null value for one alias -
    must not read as "readable" either: both are plausible hand-edit mistakes
    (converting from a different format, a bad copy-paste), and both cause
    real damage if trusted (#124 review round 6, finding 4).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_list_shaped_roots_does_not_recreate_an_already_pruned_placeholder(self):
        # roots: [documents] parses cleanly as a YAML list. Without the shape
        # check, `external_asset_roots`/`_internal_root_renames` degrade a
        # non-dict `roots:` to "nothing configured" - which would silently
        # RECREATE a placeholder this archive owner deliberately pruned for
        # an external root, the moment she mis-edits fha.yaml this way.
        scaffold.run_install(self.archive, self.repo)
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        scaffold.run_update_tools(self.archive, self.repo)  # prunes it
        self.assertFalse((self.archive / 'documents').exists())

        _write(self.archive / 'fha.yaml', 'roots: [documents]\n')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)
        self.assertIn('roots', buf.getvalue())
        self.assertFalse((self.archive / 'documents').exists())

    def test_null_valued_alias_does_not_create_a_literal_none_folder(self):
        # roots: {documents: null} is a perfectly fine MAPPING - the
        # isinstance(roots, dict) guard alone lets it straight through - but
        # str(None) == 'None' downstream would otherwise remap the
        # placeholder onto a bogus literal `None/` folder.
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml', 'roots:\n  documents:\n  photos: photos\n')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)
        self.assertIn('roots', buf.getvalue())
        self.assertFalse((self.archive / 'None').exists())
        # The ordinary literal placeholder is left alone, not remapped away.
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())

    def test_wrong_shape_still_updates_the_operating_layer(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml', 'roots: [documents]\n')
        (self.repo / 'tools' / 'atool.py').write_text('print("a newer tool")\n',
                                                       encoding='utf-8')
        scaffold._write_manifest(self.repo)
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc.exit_code, EXIT_WARNINGS)  # the #124 gap alone
        self.assertEqual(
            (self.archive / '.fha' / 'tools' / 'atool.py').read_text(encoding='utf-8'),
            'print("a newer tool")\n')


class RemappedDestinationConflictTest(unittest.TestCase):
    """A syntactically valid but structurally CONFLICTING internal remap
    (`documents: fha.yaml/assets`, which would need `fha.yaml` to be both a
    directory and the real config file) must be refused before install writes
    anything at all - not discovered mid-loop with a half-installed archive
    and no stamp (PR #189 round 3, finding 6).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'

    def tearDown(self):
        self._tmp.cleanup()

    def _write_conflicting_config(self):
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: fha.yaml/assets\n  photos: photos\n')
        scaffold._write_manifest(self.repo)

    def test_conflicting_remap_is_refused_before_any_write(self):
        self._write_conflicting_config()
        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_install(self.archive, self.repo)
        self.assertIn('fha.yaml', str(ctx.exception))
        self.assertFalse((self.archive / '.plaintext-version').exists())
        self.assertFalse((self.archive / 'fha.yaml').is_dir())

    def test_conflicting_remap_is_refused_under_dry_run_too(self):
        self._write_conflicting_config()
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.run_install(self.archive, self.repo, dry_run=True)
        self.assertFalse(self.archive.exists())

    def test_non_conflicting_internal_rename_is_unaffected(self):
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())

    def test_ordinary_install_is_unaffected(self):
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'fha.yaml').is_file())


class RemappedDestinationAncestorFileTest(unittest.TestCase):
    """A remap whose path runs through something already SITTING in the
    archive as a plain file - not another manifest destination, which
    RemappedDestinationConflictTest above covers - must also be refused
    before install writes anything (PR #189 round 4, finding 2).

    `documents: occupied/assets` is syntactically fine and collides with no
    other manifest destination, so the round-3 finding-6 check lets it
    through; only a check against the REAL filesystem catches that `occupied`
    is already a plain file here, not a folder the documents seed can be
    created under.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'

    def tearDown(self):
        self._tmp.cleanup()

    def _write_rename_config(self):
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: occupied/assets\n  photos: photos\n')
        scaffold._write_manifest(self.repo)

    def test_ancestor_already_a_file_is_refused_before_any_write(self):
        self._write_rename_config()
        _write(self.archive / 'occupied', 'not a folder')
        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_install(self.archive, self.repo)
        self.assertIn('occupied', str(ctx.exception))
        # Nothing was written at all - not the stamp, and not any operating
        # file that sorts ahead of the remapped seed and would otherwise be
        # copied before the loop ever reaches it and fails its `mkdir`
        # (SPEC.md and .fha/ both sort before documents/.gitkeep).
        self.assertFalse((self.archive / '.plaintext-version').exists())
        self.assertFalse((self.archive / 'docs' / 'SPEC.md').exists())
        self.assertFalse((self.archive / '.fha').exists())
        # The pre-existing file itself is untouched.
        self.assertEqual((self.archive / 'occupied').read_text(encoding='utf-8'),
                          'not a folder')

    def test_ancestor_already_a_file_is_refused_under_dry_run_too(self):
        self._write_rename_config()
        _write(self.archive / 'occupied', 'not a folder')
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.run_install(self.archive, self.repo, dry_run=True)

    def test_non_colliding_rename_into_a_pre_existing_folder_is_unaffected(self):
        # The same rename is fine when `occupied` is already a FOLDER (or
        # does not exist yet) - only a plain file blocks it.
        self._write_rename_config()
        (self.archive / 'occupied').mkdir(parents=True)
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'occupied' / 'assets' / '.gitkeep').is_file())

    def test_ordinary_install_into_a_clean_archive_is_unaffected(self):
        self._write_rename_config()
        rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'occupied' / 'assets' / '.gitkeep').is_file())


class RemappedDestinationConflictOnUpdateTest(unittest.TestCase):
    """The same structural-collision / blocked-ancestor preflight
    (`RemappedDestinationConflictTest`, `RemappedDestinationAncestorFileTest`
    above) must also run before `fha update-tools` mutates anything - not
    just before a fresh `fha install` - because this is the path a real
    archive owner is far more likely to hit: hand-editing an EXISTING
    archive's `fha.yaml` to rename a root, onto something that happens to
    collide, then running the update she runs routinely (#124 review round
    6, finding 2). Without this preflight wired into update too, the run
    would copy several unrelated operating files before finally failing the
    remapped seed's own `mkdir` - a partial mutation and a raw filesystem
    error instead of a clean, specific refusal before anything changed.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'

    def tearDown(self):
        self._tmp.cleanup()

    def _atool_path(self):
        return self.archive / '.fha' / 'tools' / 'atool.py'

    def test_conflicting_remap_is_refused_before_any_update_mutation(self):
        scaffold.run_install(self.archive, self.repo)
        original_atool = self._atool_path().read_text(encoding='utf-8')
        # The owner hand-edits her ALREADY-INSTALLED archive's fha.yaml, not
        # the workshop's template - the same edit RemappedDestinationConflictTest
        # makes to archive-template/fha.yaml before a fresh install, but here
        # made to a real, existing archive before an update.
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: fha.yaml/assets\n  photos: photos\n')
        # If the collision were only caught after some files had already
        # been copied, this changed tool would be one of them.
        (self.repo / 'tools' / 'atool.py').write_text('print("a newer tool")\n',
                                                       encoding='utf-8')
        scaffold._write_manifest(self.repo)

        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_update_tools(self.archive, self.repo)
        self.assertIn('fha.yaml', str(ctx.exception))
        # Nothing changed: fha.yaml is still a plain file (not turned into a
        # directory), and the tool that would have been updated by this run
        # still has its ORIGINAL content, proving the refusal fired before
        # any file was touched.
        self.assertTrue((self.archive / 'fha.yaml').is_file())
        self.assertFalse((self.archive / 'fha.yaml').is_dir())
        self.assertEqual(self._atool_path().read_text(encoding='utf-8'), original_atool)

    def test_conflicting_remap_is_refused_under_dry_run_too(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: fha.yaml/assets\n  photos: photos\n')
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.run_update_tools(self.archive, self.repo, dry_run=True)

    def test_blocked_ancestor_is_refused_before_any_update_mutation(self):
        scaffold.run_install(self.archive, self.repo)
        original_atool = self._atool_path().read_text(encoding='utf-8')
        _write(self.archive / 'occupied', 'not a folder')
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: occupied/assets\n  photos: photos\n')
        (self.repo / 'tools' / 'atool.py').write_text('print("a newer tool")\n',
                                                       encoding='utf-8')
        scaffold._write_manifest(self.repo)

        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_update_tools(self.archive, self.repo)
        self.assertIn('occupied', str(ctx.exception))
        self.assertEqual((self.archive / 'occupied').read_text(encoding='utf-8'),
                          'not a folder')
        self.assertEqual(self._atool_path().read_text(encoding='utf-8'), original_atool)

    def test_non_conflicting_rename_via_update_is_unaffected(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())


class FreshInstallTemplateConfigStrictTest(unittest.TestCase):
    """A SYNTAX ERROR in archive-template/fha.yaml - the file the README's own
    guidance tells an owner to edit before running install - must not be
    silently read as "nothing configured" and copied into the new archive
    anyway (PR #189 round 4, finding 3).

    `run_update_tools` already reads an ALREADY-INSTALLED archive's own
    fha.yaml this strictly (PR #189 round 3, finding 5); fresh install needs
    the same discipline for the TEMPLATE it is about to copy, since a
    permissive read would lay out default placeholders (wrong the moment the
    human's edited roots: fail to parse) and leave every subsequent archive
    command unable to read the config it just received.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'

    def tearDown(self):
        self._tmp.cleanup()

    def _break_template_yaml(self):
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: [unterminated\n  photos: photos\n')
        scaffold._write_manifest(self.repo)

    def test_broken_template_yaml_is_refused_before_any_write(self):
        self._break_template_yaml()
        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_install(self.archive, self.repo)
        self.assertIn('fha.yaml', str(ctx.exception))
        self.assertFalse((self.archive / '.plaintext-version').exists())
        self.assertFalse((self.archive / 'fha.yaml').exists())

    def test_broken_template_yaml_is_refused_under_dry_run_too(self):
        self._break_template_yaml()
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.run_install(self.archive, self.repo, dry_run=True)

    def test_missing_pyyaml_still_installs_with_the_usual_advisory(self):
        # Without PyYAML at all, install cannot check the template either way
        # - that gap is already reported as its own advisory (#124), and must
        # not be conflated with "the template is malformed".
        self._break_template_yaml()
        import _lib
        with mock.patch.object(_lib, 'yaml', None):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = scaffold.run_install(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertIn('PyYAML', buf.getvalue())


class RenamedThenExternalPlaceholderTest(unittest.TestCase):
    """A placeholder that was internally RENAMED and only later re-pointed
    EXTERNAL must still be found and pruned - the CURRENT `roots:` value now
    names the external target, not the folder the earlier rename actually
    used, so only the archive's own stamp still remembers where it is
    (#124 review round 5, finding 1).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _stamp(self):
        return json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))

    def _install_with_documents_renamed(self):
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        scaffold.run_install(self.archive, self.repo)
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())
        self.assertIn('archive-docs/.gitkeep', self._stamp()['files'])

    def test_the_renamed_folder_is_found_and_pruned(self):
        self._install_with_documents_renamed()
        # The owner re-points the SAME alias at an external drive - the
        # rename value is gone from fha.yaml, replaced by the external path,
        # so nothing in the CURRENT config says "archive-docs" any more.
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        # The renamed folder - not the literal `documents/`, which never
        # existed in this archive - must be the one that is actually gone.
        self.assertFalse((self.archive / 'archive-docs').exists())
        self.assertFalse((self.archive / 'documents').exists())
        self.assertNotIn('archive-docs/.gitkeep', self._stamp()['files'])
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_the_prune_is_narrated_by_its_real_folder_name(self):
        self._install_with_documents_renamed()
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertIn('archive-docs', out.getvalue())

    def test_real_content_in_the_renamed_folder_survives(self):
        self._install_with_documents_renamed()
        _write(self.archive / 'archive-docs' / 'grandpas_notes.txt', 'do not lose this')
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertEqual(
            (self.archive / 'archive-docs' / 'grandpas_notes.txt').read_text(encoding='utf-8'),
            'do not lose this')
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_reverting_to_the_internal_rename_recreates_the_placeholder(self):
        # The point of correctly dropping the stale stamp key: a later revert
        # must recreate the placeholder, not find a phantom "already
        # delivered" record for a folder that this run actually removed.
        self._install_with_documents_renamed()
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        scaffold.run_update_tools(self.archive, self.repo)
        self.assertFalse((self.archive / 'archive-docs').exists())
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())

    def test_an_unrelated_skeleton_folder_sharing_the_gitkeep_tail_is_never_touched(self):
        # sources/.gitkeep (from the base fixture) is not documents' rename
        # history - just another skeleton category that happens to ship the
        # same generic seed filename. A shape-only match must never
        # misattribute it.
        self._install_with_documents_renamed()
        self.assertTrue((self.archive / 'sources' / '.gitkeep').is_file())
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'sources' / '.gitkeep').is_file())
        self.assertNotIn('sources', out.getvalue())

    def test_another_aliass_active_rename_target_is_never_touched(self):
        # photos is actively, currently renamed to renamed-photos, which
        # ships an identical .gitkeep tail to documents' own seed - a
        # shape-only match must never let documents' external-prune reach
        # into photos' own live placeholder.
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: documents\n  photos: renamed-photos\n')
        scaffold._write_manifest(self.repo)
        scaffold.run_install(self.archive, self.repo)
        self.assertTrue((self.archive / 'renamed-photos' / '.gitkeep').is_file())
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {docs_ext}\n  photos: renamed-photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'renamed-photos' / '.gitkeep').is_file())
        self.assertFalse((self.archive / 'documents').exists())


class NestedRenameThenExternalPlaceholderTest(unittest.TestCase):
    """The same scenario as `RenamedThenExternalPlaceholderTest` above, but
    the earlier internal rename put the placeholder at a NESTED folder
    (`assets/archive-docs`, two segments) rather than a single top-level
    name. Recognizing the former rename target by partitioning the recorded
    stamp path at its FIRST slash only ever recovers a one-segment folder -
    so for a nested rename this looked for `.gitkeep` under the wrong
    reconstructed path, never found it, and the generic retired-file sweep
    (which never checks bytes at all) then moved the archive owner's real
    seed folder - potentially holding her own edited `_TEMPLATE.notes.md` -
    into `.plaintext-backup/` as an ordinary retired tool file, unprotected
    by the byte-verified prune logic that exists precisely to avoid that
    (#124 review round 6, finding 1).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _stamp(self):
        return json.loads((self.archive / '.plaintext-version').read_text(encoding='utf-8'))

    def _install_with_documents_nested_rename(self):
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: assets/archive-docs\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        scaffold.run_install(self.archive, self.repo)
        self.assertTrue((self.archive / 'assets' / 'archive-docs' / '.gitkeep').is_file())
        self.assertIn('assets/archive-docs/.gitkeep', self._stamp()['files'])

    def test_the_nested_folder_is_found_and_pruned_not_retired(self):
        self._install_with_documents_nested_rename()
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'assets' / 'archive-docs').exists())
        self.assertNotIn('assets/archive-docs/.gitkeep', self._stamp()['files'])
        # The proof this was PRUNED (byte-verified) and not swept as an
        # ordinary "retired operating file": a retired file lands in
        # .plaintext-backup/, a litter-verified prune just removes it.
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_real_content_in_the_nested_folder_survives(self):
        self._install_with_documents_nested_rename()
        _write(self.archive / 'assets' / 'archive-docs' / '_TEMPLATE.notes.md',
               'grandpas real notes - do not lose this')
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        # Real content blocks the prune - the folder (and the owner's note)
        # must survive, not vanish into .plaintext-backup/ via the generic
        # retired-file sweep either.
        self.assertEqual(
            (self.archive / 'assets' / 'archive-docs' / '_TEMPLATE.notes.md')
            .read_text(encoding='utf-8'),
            'grandpas real notes - do not lose this')
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_reverting_to_the_nested_internal_rename_recreates_the_placeholder(self):
        self._install_with_documents_nested_rename()
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml', f'roots:\n  documents: {docs_ext}\n  photos: photos\n')
        scaffold.run_update_tools(self.archive, self.repo)
        self.assertFalse((self.archive / 'assets' / 'archive-docs').exists())
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: assets/archive-docs\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'assets' / 'archive-docs' / '.gitkeep').is_file())


class OrphanedRenamePruneStampFailureRestoreTest(unittest.TestCase):
    """A `.plaintext-version` write that fails right after the INTERNAL-rename
    orphan prune removes the old literal folder must be recoverable the same
    way the external-root prune already was (round 4, finding 1) - otherwise
    the folder stays gone for good, and a later revert to the literal name
    finds a stale stamp that still claims it was delivered, so `_plan_update`
    never recreates what it believes is already there (#124 review round 5,
    finding 2).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'

    def tearDown(self):
        self._tmp.cleanup()

    def _rename_documents_and_fail_the_stamp_write(self):
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        with mock.patch.object(scaffold, '_write_version_stamp',
                               side_effect=OSError(28, 'No space left on device')):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                scaffold.run_update_tools(self.archive, self.repo)

    def test_failed_stamp_write_restores_the_orphaned_folder(self):
        scaffold.run_install(self.archive, self.repo)  # documents/.gitkeep, plain internal
        original_bytes = (self.archive / 'documents' / '.gitkeep').read_bytes()
        self._rename_documents_and_fail_the_stamp_write()
        # The new placeholder was delivered - that part of the run did
        # succeed; the OLD one, just orphaned and pruned, must be back too.
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())
        restored = self.archive / 'documents' / '.gitkeep'
        self.assertTrue(restored.is_file())
        self.assertEqual(restored.read_bytes(), original_bytes)

    def test_restore_uses_the_bytes_this_run_removed_not_todays_repo(self):
        scaffold.run_install(self.archive, self.repo)
        original_bytes = (self.archive / 'documents' / '.gitkeep').read_bytes()
        # The seed changes upstream after this archive was installed - a
        # later release ships different content than what this archive
        # actually received.
        _write(self.repo / 'archive-template' / 'documents' / '.gitkeep',
               'a newer release seed\n')
        scaffold._write_manifest(self.repo)
        self._rename_documents_and_fail_the_stamp_write()
        restored = self.archive / 'documents' / '.gitkeep'
        self.assertTrue(restored.is_file())
        self.assertEqual(
            restored.read_bytes(), original_bytes,
            'the restore wrote the CURRENT repo bytes instead of the bytes '
            'this run actually removed')

    def test_a_restored_orphaned_folder_still_reads_as_pristine_next_run(self):
        # The real proof this matters: with the folder back and the (still
        # unwritten) OLD stamp still recording it, disk and the stamp agree
        # again, so the ordinary rename-prune completes normally next time.
        scaffold.run_install(self.archive, self.repo)
        self._rename_documents_and_fail_the_stamp_write()
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())
        with contextlib.redirect_stdout(io.StringIO()):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'documents').exists())
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())


class NestedRenameAncestorDryRunTest(unittest.TestCase):
    """A NESTED internal rename (`documents: documents/archive-docs`) must
    never have `--dry-run` PROMISE removing the ancestor `documents/` folder.
    The live run always delivers the nested seed first, which the litter
    check then (correctly) reads as real content, so it never actually
    removes that folder - dry-run must agree instead of previewing a
    deletion the live run never performs (#124 review round 5, finding 3).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'

    def tearDown(self):
        self._tmp.cleanup()

    def test_dry_run_does_not_promise_removing_the_nested_ancestor(self):
        scaffold.run_install(self.archive, self.repo)  # documents/.gitkeep, plain internal
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: documents/archive-docs\n  photos: photos\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo, dry_run=True)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertNotIn('now-orphaned documents/', out.getvalue())
        self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file())  # untouched

    def test_live_run_never_removes_the_nested_ancestor_either(self):
        # Proof dry-run and live now agree, not just that dry-run stopped
        # lying: the live run must genuinely never remove the ancestor once
        # the nested seed has been delivered into it.
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: documents/archive-docs\n  photos: photos\n')
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents' / 'archive-docs' / '.gitkeep').is_file())
        self.assertTrue((self.archive / 'documents').is_dir())  # the ancestor, still there
        self.assertFalse((self.archive / '.plaintext-backup').exists())

    def test_a_sibling_rename_is_still_pruned_normally(self):
        # The exclusion must be scoped to NESTED renames only - a plain
        # sibling rename is unaffected and still previewed/pruned as before.
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: photos\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo, dry_run=True)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertIn('would remove the now-orphaned documents/', out.getvalue())


class SymlinkInPlaceholderBlocksPruneTest(unittest.TestCase):
    """A symlink inside a placeholder folder is the human's own organizational
    structure, however empty its CURRENT target looks - `Path.is_dir()`
    follows a symlink, so without an explicit check a directory link reads as
    disposable litter and the prune's `rmtree` destroys the link itself
    (#124 review round 5, finding 4).
    """

    def setUp(self):
        if os.name == 'nt':
            self.skipTest('POSIX symlinks')
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external'
        (self.external / 'docs').mkdir(parents=True)
        # Somewhere else on the human's own machine the link points to -
        # empty right now, which is exactly the trap: an empty CURRENT
        # target must not make the link itself look like disposable litter.
        self.link_target = self.tmp / 'elsewhere'
        self.link_target.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def _point_documents_external(self):
        docs_ext = (self.external / 'docs').as_posix()
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {docs_ext}\n  photos: photos\n')

    def test_a_directory_symlink_survives_the_prune(self):
        scaffold.run_install(self.archive, self.repo)
        os.symlink(self.link_target, self.archive / 'documents' / 'my-link')
        self._point_documents_external()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents').exists())
        self.assertTrue((self.archive / 'documents' / 'my-link').is_symlink())
        self.assertFalse((self.archive / '.plaintext-backup').exists())
        self.assertNotIn('now-purposeless', out.getvalue())

    def test_a_file_symlink_also_survives_the_prune(self):
        scaffold.run_install(self.archive, self.repo)
        outside_file = self.tmp / 'outside.txt'
        _write(outside_file, 'not scaffold litter')
        os.symlink(outside_file, self.archive / 'documents' / 'my-link.txt')
        self._point_documents_external()
        rc = scaffold.run_update_tools(self.archive, self.repo)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((self.archive / 'documents').exists())
        self.assertTrue((self.archive / 'documents' / 'my-link.txt').is_symlink())


class CmdErrorPathTest(unittest.TestCase):
    """The argparse bridges return friendly exit codes, never tracebacks."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo(self.tmp / 'repo')

    def tearDown(self):
        self._tmp.cleanup()

    def test_update_missing_repo(self):
        rc = scaffold._cmd_update_tools(argparse.Namespace(
            repo=None, root=str(self.tmp), dry_run=False, verbose=False))
        self.assertEqual(rc, EXIT_FAILURE)

    def test_update_not_an_archive(self):
        # root points at a folder with no fha.yaml; no auto-detect either.
        empty = self.tmp / 'not-an-archive'
        empty.mkdir()
        # find_archive_root walks up from CWD; force the no-root branch by passing
        # a root that exists but isn't an archive - _cmd uses the explicit root, so
        # update runs and fails to find a manifest? No: it runs against that root.
        # Instead drop --root and patch find_archive_root to None.
        with mock.patch('scaffold.find_archive_root', return_value=None):
            rc = scaffold._cmd_update_tools(argparse.Namespace(
                repo=str(self.repo), root=None, dry_run=False, verbose=False))
        self.assertEqual(rc, EXIT_FAILURE)

    def test_update_explicit_root_must_be_an_archive(self):
        # A mistyped --root (a real folder, but not an archive) must be refused
        # before any operating-layer file is written into it.
        not_arch = self.tmp / 'not-an-archive'
        not_arch.mkdir()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = scaffold._cmd_update_tools(argparse.Namespace(
                repo=str(self.repo), root=str(not_arch), dry_run=False, verbose=False))
        self.assertEqual(rc, EXIT_FAILURE)
        self.assertIn('does not look like an archive', err.getvalue())
        self.assertEqual(list(not_arch.iterdir()), [])  # nothing written

    def test_install_bad_repo_is_friendly_exit(self):
        rc = scaffold._cmd_install(argparse.Namespace(
            archive_path=str(self.tmp / 'arch'),
            repo=str(self.tmp / 'no-such-repo'), dry_run=False))
        self.assertEqual(rc, EXIT_FAILURE)


def _make_flat_archive(root: Path, *, with_stamp: bool = True) -> Path:
    """A pre-.fha archive: tools/, docs/, design/ at the root + a flat stamp.

    Note `serve.cmd`: a real pre-.fha archive's launcher names `tools\\fha.py`
    directly and knows nothing about a vendor folder, and `fha`/`fha.cmd` may not
    exist at all - which is exactly what moving tools/ breaks.
    """
    _write(root / 'fha.yaml', 'roots:\n  photos: photos\n  documents: documents\n')
    _write(root / 'SPEC.md', '# SPEC\n')          # root rulebook, stays put
    _write(root / 'CLAUDE.md', '# CLAUDE\n')      # root rulebook, stays put
    _write(root / 'serve.cmd', '@echo off\npy -3 tools\\fha.py serve %*\n')  # stale
    _write(root / 'tools' / 'fha.py', 'print("fha")\n')
    _write(root / 'tools' / 'sub' / 'x.py', 'x = 1\n')
    _write(root / 'docs' / 'guide.md', '# guide\n')        # stays at the root
    _write(root / 'design' / 'styles.css', 'body{}\n')      # vendored (in stamp)
    _write(root / 'design' / 'custom.css', '/* mine */\n')  # skeleton (NOT in stamp)
    _write(root / '.claude' / 'skills' / 's.md', '# skill\n')  # stays at root
    _write(root / 'people' / '.gitkeep', '')                # a record, untouched
    if with_stamp:
        stamp = {
            'manifest_version': '1', 'spec_version': '1.2',
            'installed': '2026-01-01T00:00:00',
            'files': {
                'tools/fha.py': 'aaa', 'tools/sub/x.py': 'bbb',
                'docs/guide.md': 'ccc', 'design/styles.css': 'ddd',
                'SPEC.md': 'eee', '.claude/skills/s.md': 'fff',
            },
        }
        _write(root / '.plaintext-version', json.dumps(stamp))
    return root


def _make_launcher_repo(root: Path) -> Path:
    """A stand-in workshop holding just the current root launchers."""
    _write(root / 'serve.cmd', '@echo off\nif exist ".fha\\tools\\fha.py" (echo new)\n')
    _write(root / 'fha.cmd', '@echo off\nrem .fha probe\n')
    _write(root / 'fha', '#!/bin/sh\n# .fha probe\n')
    return root


def _scandir_denying(unreadable: Path):
    """An os.scandir stand-in that refuses to list `unreadable`.

    The fault goes in at `os.scandir` because `os.walk` resolves it at call
    time on every supported Python - that is what makes the `onerror` seam
    observable here. chmod cannot produce this: CI runs as root, which ignores
    mode bits, and Windows has no equivalent.

    What this deliberately does NOT rely on: that pathlib's `rglob` reaches the
    disk the same way. It does on 3.11/3.12/3.14, but NOT on 3.10
    (pathlib routes through an accessor object that bound `os.scandir` at
    import time, so a later patch is invisible) and not on 3.13. So the
    injection does not reproduce the pre-fix `rglob` behaviour on every version
    we support - a regression back to `rglob` is still caught everywhere, but
    on 3.10 it is caught by the warning going missing rather than by the
    folder reading as empty.
    """
    real_scandir = os.scandir
    target = unreadable.resolve()

    def scandir(path='.'):
        try:
            denied = Path(path).resolve() == target
        except (TypeError, ValueError, OSError):
            denied = False
        if denied:
            err = PermissionError(13, 'Permission denied')
            err.filename = str(path)
            raise err
        return real_scandir(path)

    return scandir


class ManifestCoverageTest(unittest.TestCase):
    """A packing list drawn from a walk that skipped a folder is worse than none.

    `update-tools` reads a file the manifest does not name as retired
    upstream and moves the installed copy aside, so a short manifest does not
    merely ship a smaller download - it eventually takes those tools out of
    every archive that updates, from a run that reported success."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / 'repo'
        _make_fake_repo(self.repo)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_generate_manifest_refuses_and_names_the_folder(self) -> None:
        with mock.patch('os.scandir', new=_scandir_denying(self.repo / 'tools')):
            with self.assertRaises(scaffold.ScaffoldError) as caught:
                scaffold.generate_manifest(self.repo)
        message = str(caught.exception)
        self.assertIn('tools', message)
        self.assertIn('was NOT written', message)
        self.assertIn('write-manifest', message)

    def test_the_manifest_file_is_left_as_it_was(self) -> None:
        before = (self.repo / 'manifest.json').read_text(encoding='utf-8')
        with mock.patch('os.scandir', new=_scandir_denying(self.repo / 'tools')):
            with self.assertRaises(scaffold.ScaffoldError):
                scaffold._write_manifest(self.repo)
        self.assertEqual(
            (self.repo / 'manifest.json').read_text(encoding='utf-8'), before)

    def test_a_pytest_cache_left_by_a_dev_session_is_not_packaged(self) -> None:
        # `.pytest_cache/` is gitignored, so it never reached the committed
        # manifest - but the walk found it, and `write-manifest` run on a
        # machine that had run the suite added those files to the packing
        # list. A packing list must not depend on who generated it.
        _write(self.repo / 'tools' / '.pytest_cache' / 'CACHEDIR.TAG', 'junk\n')
        paths = {e['path'] for e in scaffold.generate_manifest(self.repo)['files']}
        self.assertFalse([q for q in paths if '.pytest_cache' in q], sorted(paths))

    def test_the_cli_prints_a_plain_message_and_exits_3(self) -> None:
        args = argparse.Namespace(repo=str(self.repo))
        err = io.StringIO()
        with mock.patch('os.scandir', new=_scandir_denying(self.repo / 'tools')):
            with contextlib.redirect_stderr(err):
                code = scaffold._cmd_write_manifest(args)
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('ERROR:', err.getvalue())
        self.assertNotIn('Traceback', err.getvalue())


class RootRemapRound7Test(unittest.TestCase):
    """#198: the five round-7 edge cases from #189's review, one test group each.

    The common thread is a genealogist who renames or re-points her
    documents/photos/inbox folder in fha.yaml and then runs install or
    update-tools: every case below used to end with a folder lost, a folder
    left behind as clutter, a bogus `None/` folder, or a folder that came
    and went on alternate runs.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external' / 'docs'
        self.external.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _template(self, text):
        _write(self.repo / 'archive-template' / 'fha.yaml', text)
        scaffold._write_manifest(self.repo)

    def _update(self, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo, **kw)
        return rc, out.getvalue()

    # ── finding 1: the exact remapped destination is already a folder/link ──

    def test_a_folder_at_the_exact_renamed_seed_path_is_refused_before_any_write(self):
        self._template('roots:\n  documents: archive-docs\n  photos: photos\n')
        (self.archive / 'archive-docs' / '.gitkeep').mkdir(parents=True)
        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_install(self.archive, self.repo)
        self.assertIn('archive-docs/.gitkeep', str(ctx.exception))
        self.assertFalse((self.archive / '.plaintext-version').exists())
        self.assertFalse((self.archive / 'docs' / 'SPEC.md').exists())
        # The folder that was there is untouched, and nothing was written into it.
        self.assertEqual(list((self.archive / 'archive-docs' / '.gitkeep').iterdir()), [])

    def test_a_link_at_the_exact_renamed_seed_path_is_refused_and_left_alone(self):
        self._template('roots:\n  documents: archive-docs\n  photos: photos\n')
        target = self.tmp / 'outside.txt'
        target.write_text('someone else\'s file', encoding='utf-8')
        link = self.archive / 'archive-docs' / '.gitkeep'
        link.parent.mkdir(parents=True)
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest('this machine cannot create symbolic links')
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.run_install(self.archive, self.repo)
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(encoding='utf-8'), 'someone else\'s file')
        self.assertFalse((self.archive / 'docs' / 'SPEC.md').exists())

    def test_an_ordinary_renamed_install_is_unaffected(self):
        self._template('roots:\n  documents: archive-docs\n  photos: photos\n')
        self.assertEqual(scaffold.run_install(self.archive, self.repo), EXIT_CLEAN)
        self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file())
        # ...and a later update over the delivered seed is not refused either.
        rc, _out = self._update()
        self.assertEqual(rc, EXIT_CLEAN)

    # ── finding 2: a rename nested under a skeleton root's own name ─────────

    def test_a_rename_nested_under_another_skeleton_folder_is_pruned_once_external(self):
        self._template('roots:\n  documents: sources/archive-docs\n  photos: photos\n')
        scaffold.run_install(self.archive, self.repo)
        self.assertTrue((self.archive / 'sources' / 'archive-docs' / '.gitkeep').is_file())
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {self.external.as_posix()}\n  photos: photos\n')
        rc, out = self._update()
        self.assertEqual(rc, EXIT_CLEAN, out)
        self.assertFalse((self.archive / 'sources' / 'archive-docs').exists())
        # The skeleton's own sources/ folder and its seed are not touched.
        self.assertTrue((self.archive / 'sources' / '.gitkeep').is_file())

    def test_a_rename_nested_under_its_own_alias_name_is_pruned_once_external(self):
        self._template('roots:\n  documents: documents/archive-docs\n  photos: photos\n')
        scaffold.run_install(self.archive, self.repo)
        self.assertTrue((self.archive / 'documents' / 'archive-docs' / '.gitkeep').is_file())
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {self.external.as_posix()}\n  photos: photos\n')
        rc, out = self._update()
        self.assertEqual(rc, EXIT_CLEAN, out)
        self.assertFalse((self.archive / 'documents' / 'archive-docs').exists())

    def test_the_skeletons_own_nested_folders_are_never_mistaken_for_a_rename(self):
        # people/stubs-style folders ship a .gitkeep with the same tail; an
        # alias going external must never prune one of them.
        _write(self.repo / 'archive-template' / 'sources' / 'notes' / '.gitkeep', '')
        self._template('roots:\n  documents: documents\n  photos: photos\n')
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {self.external.as_posix()}\n  photos: photos\n')
        rc, out = self._update()
        self.assertEqual(rc, EXIT_CLEAN, out)
        self.assertTrue((self.archive / 'sources' / 'notes' / '.gitkeep').is_file())
        self.assertFalse((self.archive / 'documents').exists())

    # ── finding 3: a blank alias value in the install template ──────────────

    def test_a_blank_alias_in_the_install_template_is_refused(self):
        self._template('roots:\n  documents:\n  photos: photos\n')
        with self.assertRaises(scaffold.ScaffoldError) as ctx:
            scaffold.run_install(self.archive, self.repo)
        self.assertIn('documents: documents', str(ctx.exception))
        self.assertFalse((self.archive / 'None').exists())
        self.assertFalse((self.archive / '.plaintext-version').exists())

    def test_a_list_shaped_roots_in_the_install_template_is_refused(self):
        self._template('roots: [documents]\n')
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.run_install(self.archive, self.repo, dry_run=True)
        self.assertFalse(self.archive.exists())

    # ── finding 4: the old placeholder outlives a failed relocation ─────────

    def test_a_failed_relocation_keeps_the_old_placeholder(self):
        scaffold.run_install(self.archive, self.repo)   # documents/.gitkeep, literal
        _write(self.archive / 'fha.yaml', 'roots:\n  inbox: new-inbox\n  photos: photos\n')
        real_copy2 = scaffold.shutil.copy2

        def locked(src, dst, *a, **k):
            if 'new-inbox' in str(dst):
                raise OSError('locked by another program')
            return real_copy2(src, dst, *a, **k)

        with mock.patch.object(scaffold.shutil, 'copy2', side_effect=locked):
            rc, out = self._update()
        self.assertNotEqual(rc, EXIT_CLEAN)
        # Neither-nor is the bug: the old inbox, with its notes template, stays.
        self.assertTrue((self.archive / 'inbox' / '_TEMPLATE.notes.md').is_file())
        self.assertNotIn('Removed the now-orphaned inbox/', out)
        # Once the copy can go through, the move completes.
        rc, out = self._update()
        self.assertEqual(rc, EXIT_CLEAN, out)
        self.assertTrue((self.archive / 'new-inbox' / '_TEMPLATE.notes.md').is_file())
        self.assertFalse((self.archive / 'inbox').exists())

    # ── finding 5: one alias reusing another's literal folder name ──────────

    def test_an_alias_living_in_an_external_aliass_old_folder_is_not_flip_flopped(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {self.external.as_posix()}\n  photos: documents\n')
        for run in (1, 2, 3):
            rc, out = self._update()
            with self.subTest(run=run):
                self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file(), out)
                self.assertNotIn('Removed the now-purposeless documents/', out)

    def test_an_alias_living_in_a_renamed_aliass_old_folder_is_not_pruned(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: documents\n')
        for run in (1, 2, 3):
            rc, out = self._update()
            with self.subTest(run=run):
                self.assertTrue((self.archive / 'documents' / '.gitkeep').is_file(), out)
                self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file(), out)
                self.assertNotIn('Removed the now-orphaned documents/', out)
        # photos' own literal folder is still the orphan it really is.
        self.assertFalse((self.archive / 'photos').exists())


class RootRemapAuditFollowUpTest(unittest.TestCase):
    """#219 audit: folder identity is compared the way the filesystem does,
    and a dry run previews exactly what the live run does.

    On Windows `Documents/` and `documents/` are one folder. A capitals-only
    rename (`inbox: Inbox`) read as a real rename, so the "old" inbox - the
    very same folder - was pruned, taking the new inbox and its notes
    template with it for good. The same blind spot let `photos: Documents`
    delete photos' live placeholder. Each test is written to hold on a
    case-sensitive filesystem too, where the folders are distinct.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _make_fake_repo_with_asset_dirs(self.tmp / 'repo')
        self.archive = self.tmp / 'archive'
        self.external = self.tmp / 'external' / 'docs'
        self.external.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _update(self, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scaffold.run_update_tools(self.archive, self.repo, **kw)
        return rc, out.getvalue()

    def test_a_capitals_only_inbox_rename_never_loses_the_inbox(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml', 'roots:\n  inbox: Inbox\n  photos: photos\n')
        _rc, dry = self._update(dry_run=True)
        self.assertNotIn('now-orphaned inbox/', dry)
        for run in (1, 2, 3):
            rc, out = self._update()
            with self.subTest(run=run):
                self.assertEqual(rc, EXIT_CLEAN, out)
                self.assertTrue((self.archive / 'Inbox' / '_TEMPLATE.notes.md').is_file(), out)
                self.assertNotIn('now-orphaned inbox/', out)

    def test_a_case_variant_of_another_aliass_old_folder_is_kept(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               'roots:\n  documents: archive-docs\n  photos: Documents\n')
        for run in (1, 2, 3):
            rc, out = self._update()
            with self.subTest(run=run):
                self.assertTrue((self.archive / 'Documents' / '.gitkeep').is_file(), out)
                self.assertTrue((self.archive / 'archive-docs' / '.gitkeep').is_file(), out)
                self.assertNotIn('now-orphaned documents/', out)

    def test_a_case_variant_beside_an_external_alias_is_kept(self):
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {self.external.as_posix()}\n  photos: Documents\n')
        for run in (1, 2, 3):
            rc, out = self._update()
            with self.subTest(run=run):
                self.assertTrue((self.archive / 'Documents' / '.gitkeep').is_file(), out)
                self.assertNotIn('now-purposeless documents/', out)

    def test_a_folder_holding_another_aliass_nested_home_is_not_previewed_as_removed(self):
        for config in ('roots:\n  documents: archive-docs\n  photos: documents/pics\n',
                       f'roots:\n  documents: {self.external.as_posix()}\n'
                       '  photos: documents/pics\n'):
            with self.subTest(config=config):
                shutil.rmtree(self.archive, ignore_errors=True)
                scaffold.run_install(self.archive, self.repo)
                _write(self.archive / 'fha.yaml', config)
                _rc, dry = self._update(dry_run=True)
                self.assertNotIn('would remove the now-orphaned documents/', dry)
                self.assertNotIn('would remove the now-purposeless documents/', dry)
                rc, out = self._update()
                self.assertTrue((self.archive / 'documents' / 'pics' / '.gitkeep').is_file(), out)

    def test_a_nested_former_home_and_its_emptied_parent_go_in_one_run(self):
        _write(self.repo / 'archive-template' / 'fha.yaml',
               'roots:\n  documents: documents/archive-docs\n  photos: photos\n')
        scaffold._write_manifest(self.repo)
        scaffold.run_install(self.archive, self.repo)
        _write(self.archive / 'fha.yaml',
               f'roots:\n  documents: {self.external.as_posix()}\n  photos: photos\n')
        _rc, dry = self._update(dry_run=True)
        self.assertIn('would remove the now-purposeless documents/archive-docs/ folder', dry)
        self.assertIn('would remove the now-purposeless documents/ folder', dry)
        rc, out = self._update()
        self.assertEqual(rc, EXIT_CLEAN, out)
        self.assertFalse((self.archive / 'documents').exists(), out)
        # Nothing left for a second run to do: dry run and live agreed.
        _rc, again = self._update()
        self.assertNotIn('Removed', again)


if __name__ == '__main__':
    unittest.main()
