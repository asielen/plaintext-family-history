#!/usr/bin/env python3
"""
story.py - fha story: write a narrative, the owner's write-up of a family story
(SPEC §17e, TOOLING §3f).

  fha story new --title TEXT [--name SLUG] [--summary TEXT] [--author TEXT] [--date EDTF]
                [--person P-ID ...] [--text TEXT | --file PATH] [--dry-run] [--root PATH]
  fha story edit NAME (--text TEXT | --file PATH) [--append] [--dry-run]
  fha story note NAME --text TEXT [--dry-run]
  fha story edit-note NAME --old-text TEXT --text TEXT [--dry-run]
  fha story set NAME (--title TEXT | --summary TEXT | --author TEXT | --date EDTF
                | --created YYYY-MM-DD | --share true|false | --restricted true|false
                | --unset FIELD) [--dry-run]

An owner who says "write down how the Hartleys came to Fairview" or "put that
story on the family site" gains commands that change only what was asked and
show the old and new words, instead of a hand edit of `notes/narratives/`.

DESIGN RULES
------------
- **The body verbs are `fha event`'s** (`edit`, `note`, `edit-note`), over the
  whole body of the file below its header, with the same private-fence and
  link checks.
- **A story is never written across an AI marker.** AI-DRAFT and AI-ACCEPTED
  marks (SPEC §16c) say who wrote a span and whether the owner accepted it.
  A damaged mark withholds the whole story from the site, so every body verb
  refuses while one is damaged, `edit` refuses to replace a body that holds
  marks, and `edit-note` refuses a paragraph that sits in a draft. `note`
  adds after everything, so it never lands inside one.
- **The header settings are one line each** and go through the one front
  matter writer (`_lib.edit_frontmatter_field`): quoted where YAML needs it,
  read back before the atomic write, every other byte of the file as it was.
  `set` takes one setting per call so a refusal never leaves half a change.
- **Sharing is the owner's yes, each time.** `--share true` prints who the
  story links and what the site does with a living or private person in it.
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (  # noqa: E402
    EXIT_FAILURE,
    EXIT_WARNINGS,
    FRONT_RE,
    FieldEdit,
    NARRATIVES_REL,
    Result,
    configure_utf8_stdout,
    convert_written_links,
    edit_frontmatter_field,
    fha_launcher,
    frontmatter_fence_span,
    id_type_of,
    index_after_write,
    is_valid_edtf,
    is_valid_id,
    link_writer,
    match_log_entry,
    narrative_paths,
    normalize_id,
    read_narrative,
    read_text_exact,
    reapply_newline,
    resolve_root_arg,
    restricted_field_plan,
    restricted_site_note,
    result_fail,
    shell_quote,
    slugify,
    strip_unaccepted_drafts,
    unaccepted_draft_spans,
    write_text_exact_atomic,
    yaml_inline,
)

configure_utf8_stdout()

# The order SPEC §17e writes the header keys in; a new key lands after the last
# one of these that comes before it.
NARRATIVE_KEY_ORDER = ('title', 'summary', 'author', 'date', 'share', 'people', 'places',
                       'events', 'sources', 'restricted', 'created')

_PRIVATE_OPEN = '<!-- private -->'
_PRIVATE_CLOSE = '<!-- /private -->'
_NAME_OK = re.compile(r'^[a-z0-9][a-z0-9._-]*$')
_DAY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _cmd(*parts: str) -> str:
    return ' '.join([fha_launcher()] + [shell_quote(p) for p in parts])


# ── finding the story ─────────────────────────────────────────────────────────

def _locate(archive_root: Path, name: str, result: Result):
    """(path, text) of the named narrative, or None with `result` filled in.
    `name` is the file's name without `.md` (its slug)."""
    slug = str(name or '').strip()
    if slug.lower().endswith('.md'):
        slug = slug[:-3]
    if not slug or '/' in slug or '\\' in slug or slug.startswith('.') or '..' in slug:
        result_fail(result, 'refused', f'{name!r} is not a story name. Give the file name '
                    'without `.md`, as in `how-the-hartleys-came`.')
        return None
    found = [p for p in narrative_paths(archive_root) if p.stem.lower() == slug.lower()]
    if not found:
        have = [p.stem for p in narrative_paths(archive_root)]
        more = (' The stories are: ' + ', '.join(have) + '.') if have else (
            ' There are no stories yet; `fha story new --title "..."` starts one.')
        result_fail(result, 'not-found', f'No story named {slug!r} in {NARRATIVES_REL}/.{more}',
                    exit_code=EXIT_WARNINGS, level='warning')
        return None
    path = found[0]
    result.data['path'] = str(path)
    result.data['name'] = path.stem
    try:
        text = read_text_exact(path)
    except (OSError, UnicodeDecodeError) as e:
        result_fail(result, 'refused', f'cannot read {path.name}: {e}. Nothing was changed.')
        return None
    return path, text


def _body_split(norm: str, path: Path, result: Result):
    """(head, body) of LF text: the header through its closing fence, and
    everything after it. None with `result` refused when there is no header."""
    lines = norm.split('\n')
    fence = frontmatter_fence_span(lines)
    if fence is None:
        result_fail(result, 'refused', f'could not find the header (the `---` lines) at the '
                    f'top of {path.name}, so there is no safe place to write. Nothing was '
                    'written.')
        return None
    return '\n'.join(lines[:fence[1] + 1]), '\n'.join(lines[fence[1] + 1:])


def _marks_problem(text: str) -> str | None:
    return strip_unaccepted_drafts(text)[1]


def _balanced(result: Result, text: str, what: str) -> None:
    if text.count('[[') != text.count(']]'):
        result.add('warning', f'{what} has {text.count("[[")} "[[" but {text.count("]]")} "]]": '
                   'an unbalanced link shows as raw text.')
        result.exit_code = EXIT_WARNINGS


def _finish_body(result: Result, path: Path, old: str, new_norm: str, verb: str, done: str,
                 dry_run: bool) -> Result:
    old_norm = old.replace('\r\n', '\n')
    new_text = reapply_newline(new_norm, old)
    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] Would {verb} in {path.name}.')
        for line in difflib.unified_diff(old_norm.splitlines(), new_norm.splitlines(),
                                         fromfile=f'{path} (before)', tofile=f'{path} (after)',
                                         lineterm=''):
            result.add('info', line)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result
    try:
        write_text_exact_atomic(path, new_text)
    except OSError as e:
        return result_fail(result, 'refused', f'cannot write {path}: {e}. Check the file is '
                           'not open elsewhere, then retry.')
    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', f'{done} in {path.name}.', path=path)
    result.add('info', 'The site picks this up the next time it is built (`fha site`).')
    return result


def _new_result() -> Result:
    return Result(data={'status': None, 'name': None, 'path': None})


# ── body: edit / note / edit-note ─────────────────────────────────────────────

def _title_heading(body: str) -> tuple[str, str]:
    """(the `# Title` line and the blank lines after it, the rest) of a body
    that opens with one; ('', body) otherwise."""
    m = re.match(r'^(\s*\n)?(# [^\n]*\n)(\s*\n)*', body)
    if not m:
        return '', body
    return m.group(0), body[m.end():]


def run_story_edit(archive_root: Path, name: str, text: str | None = None,
                   file_path: str | None = None, append: bool = False,
                   dry_run: bool = False) -> Result:
    """Replace the words of a story, or (`append`) add after them.

    The `# Title` line at the top is kept unless the new text opens with its
    own. A story that holds AI marks is not replaced whole (that would drop
    them: use `note` or `edit-note`), and one whose marks are damaged is not
    written at all. A replacement that drops a balanced private fence still
    writes but warns (exit 1)."""
    result = _new_result()
    if (text is None) == (file_path is None):
        return result_fail(result, 'refused', 'give exactly one of --text or --file - the '
                           'words to write, or a file that already holds them.')
    if file_path is not None:
        try:
            new_text = Path(file_path).read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError) as e:
            return result_fail(result, 'refused', f'cannot read {file_path}: {e}.')
    else:
        new_text = str(text)
    if not new_text.strip():
        return result_fail(result, 'refused', 'there is no text to write. Nothing was changed.')
    found = _locate(archive_root, name, result)
    if found is None:
        return result
    path, old = found
    norm = old.replace('\r\n', '\n')
    split = _body_split(norm, path, result)
    if split is None:
        return result
    head, body = split
    new_text = new_text.replace('\r\n', '\n')
    problem = _marks_problem(body) or _marks_problem(new_text)
    if problem:
        return result_fail(result, 'refused', f'{path.name} or the new words hold a damaged AI '
                           f'mark ({problem}), and the site leaves the whole story out until '
                           'it is whole. Fix the mark first. Nothing was written.')
    if append:
        new_body = body.rstrip('\n') + '\n\n' + new_text.strip('\n') + '\n' if body.strip() \
            else '\n' + new_text.strip('\n') + '\n'
        if body.count(_PRIVATE_OPEN) != body.count(_PRIVATE_CLOSE):
            return result_fail(result, 'refused', f'{path.name} has an unclosed <!-- private --> '
                               'marker, so new words could land on the wrong side of it. Add the '
                               'matching <!-- /private --> by hand, then retry. Nothing was '
                               'written.')
    else:
        if 'AI-DRAFT' in body or 'AI-ACCEPTED' in body:
            return result_fail(
                result, 'refused',
                f'{path.name} holds AI marks (a draft the site is still withholding, or prose '
                'you accepted), and replacing the whole story would drop them. Add words with '
                '`fha story note`, change one paragraph with `fha story edit-note`, or accept '
                'the draft first with `fha confirm draft`. Nothing was written.')
        title_block, rest = _title_heading(body)
        if re.match(r'^\s*# ', new_text) or not title_block:
            new_body = '\n' + new_text.strip('\n') + '\n'
        else:
            new_body = title_block + new_text.strip('\n') + '\n'
        if (_PRIVATE_OPEN in body and _PRIVATE_CLOSE in body
                and not (_PRIVATE_OPEN in new_text and _PRIVATE_CLOSE in new_text)):
            result.add('warning', 'The old story had a <!-- private --> section the new text '
                       'does not repeat, so it is dropped. Include it in --text to keep it.')
            result.exit_code = EXIT_WARNINGS
    _balanced(result, new_text, 'The new text')
    return _finish_body(result, path, old, head + '\n' + new_body,
                        'add to the story' if append else 'replace the story',
                        'Added to the story' if append else 'Replaced the story', dry_run)


def run_story_note(archive_root: Path, name: str, text: str, dry_run: bool = False) -> Result:
    """Append one paragraph after everything in a story. Refused when an AI
    mark or a private fence in the story is damaged or unclosed, since the
    paragraph could land on the wrong side of it."""
    result = _new_result()
    if not str(text or '').strip():
        return result_fail(result, 'refused', 'there is no text to add. Nothing was changed.')
    found = _locate(archive_root, name, result)
    if found is None:
        return result
    path, old = found
    norm = old.replace('\r\n', '\n')
    split = _body_split(norm, path, result)
    if split is None:
        return result
    head, body = split
    new_text = str(text).replace('\r\n', '\n')
    problem = _marks_problem(body) or _marks_problem(new_text)
    if problem:
        return result_fail(result, 'refused', f'{path.name} or the new paragraph holds a '
                           f'damaged AI mark ({problem}), and the site leaves the whole story '
                           'out until it is whole. Fix the mark first. Nothing was written.')
    if body.count(_PRIVATE_OPEN) != body.count(_PRIVATE_CLOSE):
        return result_fail(result, 'refused', f'{path.name} has an unclosed <!-- private --> '
                           'marker, so a new paragraph could land on the wrong side of it. Add '
                           'the matching <!-- /private --> by hand, then retry. Nothing was '
                           'written.')
    new_body = (body.rstrip('\n') + '\n\n' + new_text.strip('\n') + '\n') if body.strip() \
        else ('\n' + new_text.strip('\n') + '\n')
    _balanced(result, new_text, 'The new paragraph')
    return _finish_body(result, path, old, head + '\n' + new_body,
                        'add a paragraph to the story', 'Added a paragraph to the story',
                        dry_run)


def _paragraph_spans(body: str) -> list[tuple[int, int]]:
    """Character ranges of each paragraph (a run of non-blank lines) of `body`."""
    spans: list[tuple[int, int]] = []
    pos = 0
    start: int | None = None
    for line in body.split('\n'):
        end = pos + len(line)
        if line.strip():
            if start is None:
                start = pos
            last = end
        elif start is not None:
            spans.append((start, last))
            start = None
        pos = end + 1
    if start is not None:
        spans.append((start, last))
    return spans


def run_story_edit_note(archive_root: Path, name: str, old_text: str, text: str,
                        dry_run: bool = False) -> Result:
    """Rewrite ONE paragraph of a story, named by its exact current words.
    A paragraph that is part of an AI draft, or holds a mark, is refused."""
    result = _new_result()
    if not str(old_text or '').strip():
        return result_fail(result, 'refused', 'no paragraph was named: --old-text was empty.')
    if not str(text or '').strip():
        return result_fail(result, 'refused', 'the replacement text was empty. To remove a '
                           'paragraph, edit the story file itself.')
    found = _locate(archive_root, name, result)
    if found is None:
        return result
    path, old = found
    norm = old.replace('\r\n', '\n')
    split = _body_split(norm, path, result)
    if split is None:
        return result
    head, body = split
    new_text = str(text).replace('\r\n', '\n').strip('\n')
    problem = _marks_problem(body) or _marks_problem(new_text)
    if problem:
        return result_fail(result, 'refused', f'{path.name} or the new paragraph holds a '
                           f'damaged AI mark ({problem}), and the site leaves the whole story '
                           'out until it is whole. Fix the mark first. Nothing was written.')
    spans = _paragraph_spans(body)
    entries = [body[s:e] for s, e in spans]
    index, reason, err = match_log_entry(entries, str(old_text).replace('\r\n', '\n'),
                                         noun='paragraph', where='the story',
                                         file_hint=str(path))
    if index is None:
        result.data['reason'] = reason
        return result_fail(result, 'refused', err)
    start, end = spans[index]
    paragraph = body[start:end]
    in_draft = any(cs < end and start < ce for cs, ce in unaccepted_draft_spans(body))
    if in_draft or 'AI-DRAFT' in paragraph or 'AI-ACCEPTED' in paragraph:
        return result_fail(
            result, 'refused',
            'that paragraph is part of an AI draft (or holds its mark), and a hand edit '
            'inside a draft would be published as if the draft had been accepted. Accept the '
            'draft first with `fha confirm draft`, or change a paragraph outside it. '
            'Nothing was written.')
    if (paragraph.count(_PRIVATE_OPEN) != new_text.count(_PRIVATE_OPEN)
            or paragraph.count(_PRIVATE_CLOSE) != new_text.count(_PRIVATE_CLOSE)):
        result.add('warning', "This edit changes the paragraph's <!-- private --> markers. "
                   'Make sure the private part still opens and closes, or private text '
                   'could publish on a shared export.')
        result.exit_code = EXIT_WARNINGS
    _balanced(result, new_text, 'The new paragraph')
    return _finish_body(result, path, old, head + '\n' + body[:start] + new_text + body[end:],
                        'rewrite one paragraph of the story',
                        'Rewrote one paragraph of the story', dry_run)


# ── new ───────────────────────────────────────────────────────────────────────

def run_story_new(archive_root: Path, *, title: str, name: str | None = None,
                  summary: str | None = None, author: str | None = None,
                  date: str | None = None, text: str | None = None,
                  file_path: str | None = None, people=(), dry_run: bool = False) -> Result:
    """Start a story: `notes/narratives/{slug}.md` with its header (title,
    optional summary, author and date, and today as `created:`) and a title
    line. It is not shared: `fha story set NAME --share true` is a separate,
    deliberate step."""
    result = _new_result()
    title = ' '.join(str(title or '').split())
    if not title:
        return result_fail(result, 'refused', 'a story needs a title: the words it should be '
                           'called. Nothing was written.')
    slug = (name or slugify(title)).strip()
    if slug.lower().endswith('.md'):
        slug = slug[:-3]
    if not _NAME_OK.match(slug):
        return result_fail(result, 'refused', f'{slug!r} cannot be a file name: use lower case '
                           'letters, numbers and hyphens, as in `how-the-hartleys-came`.')
    if text is not None and file_path is not None:
        return result_fail(result, 'refused', 'give --text or --file, not both.')
    body_text = ''
    if file_path is not None:
        try:
            body_text = Path(file_path).read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError) as e:
            return result_fail(result, 'refused', f'cannot read {file_path}: {e}.')
    elif text is not None:
        body_text = str(text)
    body_text = body_text.replace('\r\n', '\n').strip('\n')
    if body_text and _marks_problem(body_text):
        return result_fail(result, 'refused', f'the words hold a damaged AI mark '
                           f'({_marks_problem(body_text)}). Fix it first. Nothing was written.')
    keys: list[str] = [f'title: {yaml_inline(title)}']
    if summary is not None and str(summary).strip():
        one = ' '.join(str(summary).split())
        keys.append(f'summary: {yaml_inline(one)}')
    if author is not None and str(author).strip():
        keys.append(f'author: {yaml_inline(" ".join(str(author).split()))}')
    if date is not None and str(date).strip():
        if not is_valid_edtf(str(date).strip()):
            return result_fail(result, 'refused', f'{date!r} is not a date the archive can '
                               'read. Write the years the story covers like 1868, 1868/1871 '
                               'or 186X. Nothing was written.')
        keys.append(f'date: {yaml_inline(str(date).strip())}')
    links: list[str] = []
    for tok in people:
        for one in str(tok).split(','):
            one = one.strip()
            if not one:
                continue
            if not (is_valid_id(one) and id_type_of(one) == 'P'):
                return result_fail(result, 'refused', f'{one!r} is not a person code. They look '
                                   'like p-2b3c4d5e6f. Nothing was written.')
            link = f'"[[{normalize_id(one)}]]"'
            if f'  - {link}' not in links:
                links.append(f'  - {link}')
    if links:
        keys.append('people:\n' + '\n'.join(links))
    keys.append(f'created: {datetime.date.today().isoformat()}')
    content = '---\n' + '\n'.join(keys) + '\n---\n\n# ' + title + '\n'
    if body_text:
        content += '\n' + body_text + '\n'
    content = convert_written_links('', content, link_writer(archive_root))
    folder = Path(archive_root) / NARRATIVES_REL
    path = folder / f'{slug}.md'
    result.data.update(name=slug, path=str(path))
    if path.exists() or any(p.stem.lower() == slug.lower() for p in narrative_paths(archive_root)):
        return result_fail(result, 'refused', f'There is already a story called {slug!r}. '
                           'Choose another name with --name, or change that one with '
                           '`fha story edit`. Nothing was written.')
    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] Would start the story {slug!r} at {path}:')
        for line in content.rstrip('\n').split('\n'):
            result.add('info', f'+{line}')
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result
    try:
        folder.mkdir(parents=True, exist_ok=True)
        write_text_exact_atomic(path, content)
    except OSError as e:
        return result_fail(result, 'refused', f'cannot write {path}: {e}.')
    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', f'Started the story {slug!r}: {path}', path=path)
    result.add('info', 'It is not on the shared site yet. To share it, say so on purpose '
               f'with `{_cmd("story", "set", slug, "--share", "true")}`.')
    result.add('info', f'To undo: delete {path} (nothing else was written).')
    return result


# ── set: one header setting ───────────────────────────────────────────────────

_SETTABLE = ('title', 'summary', 'author', 'date', 'created', 'share', 'restricted')


def _words(value: object) -> str:
    return '(none)' if value in (None, '') else str(value)


def _story_links_note(path: Path) -> list[str]:
    """Who and what the story links, for the owner's yes on `--share true`."""
    info = read_narrative(path)
    lines: list[str] = []
    for key, label in (('people', 'people'), ('places', 'places'), ('events', 'events')):
        refs = info.get(key) or []
        if refs:
            lines.append(f'It links {len(refs)} {label}: ' + ', '.join(str(r) for r in refs))
    if not lines:
        lines.append('It links no people, places or events.')
    lines.append('On the shared site a linked living or restricted person reads as [Living '
                 'Person] or [Restricted Person], and is left off its lists. A name typed in '
                 'the story\'s own words is published as written; the private fence '
                 '(<!-- private -->) is the way to keep a sentence about someone living off '
                 'the page.')
    return lines


def run_story_set(archive_root: Path, name: str, *, setting: str, value: str | None,
                  dry_run: bool = False) -> Result:
    """Change one header setting of a story: title, summary, author, date,
    created, share or restricted; or take one out (`value=None`, summary,
    author, date, share, created only). `restricted` is a privacy change and
    says so. `data`: {'status': 'ok'|'already'|'dry-run'|'not-found'|'refused',
    'name', 'path', 'old', 'new'}."""
    result = Result(data={'status': None, 'name': None, 'path': None, 'old': None, 'new': None})
    if setting not in _SETTABLE:
        return result_fail(result, 'refused', f'{setting!r} is not a setting this changes: '
                           + ', '.join(_SETTABLE) + '. The links (people, places, events) are '
                           'part of the story file.')
    found = _locate(archive_root, name, result)
    if found is None:
        return result
    path, text = found
    info = read_narrative(path)
    before = info.get('meta')
    if not before:
        return result_fail(result, 'refused', f'{path.name} has no readable header, so there '
                           'is nothing safe to change. Open it and fix the top lines by hand, '
                           'then retry. Nothing was written.')
    slug = path.stem
    shown_title = info.get('title') or slug
    label = f'{slug} ({shown_title})'
    verb = _cmd('story', 'set', slug)
    raw_old = before.get(setting)

    def old_words() -> str:
        return _words(raw_old if raw_old is not None else None)

    undo_flag = f'--{setting}'
    if value is None:
        if setting in ('title', 'restricted'):
            return result_fail(result, 'refused', f'a story always has a {setting}; give a new '
                               'one instead. Nothing was changed.')
        if setting not in before:
            result.data['status'] = 'already'
            result.add('info', f'{label} has no {setting}: nothing to take off.')
            return result
        shown_old = str(raw_old).lower() if isinstance(raw_old, bool) else raw_old
        undo = (f'{verb} {undo_flag} {shell_quote(str(shown_old))}'
                if isinstance(raw_old, (str, int, float, bool)) else None)
        edit = FieldEdit(None, _words(shown_old), '(none)', undo, expected=None)
        edit_frontmatter_field(path, text, before, setting, edit, order=NARRATIVE_KEY_ORDER,
                               label=label, noun=setting, dry_run=dry_run, result=result)
        return _after_set(result, setting, path, off=True, value=None, dry_run=dry_run,
                          before=before)

    raw = str(value)
    if setting == 'share':
        word = raw.strip().lower()
        if word not in ('true', 'false'):
            return result_fail(result, 'refused', '--share takes true or false. Nothing was '
                               'changed.')
        flag = word == 'true'
        if raw_old is flag:
            result.data['status'] = 'already'
            result.add('info', f'{label} is already `share: {word}`: nothing to change.')
            return result
        undo = f'{verb} --share {"false" if flag else "true"}'
        old_share = ('true' if raw_old is True else 'false' if raw_old is False
                     else _words(raw_old) if 'share' in before else 'not set (not shared)')
        edit = FieldEdit([f'share: {word}'], old_share, word, undo, expected=flag)
        edit_frontmatter_field(path, text, before, 'share', edit, order=NARRATIVE_KEY_ORDER,
                               label=label, noun='sharing', dry_run=dry_run, result=result)
        return _after_set(result, setting, path, off=not flag, value=word, dry_run=dry_run,
                          before=before)
    if setting == 'restricted':
        word = raw.strip().lower()
        if word not in ('true', 'false'):
            return result_fail(result, 'refused', '--restricted takes true or false. Nothing '
                               'was changed.')
        off = word == 'false'
        redo = f'{verb} --restricted {word}'
        kind, plan = restricted_field_plan(
            before, off=off, noun='story', redo_command=f'{verb} --restricted false',
            undo_command=f'{verb} --restricted {"true" if off else "false"}')
        if kind == 'refused':
            return result_fail(result, 'refused', f'{label}: {plan}')
        if kind == 'already':
            result.data['status'] = 'already'
            result.add('info', f'{label} is {plan}')
            return result
        edit_frontmatter_field(path, text, before, 'restricted', plan, order=NARRATIVE_KEY_ORDER,
                               label=label, noun='restricted', dry_run=dry_run, result=result)
        if result.data['status'] in ('ok', 'dry-run'):
            for line in restricted_site_note(off=off, noun='story', dry_run=dry_run):
                result.add('info', line)
        return result

    clean = ' '.join(raw.split())
    if not clean:
        return result_fail(result, 'refused', f'{setting} cannot be empty: give the words, or '
                           f'use `--unset {setting}` to take it off. Nothing was changed.')
    if setting == 'date' and not is_valid_edtf(clean):
        return result_fail(result, 'refused', f'{clean!r} is not a date the archive can read. '
                           'Write the years the story covers like 1868, 1868/1871 or 186X. '
                           'Nothing was changed.')
    if setting == 'created':
        try:
            datetime.date.fromisoformat(clean)
        except ValueError:
            return result_fail(result, 'refused', f'{clean!r} is not a day. Write it like '
                               '2026-12-04. Nothing was changed.')
        if not _DAY_RE.match(clean):
            return result_fail(result, 'refused', f'{clean!r} is not a day. Write it like '
                               '2026-12-04. Nothing was changed.')
    old_text = str(raw_old).strip() if isinstance(raw_old, (str, int, float)) else (
        raw_old.isoformat() if isinstance(raw_old, datetime.date) else None)
    if old_text == clean:
        result.data['status'] = 'already'
        result.add('info', f'{label} already has this {setting}: nothing to change.')
        return result
    line = f'{setting}: {clean}' if setting == 'created' else f'{setting}: {yaml_inline(clean)}'
    undo = (f'{verb} {undo_flag} {shell_quote(old_text)}' if old_text
            else f'{verb} --unset {setting}')
    # A bare `created: 2026-12-04` reads back as a date, as every record's does.
    expected = datetime.date.fromisoformat(clean) if setting == 'created' else clean
    edit = FieldEdit([line], old_text or '(none)', clean, undo, expected=expected)
    edit_frontmatter_field(path, text, before, setting, edit, order=NARRATIVE_KEY_ORDER,
                           label=label, noun=setting, dry_run=dry_run, result=result)
    if result.data['status'] == 'ok' and setting == 'title':
        result.add('info', 'The `# ` heading in the story\'s own words keeps its old words; '
                   'change that line with `fha story edit-note` if you want them to match.')
    return _after_set(result, setting, path, off=False, value=clean, dry_run=dry_run,
                      before=before)


def _after_set(result: Result, setting: str, path: Path, *, off: bool, value: str | None,
               dry_run: bool, before: dict | None = None) -> Result:
    if setting == 'share' and result.data.get('status') in ('ok', 'dry-run'):
        before = before or {}
        was_shared = before.get('share') is True
        marker = before.get('restricted')
        held_back = marker not in (None, False, '', 'false')
        if value == 'true':
            if held_back:
                result.add('warning', 'This story is restricted, so it stays home whatever '
                           '`share:` says: it is not on the shared site. Lift that first with '
                           f'`{_cmd("story", "set", path.stem, "--restricted", "false")}` '
                           'if you want it shared.')
            else:
                for line in _story_links_note(path):
                    result.add('info', line)
                result.add('info', 'A shared story is a quick build (`fha site`), and a lint run '
                           'names anything in it you may want to keep private (`fha lint`).')
        elif was_shared:
            result.add('info', 'The shared site you built earlier still has its page until '
                       'it is rebuilt. Run `fha site --full` before you share it again.')
    return result


# ── CLI ───────────────────────────────────────────────────────────────────────

def _emit(result: Result) -> int:
    for msg in result.messages:
        stream = sys.stderr if msg.level == 'error' else sys.stdout
        prefix = 'ERROR: ' if msg.level == 'error' else ''
        print(f'{prefix}{msg.text}', file=stream)
    return result.exit_code


def _emit_write(command: str, args: argparse.Namespace, archive_root, result: Result) -> int:
    return _emit(index_after_write(result, archive_root, command=command,
                                   dry_run=bool(getattr(args, 'dry_run', False))))


def _root(args: argparse.Namespace, verb: str) -> Path | None:
    return resolve_root_arg(args, command=f'fha story {verb}')


def _cmd_new(args: argparse.Namespace) -> int:
    root = _root(args, 'new')
    if root is None:
        return EXIT_FAILURE
    return _emit_write('fha story new', args, root, run_story_new(
        root, title=args.title, name=args.name, summary=args.summary, author=args.author,
        date=args.date, text=args.text, file_path=args.file, people=args.person or (),
        dry_run=bool(args.dry_run)))


def _cmd_edit(args: argparse.Namespace) -> int:
    root = _root(args, 'edit')
    if root is None:
        return EXIT_FAILURE
    return _emit_write('fha story edit', args, root, run_story_edit(
        root, args.name, text=args.text, file_path=args.file, append=bool(args.append),
        dry_run=bool(args.dry_run)))


def _cmd_note(args: argparse.Namespace) -> int:
    root = _root(args, 'note')
    if root is None:
        return EXIT_FAILURE
    return _emit_write('fha story note', args, root, run_story_note(
        root, args.name, args.text, dry_run=bool(args.dry_run)))


def _cmd_edit_note(args: argparse.Namespace) -> int:
    root = _root(args, 'edit-note')
    if root is None:
        return EXIT_FAILURE
    return _emit_write('fha story edit-note', args, root, run_story_edit_note(
        root, args.name, args.old_text, args.text, dry_run=bool(args.dry_run)))


def _cmd_set(args: argparse.Namespace) -> int:
    root = _root(args, 'set')
    if root is None:
        return EXIT_FAILURE
    chosen = [(s, getattr(args, s)) for s in _SETTABLE if getattr(args, s, None) is not None]
    unset = getattr(args, 'unset', None)
    if len(chosen) + (1 if unset else 0) != 1:
        print('ERROR: change one setting at a time, so a refusal never leaves half a change: '
              'for example `fha story set NAME --share true`, or `--unset summary`.',
              file=sys.stderr)
        return EXIT_FAILURE
    if unset:
        if unset not in _SETTABLE:
            print(f'ERROR: {unset!r} is not a setting: ' + ', '.join(_SETTABLE) + '.',
                  file=sys.stderr)
            return EXIT_FAILURE
        setting, value = unset, None
    else:
        setting, value = chosen[0]
    return _emit_write('fha story set', args, root, run_story_set(
        root, args.name, setting=setting, value=value, dry_run=bool(args.dry_run)))


_CLI_DESCRIPTION = """\
Write down a family story, and say when it goes on the family site.

  fha story new --title "How the Hartleys came to Fairview" --date 1868/1871
  fha story edit NAME --text "..." | --file PATH [--append]
  fha story note NAME --text "..."
  fha story edit-note NAME --old-text "..." --text "..."
  fha story set NAME --title "..." | --summary "..." | --author "..." | --date 1868 |
                     --share true | --restricted true | --unset summary

NAME is the story's file name without .md. A new story is not shared until you
say so with `set --share true`. Every verb previews with --dry-run. `new` and
`set` print the command that undoes the write; `edit`, `note` and `edit-note`
show what changed, and the old words come back by running the verb again with
them. Words under an AI draft mark are never rewritten by these commands."""


def _common(p: argparse.ArgumentParser, *, suppress_root: bool) -> None:
    if suppress_root:
        p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                       help='Archive root (auto-detected if omitted).')
    else:
        p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    p.add_argument('--dry-run', action='store_true', dest='dry_run',
                   help='Preview the change without writing.')


def _add_subcommands(sub: argparse._SubParsersAction, *, suppress_root: bool) -> None:
    n = sub.add_parser('new', help='Start a story in notes/narratives/.',
                       description='Start a story. It is not shared until `set --share true`.')
    n.add_argument('--title', required=True, help="The story's name.")
    n.add_argument('--name', metavar='SLUG', help='File name without .md (default: from the title).')
    n.add_argument('--summary', metavar='TEXT', help='One sentence about the story.')
    n.add_argument('--author', metavar='TEXT', help='Who wrote it: a name, or a [[p-...]] link.')
    n.add_argument('--date', metavar='EDTF', help='The years it covers, e.g. 1868/1871.')
    n.add_argument('--person', metavar='P-ID', action='append',
                   help='Someone the story is about (repeat, or comma list); written to people:.')
    n.add_argument('--text', metavar='TEXT', help='The first words of the story.')
    n.add_argument('--file', metavar='PATH', help='A file holding the first words.')
    _common(n, suppress_root=suppress_root)
    n.set_defaults(func=_cmd_new)

    e = sub.add_parser('edit', help="Replace or add to a story's words.")
    e.add_argument('name', metavar='NAME', help='The story (file name without .md).')
    e.add_argument('--text', metavar='TEXT', help='The words to write.')
    e.add_argument('--file', metavar='PATH', help='A file holding the words.')
    e.add_argument('--append', action='store_true', help='Add at the end instead of replacing.')
    _common(e, suppress_root=suppress_root)
    e.set_defaults(func=_cmd_edit)

    nt = sub.add_parser('note', help='Add one paragraph at the end of a story.')
    nt.add_argument('name', metavar='NAME')
    nt.add_argument('--text', metavar='TEXT', required=True, help='The paragraph to add.')
    _common(nt, suppress_root=suppress_root)
    nt.set_defaults(func=_cmd_note)

    en = sub.add_parser('edit-note', help='Rewrite one paragraph of a story.')
    en.add_argument('name', metavar='NAME')
    en.add_argument('--old-text', metavar='TEXT', required=True, dest='old_text',
                    help="The paragraph's current words, exactly.")
    en.add_argument('--text', metavar='TEXT', required=True, help='The corrected paragraph.')
    _common(en, suppress_root=suppress_root)
    en.set_defaults(func=_cmd_edit_note)

    st = sub.add_parser('set', help="Change one setting at the top of a story.",
                        description='Change one setting at a time: title, summary, author, '
                                    'date, created, share, restricted, or --unset one.')
    st.add_argument('name', metavar='NAME')
    st.add_argument('--title', metavar='TEXT')
    st.add_argument('--summary', metavar='TEXT', help='One sentence.')
    st.add_argument('--author', metavar='TEXT')
    st.add_argument('--date', metavar='EDTF', help='The years it covers, e.g. 1868/1871.')
    st.add_argument('--created', metavar='YYYY-MM-DD', help='The day it was written down.')
    st.add_argument('--share', metavar='true|false',
                    help='true gives it a page on the shared site; says who it links first.')
    st.add_argument('--restricted', metavar='true|false',
                    help='true keeps it out of every public output (a privacy change).')
    st.add_argument('--unset', metavar='SETTING',
                    help='Take one setting out (summary, author, date, created or share).')
    _common(st, suppress_root=suppress_root)
    st.set_defaults(func=_cmd_set)


def _group_help(parser: argparse.ArgumentParser):
    def _cmd_help(_args: argparse.Namespace) -> int:
        parser.print_help()
        return 2
    return _cmd_help


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Register 'story' onto the main fha parser."""
    p = subs.add_parser(
        'story',
        help='Write a family story: new, edit, note, edit-note, set',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    sub = p.add_subparsers(dest='story_command', metavar='SUBCOMMAND')
    _add_subcommands(sub, suppress_root=True)
    p.set_defaults(func=_group_help(p))
    return p


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='fha story', description=_CLI_DESCRIPTION,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='story_command', metavar='SUBCOMMAND')
    _add_subcommands(sub, suppress_root=False)
    parser.set_defaults(func=_group_help(parser))
    args = parser.parse_args(argv)
    return args.func(args) or 0


if __name__ == '__main__':
    sys.exit(_standalone_main())
