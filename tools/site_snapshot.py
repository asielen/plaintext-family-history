"""`fha site snapshot PAGE`: pictures of one built page at phone and desktop width
(TOOLING §12, "Snapshot").

An owner who is about to change how a page looks, or an assistant helping him,
needs to see the page before and after, the way he will see it on his phone and
on his computer. This writes one PNG per width of a page already built in the
site folder, using the Chrome, Chromium or Edge already on the machine. It
installs nothing, reads the built site only, never builds, and never writes
into the site folder: the pictures go under `.cache/site-snapshots/` unless
`--out` names another folder.

How: the browser is started with no window, pointed at the page's file, sized
to the width, and asked (over its debugging port, standard library only) for a
picture of the whole page, top to bottom. A phone width is drawn as a phone
would: touch screen, twice the pixels. `--dark` shows the page as a reader whose
screen is set to dark mode sees it (the browser is told the screen prefers
dark, which is what the site's dark styles answer to).
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

DEFAULT_WIDTHS = (390, 1280)
SCREEN_FOLDER = ('.cache', 'site-snapshots')
# A picture taller than this many device pixels is cut off (browsers cannot
# draw much more than 16384 in one go); the owner is told.
MAX_PIXELS_TALL = 16000
# After the resize, how long to wait for the page to stop growing, and how often to look.
SETTLE_SECONDS = 3.0
SETTLE_STEP = 0.15
PHONE_WIDTH = 500           # at or under this the page is drawn as on a phone
PHONE_SCALE = 2

NO_BROWSER = ('No web browser was found that can take the pictures. Install Google Chrome '
              '(https://www.google.com/chrome/) or Microsoft Edge, then run this again. If you '
              'have one in an unusual place, set the FHA_BROWSER setting to its full path.')


class SnapshotError(Exception):
    """Something stopped a picture, in words the owner can act on."""


# - finding a browser -

_WINDOWS_SPOTS = (
    r'%ProgramFiles%\Google\Chrome\Application\chrome.exe',
    r'%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe',
    r'%LocalAppData%\Google\Chrome\Application\chrome.exe',
    r'%ProgramFiles%\Microsoft\Edge\Application\msedge.exe',
    r'%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe',
)
_MAC_SPOTS = (
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
)
_COMMANDS = ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser',
             'chrome', 'microsoft-edge', 'msedge')


def find_browser(environ=None) -> str | None:
    """The path of a Chrome, Chromium or Edge on this machine, or None."""
    env = os.environ if environ is None else environ
    wanted = env.get('FHA_BROWSER')
    if wanted and Path(wanted).is_file():
        return wanted
    for name in _COMMANDS:
        found = shutil.which(name)
        if found:
            return found
    spots = list(_MAC_SPOTS)
    for spot in _WINDOWS_SPOTS:
        spots.append(re.sub(r'%([^%]+)%', lambda m: env.get(m.group(1), ''), spot))
    spots += ['/usr/bin/google-chrome', '/usr/bin/chromium', '/snap/bin/chromium']
    for spot in spots:
        if spot and Path(spot).is_file():
            return spot
    return None


# - a very small DevTools client (standard library only) -

class _Browser:
    """One headless browser with one page, spoken to over its debugging port."""

    def __init__(self, chrome: str, width: int, height: int = 900) -> None:
        self.profile = tempfile.mkdtemp(prefix='fha-snap-')
        self.n = 0
        self.sock = None
        self.proc = subprocess.Popen(
            [chrome, '--headless=new', '--disable-gpu', '--hide-scrollbars',
             '--allow-file-access-from-files', '--no-first-run', '--remote-debugging-port=0',
             f'--user-data-dir={self.profile}', f'--window-size={width},{height}', 'about:blank'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self._connect()
        except BaseException:
            self.close()
            raise

    def _connect(self) -> None:
        port_file = Path(self.profile) / 'DevToolsActivePort'
        port = None
        for _ in range(300):
            try:
                port = int(port_file.read_text().split()[0])
                break
            except (OSError, ValueError, IndexError):
                if self.proc.poll() is not None:
                    break
                time.sleep(0.1)
        if port is None:
            raise SnapshotError('The browser did not start, so no picture was taken. Close other '
                                'copies of it and try again.')
        targets = json.load(urllib.request.build_opener(urllib.request.ProxyHandler({}))
                            .open(f'http://127.0.0.1:{port}/json', timeout=30))
        page = next(t for t in targets if t['type'] == 'page')
        host_path = page['webSocketDebuggerUrl'].split(f'127.0.0.1:{port}', 1)[1]
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f'GET {host_path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
                           f'Upgrade: websocket\r\nConnection: Upgrade\r\n'
                           f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise SnapshotError('The browser closed the connection before a picture was taken.')
            buf += chunk
        self.rest = buf.split(b'\r\n\r\n', 1)[1]

    def close(self) -> None:
        try:
            if self.sock is not None:
                self.sock.close()
        finally:
            self.proc.kill()
            self.proc.wait()
            shutil.rmtree(self.profile, True)

    def _need(self, count: int) -> bytes:
        while len(self.rest) < count:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise SnapshotError('The browser closed the connection before a picture was taken.')
            self.rest += chunk
        out, self.rest = self.rest[:count], self.rest[count:]
        return out

    def _frame(self) -> bytes:
        data = b''
        while True:
            b1, b2 = self._need(2)
            size = b2 & 0x7f
            if size == 126:
                size = struct.unpack('>H', self._need(2))[0]
            elif size == 127:
                size = struct.unpack('>Q', self._need(8))[0]
            data += self._need(size)
            if b1 & 0x80:
                return data

    def send(self, method: str, **params):
        self.n += 1
        body = json.dumps({'id': self.n, 'method': method, 'params': params}).encode()
        mask = os.urandom(4)
        head = bytes([0x81])
        if len(body) < 126:
            head += bytes([0x80 | len(body)])
        elif len(body) < 65536:
            head += bytes([0x80 | 126]) + struct.pack('>H', len(body))
        else:
            head += bytes([0x80 | 127]) + struct.pack('>Q', len(body))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(body)))
        while True:
            msg = json.loads(self._frame())
            if msg.get('id') == self.n:
                if 'error' in msg:
                    raise SnapshotError(f'The browser refused a step ({method}): {msg["error"]}')
                return msg.get('result', {})

    def value(self, expression: str):
        r = self.send('Runtime.evaluate', expression=expression, returnByValue=True, awaitPromise=True)
        if 'exceptionDetails' in r:
            raise SnapshotError('The browser could not read the page.')
        return r['result'].get('value')

    def wait_for(self, expression: str, timeout: float = 30) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if self.value(expression):
                return True
            time.sleep(0.05)
        return False


_IMAGES_IN = ("Array.prototype.every.call(document.images, function (i) "
              "{ return i.complete; })")
# Before the page is stretched to its full height a lazy picture off screen
# has not started, so it is not waited for.
_IMAGES_NEAR = ("Array.prototype.every.call(document.images, function (i) "
                "{ return i.complete || i.loading === 'lazy'; })")
_PAGE_HEIGHT = ('Math.ceil(Math.max(document.documentElement.scrollHeight, '
                'document.body ? document.body.scrollHeight : 0))')


def capture(chrome: str, url: str, width: int, dark: bool, dest: Path) -> tuple[int, int, bool]:
    """Write a PNG of the whole page at `url`, `width` CSS pixels wide, to
    `dest`. Returns (pixels wide, pixels tall, cut off)."""
    phone = width <= PHONE_WIDTH
    scale = PHONE_SCALE if phone else 1
    browser = _Browser(chrome, width)
    try:
        def size(height: int) -> None:
            browser.send('Emulation.setDeviceMetricsOverride', width=width, height=height,
                         deviceScaleFactor=scale, mobile=phone)
        size(900)
        if phone:
            browser.send('Emulation.setTouchEmulationEnabled', enabled=True)
        browser.send('Emulation.setEmulatedMedia',
                     features=[{'name': 'prefers-color-scheme', 'value': 'dark' if dark else 'light'}])
        browser.send('Page.enable')
        browser.send('Page.navigate', url=url)
        if not browser.wait_for("document.readyState === 'complete'"):
            raise SnapshotError('The page did not finish loading in the browser.')
        browser.value('document.fonts.ready.then(function () { return true; })')
        browser.wait_for(_IMAGES_NEAR, 20)
        limit = MAX_PIXELS_TALL // scale
        height = int(browser.value(_PAGE_HEIGHT) or 900)
        cut = height > limit
        height = min(max(height, 200), limit)
        size(height)                         # the whole page in view, so lazy pictures load
        browser.wait_for(_IMAGES_IN, 20)
        # A page can grow for a moment after the window is resized (parts that draw
        # themselves once they have room). Measure again until the height holds.
        steady, end = 0, time.time() + SETTLE_SECONDS
        while steady < 3 and time.time() < end:
            time.sleep(SETTLE_STEP)
            again = int(browser.value(_PAGE_HEIGHT) or height)
            if again > limit:
                cut = True
                again = limit
            if again != height:
                height = max(again, 200)
                size(height)
                steady = 0
            else:
                steady += 1
        shot = browser.send('Page.captureScreenshot', format='png', fromSurface=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(base64.b64decode(shot['data']))
        return width * scale, height * scale, cut
    finally:
        browser.close()


# - the command -

def parse_widths(text: str | None) -> list[int]:
    """The widths asked for ("390,1280"), or the defaults. Raises SnapshotError."""
    if not text:
        return list(DEFAULT_WIDTHS)
    out: list[int] = []
    for part in re.split(r'[,\s]+', text.strip()):
        if not part:
            continue
        if not part.isdigit() or not 200 <= int(part) <= 3000:
            raise SnapshotError(f'"{part}" is not a screen width. Give widths in pixels between 200 '
                                'and 3000, separated by commas, for example `--widths 390,1280`.')
        if int(part) not in out:
            out.append(int(part))
    if not out:
        raise SnapshotError('Give at least one width, for example `--widths 390,1280`.')
    return out


def picture_name(rel: str, width: int, dark: bool) -> str:
    """The file name for a page's picture: `persons-p-0f3a9c-390.png`."""
    stem = re.sub(r'\.html?$', '', rel, flags=re.I)
    stem = re.sub(r'[^A-Za-z0-9._-]+', '-', stem).strip('-') or 'page'
    return f'{stem}-{width}{"-dark" if dark else ""}.png'


def snapshot(root: Path, page: str, *, widths: list[int], dark: bool = False,
             site: str = 'shared', out: str | Path | None = None) -> list[dict]:
    """Take the pictures. Returns [{'width', 'dark', 'path', 'pixels': [w, h], 'cut_off'}].
    Raises SnapshotError with a plain message for anything that stops them."""
    import site_trace
    root = Path(root).absolute()
    site_dir = root / 'generated' / ('site-linked' if site == 'preview' else 'site')
    try:
        site_dir, rel, _fragment = site_trace.resolve_page(root, site_dir, page)
    except site_trace.TraceError as e:
        raise SnapshotError(str(e)) from None
    path = site_dir / rel
    if not path.is_file():
        if not site_dir.is_dir():
            raise SnapshotError(f'There is no site in {site_dir} yet, so there is no page {rel} to '
                                'photograph. Build it with `fha site` first.')
        mine = '' if site == 'preview' else ' (the private preview is built with `fha site --linked`)'
        raise SnapshotError(f'There is no page {rel} in {site_dir}. A record can be left off the '
                            'shared site, or the site was built before it was added. This command '
                            f'only looks at a built page and never builds one{mine}.')
    folder = Path(out) if out else root.joinpath(*SCREEN_FOLDER)
    if not folder.is_absolute():
        folder = root / folder           # relative to the archive, as the docs say
    for built in (site_dir, root / 'generated' / 'site', root / 'generated' / 'site-linked'):
        try:
            folder.resolve().relative_to(built.resolve())
        except ValueError:
            continue
        raise SnapshotError(f'{folder} is inside a built site ({built.name}), which the next build '
                            'would sweep away. Choose a folder outside it, or leave `--out` off.')
    chrome = find_browser()
    if chrome is None:
        raise SnapshotError(NO_BROWSER)
    done: list[dict] = []
    url = path.resolve().as_uri()
    for width in widths:
        dest = folder / picture_name(rel, width, dark)
        try:
            w, h, cut = capture(chrome, url, width, dark, dest)
        except SnapshotError:
            raise
        except (OSError, ValueError, KeyError, StopIteration) as e:
            raise SnapshotError(f'The browser could not take the picture at {width} wide ({e}). '
                                'Close other windows of it and try again.') from None
        done.append({'width': width, 'dark': dark, 'path': str(dest), 'pixels': [w, h],
                     'cut_off': bool(cut)})
    return done


def cmd_snapshot(args) -> int:
    """`fha site snapshot PAGE [--widths 390,1280] [--out DIR] [--site shared|preview] [--dark] [--json]`."""
    from _lib import EXIT_CLEAN, EXIT_FAILURE, resolve_root_arg
    words = list(getattr(args, 'words', None) or [])
    dark_arg = getattr(args, 'dark', None)
    dark = dark_arg is not None
    if dark_arg:                      # `--dark PAGE`: the page word was taken as its value
        words.insert(0, dark_arg)
    if len(words) != 1:
        print('Name the page to photograph, for example `fha site snapshot p-0f3a9c` or '
              '`fha site snapshot persons/p-0f3a9c.html`.', file=sys.stderr)
        return EXIT_FAILURE
    root = resolve_root_arg(args, command='fha site snapshot')
    if root is None:
        return EXIT_FAILURE
    try:
        result = snapshot(root, words[0], widths=parse_widths(getattr(args, 'widths', None)),
                          dark=dark, site=getattr(args, 'snap_site', None) or 'shared',
                          out=getattr(args, 'out', None))
    except SnapshotError as e:
        print(str(e), file=sys.stderr)
        return EXIT_FAILURE
    if getattr(args, 'trace_json', False):
        print(json.dumps(result, indent=2))
        return EXIT_CLEAN
    for r in result:
        kind = 'phone' if r['width'] <= PHONE_WIDTH else 'desktop'
        mode = ', dark mode' if r['dark'] else ''
        print(f'Wrote {r["path"]} ({kind} width {r["width"]}{mode}, {r["pixels"][0]} x {r["pixels"][1]} pixels)')
        if r['cut_off']:
            print('  The page is very tall, so the picture stops part-way down.')
    return EXIT_CLEAN
