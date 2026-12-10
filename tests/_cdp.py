"""A very small Chrome DevTools driver for tests that need a real phone
(touch, a mobile viewport, device scale) or paper (print media), which
`chrome --headless --dump-dom` cannot give. Standard library only: one page,
one connection, JSON in and out."""

import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path


class Cdp:
    def __init__(self, chrome: str, width: int = 1050, height: int = 900):
        self.profile = tempfile.mkdtemp(prefix='fha-cdp-')
        self.proc = subprocess.Popen(
            [chrome, '--headless=new', '--disable-gpu', '--allow-file-access-from-files',
             '--remote-debugging-port=0', f'--user-data-dir={self.profile}',
             f'--window-size={width},{height}', 'about:blank'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = Path(self.profile) / 'DevToolsActivePort'
        port = None
        for _ in range(300):
            try:   # Chrome is still writing the file, or Windows has it locked a moment
                port = int(port_file.read_text().split()[0])
                break
            except (OSError, ValueError, IndexError):
                time.sleep(0.1)
        if port is None:
            raise RuntimeError('Chrome did not open its debugging port')
        targets = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json'))
        page = next(t for t in targets if t['type'] == 'page')
        host_path = page['webSocketDebuggerUrl'].split(f'127.0.0.1:{port}', 1)[1]
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f'GET {host_path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n'
                           f'Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n'
                           'Sec-WebSocket-Version: 13\r\n\r\n').encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            buf += self.sock.recv(4096)
        self.rest = buf.split(b'\r\n\r\n', 1)[1]
        self.n = 0

    def close(self):
        try:
            self.sock.close()
        finally:
            self.proc.kill()
            self.proc.wait()
            shutil.rmtree(self.profile, True)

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

    def phone(self, width=390, height=844):
        """A real phone: a mobile viewport at three device pixels to a CSS one, with touch."""
        self.send('Emulation.setDeviceMetricsOverride', width=width, height=height,
                  deviceScaleFactor=3, mobile=True)
        self.send('Emulation.setTouchEmulationEnabled', enabled=True)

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
            got = self.value(expression)
            if got:
                return got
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
