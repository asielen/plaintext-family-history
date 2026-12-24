"""A very small Chrome DevTools driver for tests that need a real phone
(touch, a mobile viewport, device scale), paper (print media) or the page's
DOM after its own scripts have run. Standard library only: JSON in and out.

One Chrome serves a whole test process. `Cdp(chrome, shared=True)` borrows a
tab of it, in a browser context of its own, so nothing one test does (storage,
emulation, a page's state) is seen by the next; `close` gives the tab back.
The browser starts on first use and stops when the process ends, on Windows
also when it is killed. Under pytest-xdist each worker has its own. Without
`shared`, a `Cdp` starts and stops a Chrome of its own."""

import atexit
import base64
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path


def _port_of(profile: str, proc) -> int:
    port_file = Path(profile) / 'DevToolsActivePort'
    for _ in range(300):
        try:   # Chrome is still writing the file, or Windows has it locked a moment
            return int(port_file.read_text().split()[0])
        except (OSError, ValueError, IndexError):
            if proc.poll() is not None:
                break
            time.sleep(0.1)
    raise RuntimeError('Chrome did not open its debugging port')


_job = None


def _end_with_us(proc) -> None:
    """On Windows, have the browser end when this process does, however that is.

    A test run that is stopped runs no exit handler, and it left its browser
    running unseen. Windows ends the programs in a job when the last handle to
    that job closes, and this process has the only one."""
    global _job
    import ctypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    if _job is None:
        _job = ctypes.c_void_p(kernel32.CreateJobObjectW(None, None))
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION (kind 9): 144 bytes, all zero
        # but LimitFlags at byte 16, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE.
        limits = ctypes.create_string_buffer(144)
        struct.pack_into('<L', limits, 16, 0x2000)
        kernel32.SetInformationJobObject(_job, 9, limits, len(limits))
    kernel32.AssignProcessToJobObject(_job, ctypes.c_void_p(int(proc._handle)))


def _launch(chrome: str, profile: str, *extra: str):
    proc = subprocess.Popen(
        [chrome, '--headless=new', '--disable-gpu', '--allow-file-access-from-files',
         '--remote-debugging-port=0', f'--user-data-dir={profile}',
         # a tab no one looks at must still run its timers and frames on time
         '--disable-background-timer-throttling', '--disable-renderer-backgrounding',
         '--disable-backgrounding-occluded-windows', *extra, 'about:blank'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=(sys.platform != 'win32'))
    if sys.platform == 'win32':
        _end_with_us(proc)
    return proc


def _kill(proc, profile: str) -> None:
    """Stop Chrome and everything it started, then remove its profile folder."""
    if proc.poll() is None:
        if sys.platform == 'win32':   # the whole tree, so no chrome.exe is left holding the folder
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:   # Chrome leads its own process group (see `_launch`): all of it goes
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        proc.kill()
    try:
        proc.wait(30)
    except subprocess.TimeoutExpired:
        pass
    for _ in range(20):   # Windows may hold a file for a moment after the process is gone
        shutil.rmtree(profile, True)
        if not os.path.exists(profile):
            break
        time.sleep(0.1)


class _Ws:
    """A DevTools connection: JSON in and out over a websocket."""

    def __init__(self, port: int, path: str):
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f'GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n'
                           f'Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n'
                           'Sec-WebSocket-Version: 13\r\n\r\n').encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError('Chrome closed the connection')
            buf += chunk
        self.rest = buf.split(b'\r\n\r\n', 1)[1]
        self.n = 0
        self.events = []

    def _need(self, count):
        while len(self.rest) < count:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError('Chrome closed the connection')
            self.rest += chunk
        out, self.rest = self.rest[:count], self.rest[count:]
        return out

    def _frame(self):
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

    def send(self, method, **params):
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
                    raise RuntimeError(msg['error'])
                return msg.get('result', {})
            if 'method' in msg:   # an event: keep it for `wait_event`
                self.events.append(msg)

    def wait_event(self, method, timeout=120):
        """Wait for the page to announce `method`; fail if it does not in `timeout` seconds."""
        end = time.time() + timeout
        try:
            while True:
                for i, msg in enumerate(self.events):
                    if msg['method'] == method:
                        del self.events[i]
                        return msg
                left = end - time.time()
                if left <= 0:
                    raise AssertionError(f'timed out after {timeout}s waiting for {method}')
                self.sock.settimeout(left)
                try:
                    msg = json.loads(self._frame())
                except socket.timeout:
                    raise AssertionError(f'timed out after {timeout}s waiting for {method}') from None
                if 'method' in msg:
                    self.events.append(msg)
        finally:
            self.sock.settimeout(60)


class _Browser:
    """One headless Chrome for a whole test process (see the module note)."""

    def __init__(self, chrome: str):
        self.chrome = chrome
        self.profile = tempfile.mkdtemp(prefix='fha-cdp-')
        self.proc = _launch(chrome, self.profile)
        try:
            self.port = _port_of(self.profile, self.proc)
            info = json.load(urllib.request.urlopen(f'http://127.0.0.1:{self.port}/json/version'))
            self.control = _Ws(self.port, info['webSocketDebuggerUrl'].split(f'127.0.0.1:{self.port}', 1)[1])
        except BaseException:
            _kill(self.proc, self.profile)
            raise

    def alive(self) -> bool:
        return self.proc.poll() is None

    def new_tab(self, width: int, height: int):
        context = self.control.send('Target.createBrowserContext')['browserContextId']
        target = self.control.send('Target.createTarget', url='about:blank', width=width, height=height,
                                   browserContextId=context)['targetId']
        return context, f'/devtools/page/{target}'

    def close_tab(self, context: str) -> None:
        try:   # disposing the context closes its tab and forgets its storage
            self.control.send('Target.disposeBrowserContext', browserContextId=context)
        except Exception:
            # The control connection is out of step or gone: start a fresh
            # Chrome for the next test rather than break every later one.
            if _shared is self:
                close_shared()

    def close(self) -> None:
        try:
            self.control.sock.close()
        except OSError:
            pass
        _kill(self.proc, self.profile)


_shared = None

# A page whose own scripts have all run: it has loaded, its fonts are in, every
# picture has arrived or failed, and the chart and map scripts it loads late
# (`fha/lazy`, see vendor/fha-site.js) have arrived and run. `w` is the page's
# window and `d` its document, so a page in a frame can be asked too.
PAGE_READY = ("(d.readyState === 'complete' && d.fonts.status === 'loaded'"
              " && Array.prototype.every.call(d.images, function (i) { return i.complete || i.loading === 'lazy'; })"
              " && (!d.querySelector('script[type=\"fha/lazy\"]') || !!w.FHA_LAZY_LOADED))")


def shared_browser(chrome: str) -> '_Browser':
    """This process's one Chrome, started on first use (again if it died)."""
    global _shared
    if _shared is not None and not (_shared.alive() and _shared.chrome == chrome):
        close_shared()
    if _shared is None:
        _shared = _Browser(chrome)
    return _shared


def close_shared() -> None:
    """Stop this process's shared Chrome, if one is running. Runs at exit."""
    global _shared
    browser, _shared = _shared, None
    if browser is not None:
        browser.close()


atexit.register(close_shared)


def dump_dom(chrome: str, url: str, budget_ms: int = 4000, width: int = 800, height: int = 600,
             timeout: int = 120, until: str = '') -> str:
    """What `chrome --headless --dump-dom --virtual-time-budget=budget_ms` gave
    for `url` (800 by 600 unless sized), from a fresh tab of the shared
    browser: the page loads, its timers run on a clock that jumps ahead for
    `budget_ms` of page time, and the DOM is read. With `until` (a JavaScript
    expression), the page runs in real time instead and the DOM is read once
    the expression is true: for a page whose pictures or frames must really
    arrive, which a jumping clock does not wait for; `budget_ms` is not used
    then. `timeout` is one deadline for the load and the wait together."""
    cdp = Cdp(chrome, width, height, shared=True)
    try:
        return cdp.dump_dom(url, budget_ms, timeout, until)
    finally:
        cdp.close()   # (a Cdp that fails while being made closes its own tab)


class Cdp(_Ws):
    def __init__(self, chrome: str, width: int = 1050, height: int = 900, shared: bool = False):
        self.browser = self.context = self.proc = self.profile = None
        if shared:
            try:
                self.browser = shared_browser(chrome)
                self.context, path = self.browser.new_tab(width, height)
            except Exception:   # a Chrome that has gone wrong: a fresh one, once
                close_shared()
                self.browser = shared_browser(chrome)
                self.context, path = self.browser.new_tab(width, height)
            port = self.browser.port
        else:
            self.profile = tempfile.mkdtemp(prefix='fha-cdp-')
            self.proc = _launch(chrome, self.profile, f'--window-size={width},{height}')
            try:
                port = _port_of(self.profile, self.proc)
                targets = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json'))
                page = next(t for t in targets if t['type'] == 'page')
                path = page['webSocketDebuggerUrl'].split(f'127.0.0.1:{port}', 1)[1]
            except BaseException:
                _kill(self.proc, self.profile)
                raise
        try:
            super().__init__(port, path)
        except BaseException:
            self.close()
            raise
        if shared:   # a window of this size, as a Chrome started for the test would have
            try:
                self.send('Emulation.setDeviceMetricsOverride', width=width, height=height,
                          deviceScaleFactor=1, mobile=False)
                self.send('Emulation.setFocusEmulationEnabled', enabled=True)   # never a background tab
            except BaseException:
                self.close()
                raise

    def close(self):
        try:
            self.sock.close()
        except (OSError, AttributeError):
            pass
        if self.browser is not None:
            self.browser.close_tab(self.context)
        else:
            _kill(self.proc, self.profile)

    def dump_dom(self, url, budget_ms=4000, timeout=120, until=''):
        """Load `url` and let its page run for `budget_ms` of page time on a
        clock that jumps ahead (as `--virtual-time-budget` does), then return
        the DOM as `--dump-dom` prints it. With `until`, run in real time and
        read the DOM when that expression is true (`budget_ms` is not used).
        `timeout` is one deadline for everything."""
        end = time.time() + timeout
        self.send('Page.enable')
        self.events.clear()
        self.send('Page.navigate', url=url)
        self.wait_event('Page.loadEventFired', timeout)
        # That may be the tab's own blank page: wait for the one asked for.
        want = url.split('#')[0]
        self.wait_for("decodeURI(location.href.split('#')[0]).toLowerCase() === " + json.dumps(want.lower()) +
                      " && document.readyState === 'complete'", max(1, end - time.time()), 'the page to load')
        if until:
            self.wait_for(until, max(1, end - time.time()), 'the page to finish')
            return self.value('document.documentElement.outerHTML')
        self.events.clear()
        # The page's own timers (a probe that starts on `load`) have not run yet:
        # from here they run on the jumping clock.
        self.send('Emulation.setVirtualTimePolicy', policy='pauseIfNetworkFetchesPending', budget=budget_ms)
        self.wait_event('Emulation.virtualTimeBudgetExpired', max(1, end - time.time()))
        return self.value('document.documentElement.outerHTML')

    def frames(self, n=2):
        """Wait until the page has drawn `n` more frames: whatever a change
        set off (a resize, a relayout, a redraw it asked for) has run and
        been painted. A ready condition, not a pause of a fixed length."""
        self.value('new Promise(function (done) { var left = %d; (function next() {'
                   ' if (left-- <= 0) done(true); else requestAnimationFrame(next); })(); })' % n)

    def color_scheme(self, scheme):
        """The reader's light or dark setting ('light' or 'dark'), as
        `--blink-settings=preferredColorScheme` gave a Chrome of its own."""
        self.send('Emulation.setEmulatedMedia', features=[{'name': 'prefers-color-scheme', 'value': scheme}])

    def pdf(self):
        """The page on paper, as `chrome --print-to-pdf --no-pdf-header-footer`
        prints it: Letter, the default margins, no header or footer line."""
        return base64.b64decode(self.send('Page.printToPDF', displayHeaderFooter=False)['data'])

    def phone(self, width=390, height=844):
        """A real phone: a mobile viewport at three device pixels to a CSS one, with touch."""
        self.send('Emulation.setDeviceMetricsOverride', width=width, height=height,
                  deviceScaleFactor=3, mobile=True)
        self.send('Emulation.setTouchEmulationEnabled', enabled=True)

    def text_size(self, px):
        """The reader's own text size, as Chrome's settings give it (16 is the
        usual one). Every rem follows, and so does every rule that asks how many
        rem the screen is, which a style put on the page would not reach."""
        self.send('Page.setFontSizes', fontSizes={'standard': px})

    def paper(self):
        self.send('Emulation.setEmulatedMedia', media='print')

    def open(self, url, timeout=60):
        """Go to `url` and wait until the page asked for is the page that has
        loaded: its address is the one given, it is complete, its fonts are
        in and every picture has arrived or failed (never a fixed pause)."""
        self.send('Page.enable')
        self.send('Page.navigate', url=url)
        want = url.split('#')[0]
        self.wait_for("decodeURI(location.href.split('#')[0]).toLowerCase() === " + json.dumps(want.lower()) +
                      " && document.readyState === 'complete'", timeout, 'the page to load')
        self.value('document.fonts.ready.then(function () { return true; })')
        self.wait_for("Array.prototype.every.call(document.images, function (i) { return i.complete || i.loading === 'lazy'; })",
                      timeout, 'the pictures to arrive')

    def wait_for(self, expression, timeout=10, what='the page to settle'):
        """Poll `expression` in the page until it is truthy; return its value.
        On timeout fail with what was last measured."""
        end = time.time() + timeout
        got = None
        while time.time() < end:
            try:
                got = self.value(expression)
                if got:
                    return got
            except RuntimeError as e:
                # Chrome has no answer while one page gives way to the next: ask the next.
                if e.args[0].get('code') != -32000:
                    raise
                got = e.args[0]['message']
            time.sleep(0.05)
        raise AssertionError(f'timed out after {timeout}s waiting for {what}: {expression} -> {got!r}')

    def throttle(self, rate=4):
        """A slow machine: the page's own code runs `rate` times slower."""
        self.send('Emulation.setCPUThrottlingRate', rate=rate)

    def value(self, expression):
        r = self.send('Runtime.evaluate', expression=expression, returnByValue=True, awaitPromise=True)
        if 'exceptionDetails' in r:
            raise RuntimeError(r['exceptionDetails'])
        return r['result'].get('value')
