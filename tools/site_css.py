"""
site_css.py - the owner's own style sheets, and how a quick build keeps them.

What the owner gains: a colour or font change in `.fha/design/custom.css`, or
a new style sheet dropped into `.fha/design/css/`, shows on the site at the
next `fha site` without the half hour a full build takes. Nothing about those
files counts as "the tools changed" (`site_changes.site_tools_fingerprint`
leaves them out), and every build, quick or full, copies the current ones into
the site.

How: every `.css` file in `design/css/` is copied to `assets/css/` and linked
on every page after `custom.css`, in file-name order. base.html writes those
links between `<!-- fha:css ... -->` markers (the macro is in `_chrome.html`).
Editing a file's words changes no page: pages link by name. Adding or
removing a file changes the links on every page, so a quick build writes the
new links between the markers of the pages it did not rebuild, the way
`site_menu` does for the menu. A page without the markers (made by older tools
or edited by hand) is left as it is and reported, never rebuilt by surprise.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import site_touched

# The design package: `.fha/design/` in an archive, `design/` in the repo.
DESIGN_DIR = Path(__file__).resolve().parent.parent / 'design'
# The folder of extra style sheets inside it, and where they land in the site.
CSS_FOLDER = 'css'
SITE_CSS_FOLDER = 'assets/css'
CUSTOM_STUB = '/* Local overrides - linked after styles.css. See docs/DESIGN.md. */\n'

_MARK = re.compile(r'<!-- fha:css root="([\w./-]*)" -->(.*?)<!-- /fha:css -->', re.DOTALL)


class CssFolderError(OSError):
    """The folder of extra style sheets is there but cannot be read."""

    def plain(self) -> str:
        """The words for the owner."""
        return (f'the folder of extra style sheets ({self.filename}) could not be read '
                f'({self.strerror}). Close any program that has it open, or fix its '
                'permissions, then run `fha site` again. The site was left as it was.')


def sort_key(name: str) -> tuple[str, str]:
    """The one order the sheets are linked in: by name ignoring capitals, then
    as written. Everything that lists or compares sheet names uses it."""
    return (name.lower(), name)


def css_names(design: Path | None = None) -> list[str]:
    """The extra style sheets' file names, in the order they are linked:
    by name, ignoring capitals, then as written. Only plain `.css` files in
    the folder itself count; a link to a folder or file elsewhere is left
    out, so the site never copies what is not the owner's design."""
    folder = (design or DESIGN_DIR) / CSS_FOLDER
    try:
        entries = list(os.scandir(folder))
    except (FileNotFoundError, NotADirectoryError):
        return []       # no `css` folder: no extra sheets
    except OSError as exc:
        # A folder that is there but cannot be read is not "no sheets": the
        # site's own copies must stay as they are.
        raise CssFolderError(exc.errno, exc.strerror or str(exc), str(folder)) from exc
    names = [e.name for e in entries
             if e.name.lower().endswith('.css') and e.is_file(follow_symlinks=False)]
    return sorted(names, key=sort_key)


def in_fingerprint(rel: str) -> bool:
    """Whether a file of the design package (path relative to it, with `/`)
    counts as part of "the tools": `custom.css` and the `css/` folder are the
    owner's, so a change to them is not a change of tools."""
    return not (rel == 'custom.css' or rel.startswith(CSS_FOLDER + '/'))


def copy_css(assets_dir: Path, design: Path | None = None) -> list[str]:
    """Copy `custom.css` (an empty stub when there is none, so the link never
    fails) and the extra style sheets into the site's `assets/`. Returns the
    extra names copied. Files that are no longer in `css/` are left for the
    build's own clean-up of what a full build would not have written."""
    src = design or DESIGN_DIR
    assets_dir.mkdir(parents=True, exist_ok=True)
    custom = src / 'custom.css'
    if custom.is_file():
        copy_if_changed(custom, assets_dir / 'custom.css')
    else:
        try:
            same = (assets_dir / 'custom.css').read_bytes() == CUSTOM_STUB.encode('utf-8')
        except OSError:
            same = False
        if not same:
            site_touched.before(assets_dir / 'custom.css')
            (assets_dir / 'custom.css').write_bytes(CUSTOM_STUB.encode('utf-8'))
    names = css_names(src)
    folder = assets_dir / CSS_FOLDER
    if folder.is_dir():
        # A sheet that is gone, or whose name now differs only in capitals,
        # goes first: on a file system that ignores capitals the old file
        # would otherwise be taken for the new one and keep its old name.
        for entry in os.scandir(folder):
            if entry.name not in names and entry.is_file(follow_symlinks=False):
                site_touched.before(entry.path)
                os.unlink(entry.path)
        if not names:
            try:
                folder.rmdir()      # only when empty
            except OSError:
                pass
    if names:
        folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        copy_if_changed(src / CSS_FOLDER / name, assets_dir / CSS_FOLDER / name)
    return names


def copy_if_changed(src: Path, dest: Path) -> None:
    """Copy `src` over `dest` only when the bytes differ, so a quick build
    leaves an unchanged style sheet (and its time) alone."""
    try:
        if dest.read_bytes() == src.read_bytes():
            return
    except OSError:
        pass
    site_touched.before(dest)
    shutil.copy2(src, dest)


def names_in(files: list[str]) -> list[str]:
    """The extra style sheet names in a list of site-relative file paths (a
    build record's `static` list)."""
    start = SITE_CSS_FOLDER + '/'
    return sorted((f[len(start):] for f in files if f.startswith(start) and '/' not in f[len(start):]),
                  key=sort_key)


def files_for(names: list[str]) -> list[str]:
    """The site-relative paths the extra style sheets are written to."""
    return [f'{SITE_CSS_FOLDER}/{n}' for n in names]


def patch_text(text: str, chrome, names: list[str]) -> str | None:
    """`text` with its style sheet links written for `names`, or None when it
    does not hold the markers exactly once. `chrome` is the loaded
    `_chrome.html` module."""
    if len(_MARK.findall(text)) != 1:
        return None
    ends = os.linesep

    def one(found: re.Match) -> str:
        links = str(chrome.css_links(found.group(1), names))
        return (f'<!-- fha:css root="{found.group(1)}" -->'
                f'{links.replace(chr(10), ends)}<!-- /fha:css -->')

    return _MARK.sub(one, text, count=1)


def patch_site(out_dir: Path, env, names: list[str], owned: list[str],
               leave: tuple = ()) -> tuple[int, list[str]]:
    """Write the links for `names` into every page of `out_dir` the build owns
    (`owned`, as for `site_menu.patch_site`). Returns (pages changed, pages
    without markers). A page without markers is left alone."""
    import site_menu
    chrome = env.get_template('_chrome.html').module
    changed = 0
    unmarked: list[str] = []
    for path in site_menu._html_files(out_dir, owned):
        try:
            text = path.read_bytes().decode('utf-8')
        except (OSError, UnicodeDecodeError):
            unmarked.append(path.relative_to(out_dir).as_posix())
            continue
        if text.replace(os.linesep, '\n') in leave:
            continue
        new = patch_text(text, chrome, names)
        if new is None:
            unmarked.append(path.relative_to(out_dir).as_posix())
        elif new != text:
            site_touched.before(path)
            path.write_bytes(new.encode('utf-8'))
            changed += 1
    return changed, unmarked
