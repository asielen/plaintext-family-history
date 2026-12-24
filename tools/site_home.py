"""`fha site home`: write the words at the top of the site's home page
(`notes/home.md`) from the command line (TOOLING §12, "The home page words").

An owner who says "change the welcome text to this" gains a command that shows
the old and new words, keeps the file's line endings, and writes it whole in
one step, so a failed write leaves the old words in place. The workbench's
`home.edit` verb (tools/serve.py) calls the same `edit_home` function, so the
two cannot drift.
"""
from __future__ import annotations

import difflib
from pathlib import Path

from _lib import (
    EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, Result, fha_launcher, home_moved_section_links,
    home_moved_section_message, index_after_write, read_text_exact, reapply_newline,
    resolve_root_arg, shell_quote, to_undo, write_text_exact_atomic,
)

HOME_REL = Path('notes') / 'home.md'


def edit_home(archive_root, text, dry_run: bool) -> Result:
    """Replace `notes/home.md` with `text`, or preview it.

    Reads and writes through `read_text_exact` / `write_text_exact_atomic` and
    reapplies the file's own newline convention, so a CRLF-written file keeps
    its endings and only the owner's change shows. A new file gets plain
    newlines. `data['old']` holds the words as they were (for the undo) and
    `data['status']` is 'ok', 'dry-run', 'unchanged' or 'refused'."""
    if text is None or not str(text).strip():
        result = Result(ok=False, exit_code=EXIT_FAILURE).add(
            'error', 'the homepage intro was empty - nothing to write.')
        result.data['status'] = 'refused'
        return result
    path = Path(archive_root) / HOME_REL
    new = str(text)
    if not new.endswith('\n'):
        new += '\n'
    old = read_text_exact(path) if path.exists() else ''
    new = reapply_newline(new, old)
    if old == new:
        result = Result(ok=True, exit_code=EXIT_CLEAN).add(
            'info', 'no change - notes/home.md already matches.')
        result.data['status'] = 'unchanged'
        return result
    result = Result(data={'status': 'dry-run' if dry_run else 'ok'})
    result.data['old'] = old
    diff = list(difflib.unified_diff(
        old.splitlines(), new.splitlines(),
        fromfile='notes/home.md (before)', tofile='notes/home.md (after)', lineterm=''))
    for line in diff[:60]:
        result.add('info', line)
    moved = home_moved_section_links(new)
    if dry_run:
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        if moved:
            result.add('warning', home_moved_section_message(moved))
        return result
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Atomic so the refusal below is true: 'could not write' has to mean
        # the old text is still there.
        write_text_exact_atomic(path, new)
    except OSError as e:
        failed = Result(ok=False, exit_code=EXIT_FAILURE).add(
            'error', f'could not write notes/home.md: {e}')
        failed.data['status'] = 'refused'
        return failed
    result.note_changed(path)
    result.add('info', 'notes/home.md updated.')
    if moved:
        result.add('warning', home_moved_section_message(moved))
    return result


def _undo_line(old: str, archive_root: Path) -> str:
    if not old:
        return to_undo('delete notes/home.md (it did not exist before), and the site '
                       'shows its own welcome again.')
    if len(old) <= 400 and '\n' not in old.strip():
        return to_undo(f'{fha_launcher()} site home --text {shell_quote(old.strip())}')
    return to_undo('the words before are the lines marked "-" above. Put them back '
                   'with `fha site home --file PATH`, where PATH is a text file holding them.')


def cmd_home(args) -> int:
    """`fha site home --text "..." | --file PATH | --show [--dry-run]`."""
    import sys
    text = getattr(args, 'home_text', None)
    from_file = getattr(args, 'home_file', None)
    show = bool(getattr(args, 'home_show', False))
    if getattr(args, 'words', None):
        print('ERROR: `fha site home` takes the words through `--text "..."` or `--file PATH`, '
              'not as extra words. Put the text in quotes after `--text`.', file=sys.stderr)
        return EXIT_ERRORS
    if sum(x is not None and x is not False for x in (text, from_file, show or None)) != 1:
        print('ERROR: give exactly one of `--text "..."`, `--file PATH` or `--show`, for '
              'example `fha site home --show`.', file=sys.stderr)
        return EXIT_ERRORS
    root = resolve_root_arg(args, command='fha site home')
    if root is None:
        return EXIT_FAILURE
    path = Path(root) / HOME_REL
    if show:
        if not path.is_file():
            print('notes/home.md does not exist yet, so the home page shows the site\'s own '
                  'welcome. Write one with `fha site home --text "..."`.')
            return EXIT_CLEAN
        print(read_text_exact(path), end='')
        return EXIT_CLEAN
    if from_file is not None:
        try:
            text = read_text_exact(from_file)
        except (OSError, UnicodeDecodeError) as e:
            print(f'ERROR: cannot read {from_file}: {e}. Nothing was changed.', file=sys.stderr)
            return EXIT_FAILURE
    dry = bool(getattr(args, 'dry_run', False))
    result = edit_home(root, text, dry)
    result = index_after_write(result, root, command='fha site home', dry_run=dry)
    for msg in result.messages:
        stream = sys.stderr if msg.level == 'error' else sys.stdout
        prefix = 'ERROR: ' if msg.level == 'error' else ('Warning: ' if msg.level == 'warning' else '')
        print(f'{prefix}{msg.text}', file=stream)
    if result.data.get('status') == 'ok':
        print(_undo_line(result.data.get('old', ''), Path(root)))
    return result.exit_code
