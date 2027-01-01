"""`fha site set`, `fha site unset` and `fha site set --list`: change the site's
settings in `fha.yaml` without opening the file (TOOLING §12, "Site settings").

An owner who wants "the banner photo kept lower down" or "no search box" gains
a plain command that checks the setting's name and value before anything is
written, keeps every comment and blank line in `fha.yaml`, and says in words
what it changed and how to put it back.

This module holds the one list of the settings the site build reads
(`SETTINGS`), used here to check what is typed and by `fha lint` (W206) to flag
a misspelt name in the file. `tests/test_site_settings.py` fails when
`tools/site.py` reads a `site:` setting this list lacks, so the two cannot drift.

The write is a line edit, never a YAML round trip: only the lines named change.
The new text is read back as YAML before it replaces the file, and a result that
does not read as the old settings plus the one change is refused.
"""
from __future__ import annotations

import copy
import re
import sys
from pathlib import Path

import yaml

from _lib import (
    HOME_SECTIONS, home_section_suggest, home_section_words,
    SITE_SETTING_BY_NAME as BY_NAME, SITE_SETTINGS as SETTINGS, SiteSetting as Setting, site_setting_clean_name as clean_name,
    site_setting_suggest as suggest, site_setting_unknown_keys as unknown_keys, site_setting_hint,
    EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, fha_launcher, find_person_record_path,
    find_source_record_path, flag_true, normalize_id, read_record, read_text_exact,
    reapply_newline, resolve_root_arg, shell_quote, to_undo, write_text_exact_atomic, yaml_inline,
)


class SettingError(Exception):
    """A request the tool refuses, in words an owner can act on."""


_PICTURE_WORKERS_LIMIT = 61
# The part of the banner photo kept in view: the same words the build allows
# (`site._HERO_FOCUS_RE`; a test compares the two).
_FOCUS_WORD = r'(?:left|right|center|top|bottom|\d{1,3}(?:\.\d+)?%)'
_FOCUS_RE = re.compile(rf'^{_FOCUS_WORD}(?:\s+{_FOCUS_WORD})?$', re.I)


# ── Checking names and values ─────────────────────────────────────────────

def check_name(raw: str) -> Setting:
    word = clean_name(raw)
    if word in BY_NAME:
        return BY_NAME[word]
    near = suggest(raw)
    hint = (' Did you mean ' + ' or '.join(f'`{n}`' for n in near) + '?') if near else ''
    raise SettingError(f'"{raw}" is not a setting the site reads.{hint} '
                       'Run `fha site set --list` to see them all.')


_TRUE = ('true', 'yes', 'on')
_FALSE = ('false', 'no', 'off')


def _whole(raw: str, setting: Setting) -> int:
    text = raw.strip()
    if not (text.isascii() and text.isdigit()):
        raise SettingError(f'{setting.name} must be a whole number, not "{raw}".')
    value = int(text)
    if setting.choices:
        if value not in setting.choices:
            allowed = ', '.join(str(c) for c in setting.choices)
            raise SettingError(f'{setting.name} can be {allowed}, not {value}.')
    elif value < setting.low or (setting.high is not None and value > setting.high):
        span = (f'{setting.low} to {setting.high}' if setting.high is not None
                else f'{setting.low} or more')
        raise SettingError(f'{setting.name} must be a whole number from {span}, not {value}.')
    return value


def check_value(setting: Setting, raw: str, archive_root: Path | None = None,
                find_picture=None) -> tuple[object, list[str]]:
    """The value to write for what was typed, and any cautions to print.
    Raises SettingError (what is wrong and what is allowed) when it cannot be used."""
    cautions: list[str] = []
    text = str(raw).strip()
    kind = setting.kind
    if kind == 'group':
        raise SettingError(f'`{setting.name}` has several parts, so set one of them: '
                           + ', '.join(f'`{s.name}`' for s in SETTINGS if s.kind != 'group'
                                       and s.name.startswith(setting.name + '.'))
                           + '.')
    if kind == 'bool':
        word = text.lower()
        if word in _TRUE:
            return True, cautions
        if word in _FALSE:
            return False, cautions
        raise SettingError(f'{setting.name} is on or off: write true or false, not "{raw}".')
    if kind == 'whole':
        return _whole(text, setting), cautions
    if kind == 'workers':
        if text.lower() == 'auto':
            return 'auto', cautions
        value = _whole(text, Setting(setting.name, 'whole', '', '', low=1, high=_PICTURE_WORKERS_LIMIT))
        return value, cautions
    if kind == 'choice':
        word = text.lower()
        if word not in setting.choices:
            raise SettingError(f'{setting.name} can be ' + ', '.join(setting.choices)
                               + f', not "{raw}".')
        if setting.name == 'photos' and word == 'all':
            cautions.append(
                'Note: with `photos: all` the shared site shows every photo that has a place '
                'on it, whether or not you marked it for the site. Living people and private '
                'records are still left out.')
        return word, cautions
    if kind == 'focus':
        if not _FOCUS_RE.match(text):
            raise SettingError(
                'hero.focus is one or two of left, right, center, top, bottom or a percentage, '
                f'for example "center 30%" or "left top", not "{raw}".')
        return text, cautions
    if kind == 'digits':
        if not (text.isascii() and text.isdigit()):
            raise SettingError(
                'ancestry_tree is the number of your tree on Ancestry: only digits, from the '
                f'address after /tree/, not "{raw}".')
        return text, cautions
    if kind == 'email':
        if not re.fullmatch(r'[^@\s<>"]+@[^@\s<>"]+\.[^@\s<>"]+', text):
            raise SettingError(f'"{raw}" does not look like an email address. '
                               'Write it like name@example.com.')
        cautions.append(
            'Note: anyone with a copy of the site can read this address. A separate address '
            'made for the purpose is wiser than your everyday one.')
        return text, cautions
    if kind == 'albums':
        names = [n.strip() for n in text.split(',') if n.strip()]
        if not names:
            raise SettingError('albums needs at least one album name, separated by commas. '
                               'To remove the setting, use `fha site unset albums`.')
        cautions.append(
            'Note: the shared site will show every photo marked with one of these ALBUM: names. '
            'Living people and private records are still left out.')
        return names, cautions
    if kind == 'sections':
        names = home_section_words(text) or []
        every = ', '.join(HOME_SECTIONS)
        if not names:
            raise SettingError(f'{setting.name} needs at least one section, separated by commas: '
                               f'{every}. To have them all in the usual order, use '
                               f'`fha site unset {setting.name}`.')
        for name in names:
            if name not in HOME_SECTIONS:
                near = home_section_suggest(name)
                hint = (' Did you mean ' + ' or '.join(f'`{n}`' for n in near) + '?') if near else ''
                raise SettingError(f'The home page has no section "{name}".{hint} '
                                   f'It can have: {every}.')
        left = [name for name in HOME_SECTIONS if name not in names]
        if left:
            cautions.append('Left off the home page: ' + ', '.join(left) + '.')
        return names, cautions
    if kind == 'person':
        if not text:
            raise SettingError(f'{setting.name} needs a person number (p-...).')
        pid = normalize_id(text)
        if not pid.lower().startswith('p-'):
            raise SettingError(f'{setting.name} needs a person number like p-1a2b3c4d5e, '
                               f'not "{raw}".')
        if archive_root is not None:
            path = find_person_record_path(archive_root, pid)
            if path is None:
                raise SettingError(f'There is no person {pid} in this archive. Check the number, '
                                   'or use `fha find` to look the person up.')
            if setting.name == 'featured_person':
                try:
                    meta = read_record(path)['meta']
                except Exception:  # noqa: BLE001 - a warning is optional
                    meta = {}
                if flag_true(meta.get('living')):
                    cautions.append(f'Note: {pid} is marked as living, so the site will pass '
                                    'over them and feature no one.')
                elif str(meta.get('restricted') or '').strip().lower() in ('true', 'yes', '1',
                                                                          'by-request'):
                    cautions.append(f'Note: {pid} is marked private, so the site will pass '
                                    'over them and feature no one.')
        return pid.lower(), cautions
    if kind == 'picture':
        if not text:
            raise SettingError('hero.image needs a source number (s-...) or a photo file name.')
        if archive_root is not None:
            ref = text.replace('\\', '/')
            if re.fullmatch(r'[sS]-[0-9a-zA-Z]+', ref):
                if find_source_record_path(archive_root, normalize_id(ref)) is None:
                    raise SettingError(f'There is no source {ref} in this archive, so there is '
                                       'no photo for the banner. Check the number.')
            elif find_picture is not None and find_picture(ref) is None:
                raise SettingError(
                    f'I could not find a photo named "{ref}". Give its source number (s-...), '
                    'or its file name as it appears in your photo folder.')
        return text, cautions
    if kind == 'text':
        if not text:
            raise SettingError(f'{setting.name} cannot be empty. To remove the setting, '
                               f'use `fha site unset {setting.name}`.')
        if '\n' in text or '\r' in text:
            raise SettingError(f'{setting.name} must be on one line.')
        return text, cautions
    raise SettingError(f'{setting.name} cannot be set from here.')  # pragma: no cover


def render(value) -> str:
    """A value as the line in `fha.yaml` writes it."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return '[' + ', '.join(yaml_inline(str(v)) for v in value) + ']'
    return yaml_inline(str(value))


def show(value) -> str:
    """A value as it reads in a sentence."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, list):
        return ', '.join(str(v) for v in value)
    return str(value)


# ── Editing the lines ─────────────────────────────────────────────────────

_KEY_RE = re.compile(r'^(?P<indent> *)(?P<key>[A-Za-z0-9_-]+):(?P<rest>(?:[ \t].*)?)$')


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(' '))


def _skippable(line: str) -> bool:
    s = line.strip()
    return not s or s.startswith('#')


def _split_comment(rest: str) -> tuple[str, str]:
    """Split what follows a key's colon into its value and its trailing comment
    (kept with its leading spaces). A `#` inside quotes is not a comment."""
    quote = ''
    for i, ch in enumerate(rest):
        if quote:
            if ch == quote:
                quote = ''
            elif ch == '\\' and quote == '"':
                continue
            continue
        if ch in '"\'':
            if i == 0 or rest[i - 1] in ' \t[{,':
                quote = ch
        elif ch == '#' and (i == 0 or rest[i - 1] in ' \t'):
            head = rest[:i].rstrip()
            return head.strip(), rest[len(head):]
    return rest.strip(), ''


def _end_of(lines: list[str], i: int, limit: int | None = None) -> int:
    """One past the last line that belongs to the key on line `i`: its more
    indented lines, not the comments and blank lines after the last of them."""
    limit = len(lines) if limit is None else limit
    parent = _indent(lines[i])
    last = i
    for j in range(i + 1, limit):
        if _skippable(lines[j]):
            continue
        if _indent(lines[j]) <= parent:
            break
        last = j
    return last + 1


def _child_indent(lines: list[str], i: int, end: int, default: int) -> int:
    for j in range(i + 1, end):
        if not _skippable(lines[j]):
            return _indent(lines[j])
    return default


def _find_key(lines: list[str], start: int, end: int, indent: int, key: str) -> int | None:
    for j in range(start, end):
        m = _KEY_RE.match(lines[j])
        if m and len(m.group('indent')) == indent and m.group('key') == key:
            return j
    return None


def _empty_value(value: str) -> bool:
    return value in ('', '~', 'null', 'Null', 'NULL', '{}')


def _keep_comments(lines: list[str], k: int, end: int, name: str) -> None:
    """Refuse to replace or remove a setting that spans lines when a comment
    sits inside it: the comment would be lost, and the YAML check cannot see
    a comment go."""
    for j in range(k + 1, end):
        if lines[j].strip().startswith('#'):
            raise SettingError(
                f'{name} has a comment of yours inside it (line {j + 1} of fha.yaml: '
                f'"{lines[j].strip()}"), and changing it here would lose that comment. '
                'Make this change by hand in fha.yaml, or move the comment out first.')


def edit_lines(text: str, parts: tuple[str, ...], new_value, remove: bool = False) -> str:
    """`text` (the whole of fha.yaml) with `site:` `parts` set to `new_value`, or
    taken out when `remove`. Only the lines named change."""
    nl = '\r\n' if '\r\n' in text else '\n'
    body = text.replace('\r\n', '\n')
    lines = body.split('\n')
    if body.endswith('\n'):
        lines.pop()

    site = None
    for j, line in enumerate(lines):
        m = _KEY_RE.match(line)
        if m and not m.group('indent') and m.group('key') == 'site':
            site = j
            break
    if site is None:
        if remove:
            return text
        if lines and lines[-1].strip():
            lines.append('')
        lines.append('site:')
        site = len(lines) - 1
    value, comment = _split_comment(_KEY_RE.match(lines[site]).group('rest'))
    if not _empty_value(value):
        raise SettingError(
            '`site:` in fha.yaml is written on one line, which this command does not edit. '
            'Write its settings on lines of their own under `site:`, then run it again.')
    if value:                                   # `site: {}` or `site: ~`
        lines[site] = 'site:' + comment
    end = _end_of(lines, site)
    ci = _child_indent(lines, site, end, 2)

    def put(at: int, indent: int, key: str, val) -> None:
        lines.insert(at, f'{" " * indent}{key}: {render(val)}')

    top = parts[0]
    k = _find_key(lines, site + 1, end, ci, top)
    if len(parts) == 1:
        if k is None:
            if not remove:
                put(end, ci, top, new_value)
        else:
            old_end = _end_of(lines, k, end)
            _keep_comments(lines, k, old_end, top)
            if remove:
                del lines[k:old_end]
            else:
                _value, trailing = _split_comment(_KEY_RE.match(lines[k]).group('rest'))
                lines[k:old_end] = [f'{" " * ci}{top}: {render(new_value)}{trailing}']
    elif top != 'hero':
        _edit_part(lines, site, end, ci, parts, new_value, remove)
    else:
        part = parts[1]
        if k is None:
            if remove:
                return _finish(lines, nl)
            lines.insert(end, f'{" " * ci}{top}:')
            k = end
            hero_end = k + 1
        else:
            hero_end = _end_of(lines, k, end)
        value, trailing = _split_comment(_KEY_RE.match(lines[k]).group('rest'))
        if value and not _empty_value(value):
            if value.startswith('{') or value.startswith('['):
                raise SettingError(
                    f'`{top}:` in fha.yaml is written on one line, which this command does not '
                    f'edit. Write its parts on lines of their own, then run it again.')
            # A bare photo name (`hero: photo.jpg`): keep it, as the banner's image.
            if remove and part == 'image':
                del lines[k:hero_end]
                return _finish(lines, nl)
            lines[k:hero_end] = [f'{" " * ci}{top}:{trailing}', f'{" " * (ci + 2)}image: {value}']
            hero_end = k + 2
        elif value:                              # `hero: {}`
            lines[k] = f'{" " * ci}{top}:{trailing}'
        hi = _child_indent(lines, k, hero_end, ci + 2)
        pk = _find_key(lines, k + 1, hero_end, hi, part)
        if pk is None:
            if not remove:
                put(hero_end, hi, part, new_value)
        else:
            old_end = _end_of(lines, pk, hero_end)
            _keep_comments(lines, pk, old_end, f'{top}.{part}')
            if remove:
                del lines[pk:old_end]
            else:
                _v, trailing_part = _split_comment(_KEY_RE.match(lines[pk]).group('rest'))
                lines[pk:old_end] = [f'{" " * hi}{part}: {render(new_value)}{trailing_part}']
        if remove:
            new_end = _end_of(lines, k, len(lines))
            if all(_skippable(ln) for ln in lines[k + 1:new_end]):
                del lines[k:new_end]
    return _finish(lines, nl)


def _edit_part(lines: list[str], above: int, end: int, indent: int, parts: tuple[str, ...],
               new_value, remove: bool) -> None:
    """Set or take out a part of a part (`home: headings: places:`), however
    deep. `above` is the line of the block it is in, which ends before `end`
    and whose own lines stand at `indent`. A block left with nothing in it
    goes too. (`hero:` is not done here: it may be a bare photo name.)"""
    key = parts[0]
    k = _find_key(lines, above + 1, end, indent, key)
    if k is None:
        if remove:
            return
        for deeper, name in enumerate(parts):
            value = f' {render(new_value)}' if deeper == len(parts) - 1 else ''
            lines.insert(end + deeper, f'{" " * (indent + 2 * deeper)}{name}:{value}')
        return
    key_end = _end_of(lines, k, end)
    value, trailing = _split_comment(_KEY_RE.match(lines[k]).group('rest'))
    if len(parts) == 1:
        _keep_comments(lines, k, key_end, key)
        lines[k:key_end] = [] if remove else [f'{" " * indent}{key}: {render(new_value)}{trailing}']
        return
    if not _empty_value(value):
        raise SettingError(
            f'`{key}:` in fha.yaml is written on one line, which this command does not '
            'edit. Write its parts on lines of their own, then run it again.')
    if value:                                    # `home: {}`
        lines[k] = f'{" " * indent}{key}:{trailing}'
    before = len(lines)
    _edit_part(lines, k, key_end, _child_indent(lines, k, key_end, indent + 2), parts[1:],
               new_value, remove)
    key_end += len(lines) - before
    if remove and all(_skippable(line) for line in lines[k + 1:key_end]):
        _keep_comments(lines, k, key_end, key)
        del lines[k:key_end]


def _finish(lines: list[str], nl: str) -> str:
    out = '\n'.join(lines) + '\n'
    return out.replace('\n', nl) if nl != '\n' else out


# ── Reading what is there ─────────────────────────────────────────────────

def _lookup(site_cfg: dict, parts: tuple[str, ...]):
    cur = site_cfg
    for p in parts:
        if not isinstance(cur, dict) or p not in cur:
            return None
        cur = cur[p]
    return cur


def _expected(data: dict, parts: tuple[str, ...], value, remove: bool) -> dict:
    """The settings `fha.yaml` should read as after the change."""
    out = copy.deepcopy(data)
    site = out.get('site')
    if not isinstance(site, dict):
        site = {}
        out['site'] = site
    if parts[0] != 'hero' or len(parts) == 1:
        blocks = [site]                          # each block the setting is in, outermost first
        for part in parts[:-1]:
            if not isinstance(blocks[-1].get(part), dict):
                blocks[-1][part] = {}
            blocks.append(blocks[-1][part])
        if not remove:
            blocks[-1][parts[-1]] = value
            return out
        blocks[-1].pop(parts[-1], None)
        for block, part in reversed(list(zip(blocks, parts[:-1]))):
            if not block[part]:
                del block[part]
        return out
    hero = site.get(parts[0])
    if isinstance(hero, str) and hero.strip():
        hero = {'image': hero}
    elif not isinstance(hero, dict):
        hero = {}
    if remove:
        hero.pop(parts[1], None)
        if hero:
            site[parts[0]] = hero
        else:
            site.pop(parts[0], None)
    else:
        hero[parts[1]] = value
        site[parts[0]] = hero
    return out


def _sameish(a, b) -> bool:
    """Two parsed files read the same, ignoring a `site:` left empty."""
    def norm(d):
        d = dict(d)
        if d.get('site') in (None, {}):
            d.pop('site', None)
        return d
    return norm(a) == norm(b)


class _NoDuplicateKeys(yaml.SafeLoader):
    """Reads YAML but refuses a key written twice in one mapping (YAML would
    quietly keep the last), which is what a key the line editor could not see
    (`"archive_name": A`, `search : false`) would become after an insert."""


def _no_duplicates(loader, node, deep=False):
    seen = set()
    for key_node, _value in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.YAMLError(f'{key} is written twice')
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


_NoDuplicateKeys.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicates)


def _parts_held(group: Setting, old) -> list[tuple[str, object]]:
    """What a whole group held (`hero`, `home`), as settings that `fha site set` can put back."""
    if group.name == 'hero' and isinstance(old, str):
        return [('hero.image', old)]
    held = []
    for s in SETTINGS:
        if s.kind != 'group' and s.name.startswith(group.name + '.'):
            value = _lookup(old, tuple(s.name[len(group.name) + 1:].split('.')))
            if value is not None:
                held.append((s.name, value))
    return held


def _undo_line(lead: str, name: str, old) -> str:
    """The command that puts `old` back. An album name with a comma in it cannot
    be typed to `set albums` (commas separate names there), so for that the line
    to write by hand is shown instead of a command that would write two albums.
    A `home.sections` that `set` would refuse (an empty list, a misspelt name)
    goes back with `fha undo`."""
    if name == 'home.sections':
        words = home_section_words(old)
        if not words or any(word not in HOME_SECTIONS for word in words):
            return to_undo(f'`fha undo`, or write it by hand in fha.yaml as sections: {render(old)}', lead)
    if isinstance(old, list) and any(',' in str(v) for v in old):
        return to_undo(f'`fha undo`, or write it by hand in fha.yaml as {name}: {render(old)} '
                       '(`fha site set` cannot write an album name that has a comma in it)', lead)
    return to_undo(_quoted_command('set', name, old), lead)


def _quoted_command(verb: str, name: str, value=None) -> str:
    cmd = f'{fha_launcher()} site {verb} {name}'
    if value is not None:
        cmd += ' ' + shell_quote(show(value))
    return cmd


# ── The commands ──────────────────────────────────────────────────────────

def _load(archive_root: Path) -> tuple[Path, str, dict]:
    path = archive_root / 'fha.yaml'
    text = read_text_exact(path)
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise SettingError(f'fha.yaml cannot be read as it stands ({e}). Fix that first; '
                           'nothing was changed.') from e
    if not isinstance(data, dict):
        raise SettingError('fha.yaml does not hold a list of settings. Nothing was changed.')
    return path, text, data


def change(archive_root: Path, name: str, raw_value: str | None, *, remove: bool = False,
           dry_run: bool = False, find_picture=None) -> list[str]:
    """Set (or unset) one setting. Returns the lines to print; raises SettingError
    when it refuses, having written nothing."""
    setting = check_name(name)
    parts = tuple(setting.name.split('.'))
    cautions: list[str] = []
    value = None
    if not remove:
        value, cautions = check_value(setting, raw_value, archive_root, find_picture)
    path, text, data = _load(archive_root)
    site_cfg = data.get('site') if isinstance(data.get('site'), dict) else {}
    old = _lookup(site_cfg, parts)
    if old is None and len(parts) == 2 and isinstance(site_cfg.get(parts[0]), str):
        old = site_cfg[parts[0]] if parts[1] == 'image' else None
    shown = setting.name
    out: list[str] = []
    if remove:
        if old is None:
            return [f'{shown} was not set in fha.yaml, so nothing changed.']
        new_text = edit_lines(text, parts, None, remove=True)
    else:
        if old is not None and old == value and type(old) is type(value):
            return [f'{shown} is already {show(value)} in fha.yaml, so nothing changed.']
        new_text = edit_lines(text, parts, value)
    expected = _expected(data, parts, value, remove)
    try:
        parsed = yaml.load(new_text, Loader=_NoDuplicateKeys) or {}
    except yaml.YAMLError:
        parsed = None
    if parsed is None or not _sameish(parsed, expected):
        raise SettingError(
            f'I could not change {shown} without risking the rest of fha.yaml, so I left the '
            'file as it was. Edit that line by hand; the setting is described in '
            'docs/CUSTOMIZING_SITE.md.')
    if remove:
        out.append(f'{"Would remove" if dry_run else "Removed"} {shown} from fha.yaml. '
                   f'It was: {show(old)}')
        out.append(f'Without it the site uses: {setting.default}.')
        if setting.kind == 'group':
            for sub, sub_value in _parts_held(setting, old):
                out.append(_undo_line('To put it back', sub, sub_value))
        else:
            out.append(_undo_line('To put it back', shown, old))
    elif old is None:
        out.append(f'{"Would set" if dry_run else "Set"} {shown} to {show(value)} in fha.yaml. '
                   f'It was not set before (the site used: {setting.default}).')
        out.append(to_undo(_quoted_command('unset', shown)))
    else:
        out.append(f'{"Would change" if dry_run else "Changed"} {shown} in fha.yaml from '
                   f'{show(old)} to {show(value)}.')
        out.append(_undo_line('To undo', shown, old))
    out.extend(cautions)
    if setting.kind == 'sections' and 'this-week' in (value or ()) and not _on(site_cfg.get('calendar')):
        out.append('Note: this-week shows on the family site only with the calendar on: '
                   '`fha site set calendar true`.')
    if dry_run:
        out.append('(dry run: fha.yaml was not changed.)')
        return out
    write_text_exact_atomic(path, reapply_newline(new_text, text))
    # fha.yaml counts as a record, so the shareable site waits for the index.
    out.append('Run `fha index`, then `fha site`, to rebuild the pages this changes.')
    return out


def _on(value) -> bool:
    return value is True or str(value).strip().lower() in _TRUE


def list_settings(archive_root: Path) -> list[str]:
    """Every setting the site reads, what it is now and what it does when left out."""
    path, _text, data = _load(archive_root)
    site_cfg = data.get('site') if isinstance(data.get('site'), dict) else {}
    lines = ['Site settings in fha.yaml (change one with `fha site set NAME VALUE`, '
             'take one out with `fha site unset NAME`):', '']
    width = max(len(s.name) for s in SETTINGS if s.kind != 'group')
    for s in SETTINGS:
        if s.kind == 'group':
            lines.append(f'  {s.name}: {s.help}')
            continue
        parts = tuple(s.name.split('.'))
        now = _lookup(site_cfg, parts)
        if now is None and s.name == 'hero.image' and isinstance(site_cfg.get('hero'), str):
            now = site_cfg['hero']
        current = show(now) if now is not None else f'(not set; the site uses: {s.default})'
        lines.append(f'  {s.name.ljust(width)}  {current}')
        lines.append(f'  {" " * width}  {s.help}')
    stray = unknown_keys(site_cfg)
    if stray:
        lines.append('')
        lines.append('Names in fha.yaml the site does not read:')
        for name, near in stray:
            hint = site_setting_hint(name, near)
            lines.append(f'  {name}' + (f' ({hint})' if hint else ''))
    return lines


def cmd_settings(args, find_picture_for=None) -> int:
    """`fha site set` / `fha site unset` / `fha site set --list`."""
    verb = args.step
    words = list(getattr(args, 'words', None) or [])
    archive_root = resolve_root_arg(args, command=f'fha site {verb}')
    if archive_root is None:
        return EXIT_FAILURE
    try:
        if verb == 'set' and getattr(args, 'list_settings', False):
            if words:
                raise SettingError('`fha site set --list` takes no setting name. '
                                   'Leave the name out to see them all.')
            lines = list_settings(archive_root)
        elif verb == 'set':
            if len(words) != 2:
                raise SettingError('Say which setting and its new value, for example '
                                   '`fha site set hero.focus "center 30%"`. '
                                   '`fha site set --list` shows every setting.')
            picture = find_picture_for(archive_root) if find_picture_for else None
            lines = change(archive_root, words[0], words[1],
                           dry_run=bool(getattr(args, 'dry_run', False)), find_picture=picture)
        else:
            if len(words) != 1 or getattr(args, 'list_settings', False):
                raise SettingError('Say which setting to take out, for example '
                                   '`fha site unset hero.focus`. '
                                   '`fha site set --list` shows every setting.')
            lines = change(archive_root, words[0], None, remove=True,
                           dry_run=bool(getattr(args, 'dry_run', False)))
    except SettingError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_ERRORS
    except OSError as e:
        print(f'ERROR: could not write fha.yaml ({e}). Nothing was changed.', file=sys.stderr)
        return EXIT_FAILURE
    for line in lines:
        print(line)
    return EXIT_CLEAN
