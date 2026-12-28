"""A picture of a PDF's first page, for the record's page in the preview.

A tax list or a deed kept as a PDF should be met the way a scan is: its first
page in view at the top of the record's page, one click from the whole thing.
Drawing that page needs the optional package pypdfium2. Without it, or for a
PDF it cannot draw (broken, locked with a password, far too big), the page
has a plain "Open the PDF" link in the same place and nothing else changes.

The package runs in a process of its own, one for each PDF, never inside a
build: it is a large C++ library reading files from anywhere, and a damaged
one that crashes or hangs it must cost one picture, not an hour's build. The
pictures are saved in the private picture cache (`site._DerivativeCache`), by
`fha site pictures` and by `fha site --both`; a page only ever reads them.
The family site never carries a PDF, so it never shows one of these either.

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
SECONDS = 60          # a first page that takes longer is left as a link
_JPEG_QUALITY = 85
_works: bool | None = None


class Result(NamedTuple):
    """What a pass over the PDFs did. `failed` have no picture and keep
    their link; `missing` could have one if the package were installed."""
    total: int = 0
    saved: int = 0
    made: int = 0
    failed: int = 0
    missing: int = 0


def installed() -> bool:
    """Is the package there? Looked up, never loaded, so starting any
    command stays as quick as it was."""
    try:
        return importlib.util.find_spec(PACKAGE) is not None
    except (ImportError, ValueError):
        return False


def _helper(*args: str) -> subprocess.CompletedProcess | None:
    """Run this file as the helper; None when it could not run or finish."""
    flags = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
    try:
        return subprocess.run([sys.executable, str(Path(__file__).resolve()), *args],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=SECONDS,
                              check=False, **flags)
    except (OSError, subprocess.SubprocessError):
        return None


def works() -> bool:
    """Does the package load on this computer? Asked once. A package that is
    there but cannot load (made for another Python) must not have every PDF
    marked as one that cannot be drawn."""
    global _works
    if _works is None:
        done = _helper('--check') if installed() else None
        _works = bool(done and done.returncode == 0)
    return _works


def first_page(src: Path, max_px: int) -> bytes | None:
    """The first page of `src` as a JPEG, its longest edge `max_px`, or None
    when it cannot be drawn."""
    done = _helper(str(src), str(max_px))
    if done is None or done.returncode != 0 or done.stdout[:2] != b'\xff\xd8':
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
         check_stop: Callable[[], None] | None = None) -> Result:
    """Save the first pages `cache` lacks. Only what is missing is made, so a
    pass that is stopped and run again carries on where it was, and a PDF
    that could not be drawn is left alone until the file changes."""
    saved = made = failed = missing = 0
    for done, src in enumerate(pdfs, start=1):
        if tick is not None:
            tick(done, len(pdfs))
        if check_stop is not None:
            check_stop()
        if cache.write_error is not None:
            break
        try:
            st = os.stat(src)
            fields = cache.entry_fields(src, st, max_px, suffix)
            key = cache.entry_key(fields)
            if cache.has(key, fields):
                saved += 1
            elif cache.failed_before(key, fields):
                failed += 1
            elif not works():
                missing += 1
            elif settled(src, st):
                data = first_page(src, max_px)
                if not settled(src, st):
                    continue   # saved over while it was read: the next pass has it
                if data is None:
                    cache.save_failure(key, fields)
                    failed += 1
                else:
                    cache.save(key, fields, data)
                    made += 1
        except OSError:
            continue
    return Result(len(pdfs), saved, made, failed, missing)


def _draw(path: str, max_px: int) -> bytes:
    """The helper's work: page one on white, as a plain JPEG."""
    import pypdfium2
    pdf = pypdfium2.PdfDocument(path)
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
