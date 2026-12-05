#!/usr/bin/env python3
"""
event.py - fha event: write event records (SPEC §15a, TOOLING §3e).

  fha event new --title TEXT --kind TEXT --subjects P-IDS|none [--date EDTF]
                [--place L-ID] [--claim C-ID ...] [--source S-ID ...]
                [--person P-ID ...] [--dry-run] [--root PATH]
  fha event add <e-id> (--claim C-ID | --source S-ID | --person P-ID) ... [--dry-run]
  fha event remove <e-id> (--claim C-ID | --source S-ID | --person P-ID) ... [--dry-run]
  fha event edit <e-id> --section story|notes (--text TEXT | --file PATH) [--append] [--dry-run]
  fha event note <e-id> --section story|notes --text TEXT [--dry-run]
  fha event edit-note <e-id> --section story|notes --old-text TEXT --text TEXT [--dry-run]

Thomas Hartley's wedding is known from a license, a newspaper notice and a
family bible. With these verbs the owner gathers it into one record, adds a
record found later, and writes its story once, instead of copying it onto
each person's page.

DESIGN RULES
------------
- **One engine for every new event.** `new` and `fha confirm event` (a
  report candidate the owner said yes to) both write through
  `_lib.write_new_event`, and `add`/`remove` through
  `_lib.edit_event_members`, so tools never import tools and a promoted
  event is the same file a typed one is.
- **Files are the truth.** The event is found by scanning `events/`
  (`_lib.find_event_record_path`); claims, sources and people are checked
  against their record files, never the index.
- **Membership is text surgery, one list at a time.** A hand comment, a
  hand-added guest and the key order all survive; removing a claim never
  takes away a person or source someone added (SPEC §15a).
- **The prose verbs are `fha person`'s (TOOLING §3c)**, bounded to
  `## Story` or `## Notes` through the same `_lib` section engines, with the
  same private-fence rules, plus a warning when the new text carries an
  AI-DRAFT marker the site cannot read (it would withhold the whole story).
- **Every verb previews with `--dry-run`** and writes nothing on a refusal.
"""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (  # noqa: E402
    index_after_write,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    Result,
    append_paragraph_to_section,
    configure_utf8_stdout,
    edit_event_members,
    event_links_written,
    find_event_record_path,
    frontmatter_fence_span,
    id_type_of,
    is_valid_id,
    normalize_id,
    read_text_exact,
    reapply_newline,
    replace_paragraph_in_section,
    replace_section_content,
    resolve_root_arg,
    result_fail,
    strip_unaccepted_drafts,
    write_new_event,
    write_text_exact_atomic,
)

configure_utf8_stdout()

# --section word -> the `## Heading` it edits (SPEC §15a body).
SECTION_HEADINGS = {'story': 'Story', 'notes': 'Notes'}

_PRIVATE_OPEN = '<!-- private -->'
_PRIVATE_CLOSE = '<!-- /private -->'


# ── Membership (engines in _lib) ──────────────────────────────────────────────

def run_event_new(archive_root: Path, *, title: str, kind: str, subjects, date=None,
                  place=None, claims=(), sources=(), people=(), dry_run=False) -> Result:
    """Start an event record; see `_lib.write_new_event`."""
    return write_new_event(archive_root, title=title, kind=kind, subjects=subjects,
                           date=date, place=place, claims=claims, sources=sources,
                           people=people, dry_run=dry_run)


def run_event_add(archive_root: Path, event_id: str, *, claims=(), sources=(), people=(),
                  dry_run=False) -> Result:
    """Add claims (with their people and sources), sources or people."""
    return edit_event_members(archive_root, event_id, mode='add', claims=claims,
                              sources=sources, people=people, dry_run=dry_run)


def run_event_remove(archive_root: Path, event_id: str, *, claims=(), sources=(), people=(),
                     dry_run=False) -> Result:
    """Take exactly the named entries off; nothing else comes with them."""
    return edit_event_members(archive_root, event_id, mode='remove', claims=claims,
                              sources=sources, people=people, dry_run=dry_run)


# ── Prose (TOOLING §3c's bounded verbs, for ## Story and ## Notes) ─────────────

def _locate(archive_root: Path, event_id: str, section: str, result: Result):
    """(path, text, lines, heading, body_start, cr), or None with `result`
    filled in."""
    if section not in SECTION_HEADINGS:
        result_fail(result, 'refused', f'{section!r} is not a section this tool edits. '
                    'Use story or notes.')
        return None
    tok = str(event_id or '').strip()
    if not (is_valid_id(tok) and id_type_of(tok) == 'E'):
        result_fail(result, 'refused', f'{tok!r} is not an event code. Event codes look '
                    'like e-5h4rq3mh5j.')
        return None
    eid = normalize_id(tok)
    result.data['event_id'] = eid
    path = find_event_record_path(archive_root, eid)
    if path is None:
        result_fail(result, 'not-found', f'No event file for {eid} under events/. Check '
                    f'the code with `fha find {eid}`.', exit_code=EXIT_WARNINGS,
                    level='warning', next_step=f'fha find {eid}')
        return None
    result.data['path'] = str(path)
    try:
        text = read_text_exact(path)
    except OSError as e:
        result_fail(result, 'refused', f'cannot read {path.name}: {e}')
        return None
    lines = text.split('\n')
    fence = frontmatter_fence_span(lines)
    if fence is None:
        result_fail(result, 'refused', f'could not find the frontmatter fences in '
                    f'{path.name}. Edit the ## {SECTION_HEADINGS[section]} section by hand. '
                    'Nothing was written.')
        return None
    cr = '\r' if lines[0].endswith('\r') else ''
    return path, text, lines, SECTION_HEADINGS[section], fence[1] + 1, cr


def _draft_warning(result: Result, text: str, heading: str) -> None:
    """An AI-DRAFT marker the publishers cannot read withholds the whole story."""
    _cleaned, problem = strip_unaccepted_drafts(text)
    if problem:
        result.add('warning', f'The new ## {heading} has an AI-DRAFT marker that is not '
                   f'whole ({problem}). The family site leaves the whole story out until '
                   'the marker is fixed.')
        result.exit_code = EXIT_WARNINGS


def _finish(result: Result, archive_root: Path, path: Path, old: str, new_lines: list[str],
            heading: str, verb: str, done: str, dry_run: bool) -> Result:
    # A link in the text is written in the archive's link form (SPEC §18),
    # through the one hook every event write shares.
    new_text = event_links_written(old, '\n'.join(new_lines), archive_root)
    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] Would {verb} ## {heading} in {path.name}.')
        for dline in difflib.unified_diff(old.splitlines(), new_text.splitlines(),
                                          fromfile=f'{path} (before)',
                                          tofile=f'{path} (after)', lineterm=''):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result
    try:
        write_text_exact_atomic(path, reapply_newline(new_text, old))
    except OSError as e:
        return result_fail(result, 'refused', f'cannot write {path}: {e}. Check the file is '
                           'not open elsewhere, then retry.')
    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', f'{done} ## {heading} in {path.name}.', path=path)
    return result


def run_event_edit(archive_root: Path, event_id: str, section: str, text: str | None = None,
                   file_path: str | None = None, append: bool = False,
                   dry_run: bool = False) -> Result:
    """Replace (or `append` to) an event's `## Story` or `## Notes`.

    `fha person edit`'s twin (TOOLING §3c): exactly one of `text`/`file_path`;
    a replacement that drops a balanced private fence still writes but warns
    (exit 1), as does an unbalanced `[[`/`]]` or a damaged AI-DRAFT marker.
    `data` is {'status', 'event_id', 'path', 'section'}."""
    result = Result(data={'status': None, 'event_id': None, 'path': None, 'section': section})
    if (text is None) == (file_path is None):
        return result_fail(result, 'refused', 'give exactly one of --text or --file - the '
                           'prose to write, or a file that already holds it.')
    if file_path is not None:
        try:
            new_text = Path(file_path).read_text(encoding='utf-8')
        except OSError as e:
            return result_fail(result, 'refused', f'cannot read {file_path}: {e}.')
    else:
        new_text = str(text)
    if not new_text.strip():
        return result_fail(result, 'refused', 'there is no text to write. Nothing was changed.')
    found = _locate(archive_root, event_id, section, result)
    if found is None:
        return result
    path, old, lines, heading, body_start, cr = found
    if append:
        new_lines, _created, old_content = append_paragraph_to_section(
            lines, body_start, heading, new_text, cr)
    else:
        new_lines, _created, old_content = replace_section_content(
            lines, body_start, heading, new_text, cr)
        if (_PRIVATE_OPEN in old_content and _PRIVATE_CLOSE in old_content
                and not (_PRIVATE_OPEN in new_text and _PRIVATE_CLOSE in new_text)):
            result.add('warning', f'The old ## {heading} had a <!-- private --> section the '
                       'new text does not repeat, so it is dropped. Include it in --text '
                       'to keep it.')
            result.exit_code = EXIT_WARNINGS
    if new_text.count('[[') != new_text.count(']]'):
        result.add('warning', f'The new ## {heading} has {new_text.count("[[")} "[[" but '
                   f'{new_text.count("]]")} "]]": an unbalanced link shows as raw text.')
        result.exit_code = EXIT_WARNINGS
    _draft_warning(result, new_text, heading)
    return _finish(result, archive_root, path, old, new_lines, heading,
                   'append to' if append else 'replace',
                   'Appended to' if append else 'Replaced', dry_run)


def run_event_note(archive_root: Path, event_id: str, section: str, text: str,
                   dry_run: bool = False) -> Result:
    """Append one paragraph to `## Story` or `## Notes` (`fha person note`'s
    twin). Refused when the section holds an unclosed private fence, since the
    new paragraph could land on the wrong side of it."""
    result = Result(data={'status': None, 'event_id': None, 'path': None, 'section': section})
    if not str(text or '').strip():
        return result_fail(result, 'refused', 'there is no text to add. Nothing was changed.')
    found = _locate(archive_root, event_id, section, result)
    if found is None:
        return result
    path, old, lines, heading, body_start, cr = found
    new_lines, _created, old_content = append_paragraph_to_section(
        lines, body_start, heading, text, cr)
    if old_content.count(_PRIVATE_OPEN) != old_content.count(_PRIVATE_CLOSE):
        return result_fail(result, 'refused', f'## {heading} in {path.name} has an unclosed '
                           '<!-- private --> marker, so a new paragraph could land on the '
                           'wrong side of it. Add the matching <!-- /private --> by hand, '
                           'then retry. Nothing was written.')
    _draft_warning(result, text, heading)
    return _finish(result, archive_root, path, old, new_lines, heading,
                   'append a paragraph to', 'Added a paragraph to', dry_run)


def run_event_edit_note(archive_root: Path, event_id: str, section: str, old_text: str,
                        text: str, dry_run: bool = False) -> Result:
    """Rewrite ONE paragraph of `## Story` or `## Notes`, named by its exact
    current text (`fha person edit-note`'s twin, the shared matcher)."""
    result = Result(data={'status': None, 'event_id': None, 'path': None, 'section': section})
    if not str(old_text or '').strip():
        return result_fail(result, 'refused', 'no paragraph was named: --old-text was empty.')
    if not str(text or '').strip():
        return result_fail(result, 'refused', 'the replacement text was empty. To remove a '
                           'paragraph, edit the event file itself.')
    found = _locate(archive_root, event_id, section, result)
    if found is None:
        return result
    path, old, lines, heading, body_start, cr = found
    new_lines, reason, err = replace_paragraph_in_section(
        lines, body_start, heading, old_text, text, cr, noun='paragraph', file_hint=str(path))
    if new_lines is None:
        result.data['reason'] = reason
        return result_fail(result, 'refused', err)
    # `fha person edit-note`'s guards: a rewording that changes the
    # paragraph's private markers can unfence private text, and an unbalanced
    # link shows as raw text. Both write, and warn.
    if (old_text.count(_PRIVATE_OPEN) != text.count(_PRIVATE_OPEN)
            or old_text.count(_PRIVATE_CLOSE) != text.count(_PRIVATE_CLOSE)):
        result.add('warning', f'This edit changes the paragraph\'s <!-- private --> markers. '
                   f'Make sure the private part of ## {heading} still opens and closes, or '
                   'private text could publish on a shared export.')
        result.exit_code = EXIT_WARNINGS
    if text.count('[[') != text.count(']]'):
        result.add('warning', f'The new paragraph has {text.count("[[")} "[[" but '
                   f'{text.count("]]")} "]]": an unbalanced link shows as raw text.')
        result.exit_code = EXIT_WARNINGS
    _draft_warning(result, text, heading)
    return _finish(result, archive_root, path, old, new_lines, heading,
                   'rewrite one paragraph of', 'Rewrote one paragraph of', dry_run)


# ── CLI ─────────────────────────────────────────────────────────────────────────

def _emit(result: Result) -> int:
    for msg in result.messages:
        stream = sys.stderr if msg.level == 'error' else sys.stdout
        prefix = 'ERROR: ' if msg.level == 'error' else ''
        print(f'{prefix}{msg.text}', file=stream)
    return result.exit_code


def _emit_write(command: str, args: argparse.Namespace, archive_root, result: Result) -> int:
    """Render a write verb's Result after the index catches up with what it
    wrote (#658 write-through, `_lib.index_after_write`)."""
    return _emit(index_after_write(result, archive_root, command=command,
                                   dry_run=bool(getattr(args, 'dry_run', False))))


def _root(args: argparse.Namespace, verb: str) -> Path | None:
    return resolve_root_arg(args, command=f'fha event {verb}')


def _cmd_new(args: argparse.Namespace) -> int:
    root = _root(args, 'new')
    if root is None:
        return EXIT_FAILURE
    return _emit_write('fha event new', args, root, run_event_new(
        root, title=args.title, kind=args.kind, subjects=args.subjects, date=args.date,
        place=args.place, claims=args.claim or (), sources=args.source or (),
        people=args.person or (), dry_run=bool(args.dry_run)))


def _cmd_members(args: argparse.Namespace) -> int:
    root = _root(args, args.event_command)
    if root is None:
        return EXIT_FAILURE
    run = run_event_add if args.event_command == 'add' else run_event_remove
    return _emit_write(f'fha event {args.event_command}', args, root, run(
        root, args.event_id, claims=args.claim or (), sources=args.source or (),
        people=args.person or (), dry_run=bool(args.dry_run)))


def _cmd_edit(args: argparse.Namespace) -> int:
    root = _root(args, 'edit')
    if root is None:
        return EXIT_FAILURE
    return _emit_write('fha event edit', args, root, run_event_edit(
        root, args.event_id, args.section.lower(), text=args.text,
        file_path=args.file, append=bool(args.append), dry_run=bool(args.dry_run)))


def _cmd_note(args: argparse.Namespace) -> int:
    root = _root(args, 'note')
    if root is None:
        return EXIT_FAILURE
    return _emit_write('fha event note', args, root, run_event_note(
        root, args.event_id, args.section.lower(), args.text, dry_run=bool(args.dry_run)))


def _cmd_edit_note(args: argparse.Namespace) -> int:
    root = _root(args, 'edit-note')
    if root is None:
        return EXIT_FAILURE
    return _emit_write('fha event edit-note', args, root, run_event_edit_note(
        root, args.event_id, args.section.lower(), args.old_text, args.text,
        dry_run=bool(args.dry_run)))


_CLI_DESCRIPTION = """\
Gather one wedding, funeral or reunion into one record and tell its story once.

  fha event new --title "Hartley-Cole wedding" --kind wedding \\
      --subjects p-de957bcda1,p-cd795c61e0 --date 1871-02 --claim c-60730c8524
  fha event add <e-id> --claim c-... | --source s-... | --person p-...
  fha event remove <e-id> --claim c-... | --source s-... | --person p-...
  fha event edit <e-id> --section story --text "..."
  fha event note <e-id> --section notes --text "..."
  fha event edit-note <e-id> --section notes --old-text "..." --text "..."

Adding a claim adds the people it names and its source too. Removing takes
off only the entry named. --subjects says whose event it is; write
--subjects none for a group event that belongs to everyone there. Every verb
previews with --dry-run first. `fha report` lists happenings worth a record;
say yes to one with `fha confirm event`."""


def _section_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument('--section', required=True, type=str.lower, choices=sorted(SECTION_HEADINGS),
                   help='Which part to change: story or notes.')


def _common(p: argparse.ArgumentParser, *, suppress_root: bool) -> None:
    if suppress_root:
        p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                       help='Archive root (auto-detected if omitted).')
    else:
        p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    p.add_argument('--dry-run', action='store_true', dest='dry_run',
                   help='Preview the change without writing.')


def _member_args(p: argparse.ArgumentParser) -> None:
    p.add_argument('--claim', metavar='C-ID', action='append',
                   help='A claim that is part of the happening (repeat, or comma list).')
    p.add_argument('--source', metavar='S-ID', action='append',
                   help='A source that records it, such as a photo (repeat, or comma list).')
    p.add_argument('--person', metavar='P-ID', action='append',
                   help='Someone who was there (repeat, or comma list).')


def _add_subcommands(sub: argparse._SubParsersAction, *, suppress_root: bool) -> None:
    n = sub.add_parser('new', help='Start an event record.',
                       description='Start an event record in events/ (SPEC §15a).')
    n.add_argument('--title', required=True, help="Your name for the happening.")
    n.add_argument('--kind', required=True,
                   help='What kind: wedding, funeral, reunion, baptism, party, trip, ...')
    n.add_argument('--subjects', required=True, metavar='P-IDS|none',
                   help='Whose event it is (comma list of person codes), or none for a '
                        'group event.')
    n.add_argument('--date', metavar='EDTF', help='When, e.g. 1871-02-15 or 1985-07~.')
    n.add_argument('--place', metavar='L-ID', help='Where: a registered place code.')
    _member_args(n)
    _common(n, suppress_root=suppress_root)
    n.set_defaults(func=_cmd_new)

    for verb, helptext in (('add', "Add claims, sources or people to an event."),
                           ('remove', "Take a claim, source or person off an event.")):
        m = sub.add_parser(verb, help=helptext, description=helptext)
        m.add_argument('event_id', metavar='e-id', help='The event (e.g. e-5h4rq3mh5j).')
        _member_args(m)
        _common(m, suppress_root=suppress_root)
        m.set_defaults(func=_cmd_members)

    e = sub.add_parser('edit', help="Replace or append to an event's Story or Notes.")
    e.add_argument('event_id', metavar='e-id')
    _section_arg(e)
    e.add_argument('--text', metavar='TEXT', help='The prose to write.')
    e.add_argument('--file', metavar='PATH', help='A file holding the prose.')
    e.add_argument('--append', action='store_true', help='Add at the end instead of replacing.')
    _common(e, suppress_root=suppress_root)
    e.set_defaults(func=_cmd_edit)

    nt = sub.add_parser('note', help="Append a paragraph to an event's Story or Notes.")
    nt.add_argument('event_id', metavar='e-id')
    _section_arg(nt)
    nt.add_argument('--text', metavar='TEXT', required=True, help='The paragraph to add.')
    _common(nt, suppress_root=suppress_root)
    nt.set_defaults(func=_cmd_note)

    en = sub.add_parser('edit-note', help="Rewrite one paragraph of an event's Story or Notes.")
    en.add_argument('event_id', metavar='e-id')
    _section_arg(en)
    en.add_argument('--old-text', metavar='TEXT', required=True, dest='old_text',
                    help="The paragraph's current text, word for word.")
    en.add_argument('--text', metavar='TEXT', required=True, help='The corrected paragraph.')
    _common(en, suppress_root=suppress_root)
    en.set_defaults(func=_cmd_edit_note)


def _group_help(parser: argparse.ArgumentParser):
    def _cmd(_args: argparse.Namespace) -> int:
        parser.print_help()
        return 2
    return _cmd


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Register 'event' onto the main fha parser."""
    p = subs.add_parser(
        'event',
        help='Write an event record: new, add, remove, edit, note, edit-note',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    sub = p.add_subparsers(dest='event_command', metavar='SUBCOMMAND')
    _add_subcommands(sub, suppress_root=True)
    p.set_defaults(func=_group_help(p))
    return p


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='fha event', description=_CLI_DESCRIPTION,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='event_command', metavar='SUBCOMMAND')
    _add_subcommands(sub, suppress_root=False)
    parser.set_defaults(func=_group_help(parser))
    args = parser.parse_args(argv)
    return args.func(args) or 0


if __name__ == '__main__':
    sys.exit(_standalone_main())
