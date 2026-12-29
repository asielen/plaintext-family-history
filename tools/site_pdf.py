"""A picture of a PDF's first page, for the record's page.

A tax list or a deed kept as a PDF should be met the way a scan is: its first
page in view at the top of the record's page, one click from the whole thing.
Drawing that page needs the optional package pypdfium2. Without it, or for a
PDF it cannot draw (broken, locked with a password, far too big), the page
in the preview has a plain "Open the PDF" link in the same place, and the
family site's page has nothing.

The package runs in a process of its own, one for each PDF, never inside a
build: it is a large C++ library reading files from anywhere, and a damaged
one that crashes or hangs it must cost one picture, not an hour's build. The
pictures are saved in the private picture cache (`site._DerivativeCache`), by
`fha site pictures` and by every full build of the family site; a quick build
of the family site draws the one its page lacks. The family site never carries
a PDF: it gets a copy of the picture alone, past the check every scan passes
(`_SiteBuilder._shared_pdf_cover`).

Run as a script this file is that helper process. TOOLING §12, "Pictures
first" and "Preview pictures".
"""
from __future__ import annotations

import importlib.util
import io
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Callable, NamedTuple

PACKAGE = 'pypdfium2'
SECONDS = 60          # a first page that takes longer is left without a picture
FAILURE_START = 'NOTE: could not make a picture of the first page of '
SLOW_NOTE = '.slow'   # the saved note of a PDF that took too long once
_JPEG_QUALITY = 85
_works: bool | None = None


class Result(NamedTuple):
    """What a pass over the PDFs did. `failed` have no picture (a link in
    the preview, nothing on the family site), and `failed_files` says which they are; `missing` could have
    one if the package were installed; `later` are left for the next pass
    (one was being saved, took too long once, or the computer was too busy
    to start on it)."""
    total: int = 0
    saved: int = 0
    made: int = 0
    failed: int = 0
    missing: int = 0
    later: int = 0
    failed_files: tuple[Path, ...] = ()


class TooSlow(Exception):
    """The first page took longer than `SECONDS`. The computer may only have
    been busy, so this is not yet held against the PDF (`fill`)."""


def installed() -> bool:
    """Is the package there? Looked up, never loaded, so starting any
    command stays as quick as it was."""
    try:
        return importlib.util.find_spec(PACKAGE) is not None
    except (ImportError, ValueError):
        return False


def _helper(*args: str) -> subprocess.CompletedProcess:
    """Run this file as the helper. `TooSlow` when it did not finish in time,
    OSError when it could not be started."""
    flags = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
    try:
        return subprocess.run([sys.executable, str(Path(__file__).resolve()), *args],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=SECONDS,
                              check=False, **flags)
    except subprocess.TimeoutExpired as e:
        raise TooSlow from e


def works() -> bool:
    """Does the package load on this computer? Asked once. A package that is
    there but cannot load (made for another Python) must not have every PDF
    marked as one that cannot be drawn."""
    global _works
    if _works is None:
        try:
            _works = installed() and _helper('--check').returncode == 0
        except (OSError, TooSlow):
            _works = False
    return _works


def first_page(src: Path, max_px: int) -> bytes | None:
    """The first page of `src` as a JPEG, its longest edge `max_px`, or None
    when the helper read the file and could not draw it. A helper that could
    not start or finish raises (`_helper`): that says nothing of the file."""
    done = _helper(str(src), str(max_px))
    if done.returncode != 0 or done.stdout[:2] != b'\xff\xd8':
        return None
    return done.stdout


def wanted(conn: sqlite3.Connection, resolve: Callable[[str], Path]) -> list[Path]:
    """Every PDF a source lists that is on this computer, in a steady order."""
    try:
        rows = conn.execute("SELECT DISTINCT path FROM source_files WHERE path LIKE '%.pdf' "
                            'ORDER BY path').fetchall()
    except sqlite3.DatabaseError:
        return []
    found: list[Path] = []
    for (rel,) in rows:
        try:
            path = resolve(rel)
            if path.is_file():
                found.append(path)
        except Exception:  # noqa: BLE001 - a path that leads nowhere asks for nothing
            continue
    return found


def fill(cache, pdfs: list[Path], *, max_px: int, suffix: str, settled: Callable,
         tick: Callable[[int, int], None] | None = None,
         check_stop: Callable[[], None] | None = None,
         unsaved: Callable[[bytes], None] | None = None) -> Result:
    """Save the first pages `cache` lacks. Only what is missing is made, so a
    pass that is stopped and run again carries on where it was. A PDF that
    could not be drawn is left alone until the file changes. One that took
    too long gets one more try, in the next pass, and is then left alone too,
    so a single bad file never costs every build a minute. A PDF saved a
    moment ago is left for the next pass, or, when `unsaved` is given, drawn
    and handed to it, and not kept. So is one the cache could not keep (a full
    or locked disk)."""
    saved = made = missing = later = 0
    failed: list[Path] = []
    for done, src in enumerate(pdfs, start=1):
        if tick is not None:
            tick(done, len(pdfs))
        if check_stop is not None:
            check_stop()
        if cache.write_error is not None and unsaved is None:
            break
        try:
            st = os.stat(src)
            fields = cache.entry_fields(src, st, max_px, suffix)
            key = cache.entry_key(fields)
            if cache.has(key, fields):
                saved += 1
            elif cache.failed_before(key, fields):
                failed.append(src)
            elif not works():
                missing += 1
            elif not settled(src, st):
                later += 1
                data = first_page(src, max_px) if unsaved is not None else None
                if data is not None:
                    unsaved(data)
            else:
                with open(src, 'rb'):
                    pass   # a file another program holds is an OSError here, not a bad PDF
                slow = False
                try:
                    data = first_page(src, max_px)
                except TooSlow:
                    data, slow = None, True
                if not settled(src, st):
                    later += 1   # saved over while it was read
                elif data is not None:
                    cache.save(key, fields, data)
                    made += 1
                    if unsaved is not None and cache.write_error is not None:
                        unsaved(data)   # nowhere to keep it, and the page still shows it
                elif slow and not cache.failed_before(key, fields, SLOW_NOTE):
                    cache.save_failure(key, fields, SLOW_NOTE)
                    later += 1
                else:
                    cache.save_failure(key, fields)
                    failed.append(src)
        except (OSError, TooSlow):
            later += 1
    return Result(len(pdfs), saved, made, len(failed), missing, later, tuple(failed))


def failure_notes(result: Result, shown_name: Callable[[Path], str]) -> list[str]:
    """A line naming each PDF that could not be drawn, so the owner can open
    it and see for himself. A note, not a warning: its page still opens it."""
    return [failure_note(shown_name(src)) for src in result.failed_files]


def failure_note(name: str) -> str:
    """The line for one PDF that could not be drawn."""
    return (f'{FAILURE_START}{name}. The file may be damaged, locked with a password, or too slow to '
            'draw. The family site does not show it; its page in the preview has a link that opens it.')


def _draw(path: str, max_px: int) -> bytes:
    """The helper's work: page one on white, as a plain JPEG."""
    import pypdfium2
    pdf = pypdfium2.PdfDocument(path)
    # A filled-in form (an application, a questionnaire) is pictured with its
    # answers only when its form is read now, before any page is.
    try:
        pdf.init_forms()
    except Exception:  # noqa: BLE001 - a form that cannot be read still leaves the page
        pass
    page = pdf[0]
    # Scaled before it is drawn, so a poster six feet wide takes no more
    # memory than a letter.
    page_image = page.render(scale=max_px / max(page.get_size())).to_pil().convert('RGB')
    page_image.thumbnail((max_px, max_px))
    out = io.BytesIO()
    page_image.save(out, format='JPEG', quality=_JPEG_QUALITY, optimize=True)
    return out.getvalue()


def _main(argv: list[str]) -> int:
    # Python puts this file's own folder first on its search path, and that
    # folder holds the tools' own `site.py`: a package asking for Python's module of
    # that name would get ours.
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or '.') != here]
    if argv == ['--check']:
        import pypdfium2  # noqa: F401
        from PIL import Image  # noqa: F401
        return 0
    sys.stdout.buffer.write(_draw(argv[0], int(argv[1])))
    return 0


if __name__ == '__main__':
    raise SystemExit(_main(sys.argv[1:]))
