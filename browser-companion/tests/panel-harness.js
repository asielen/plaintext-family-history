// A stand-in for the capture panel's page, so tests can drive panel.js itself
// without a browser: every element panel.html declares, a scripted content
// script (`respond`), recording stand-ins for the download and the archive
// connection, and the Seen It add-on's one question. The image work
// (canvases) is stubbed; only a real browser can check pixels.
//
// Used by every tests/test-panel-*.js (the batch downloads' too: `storage` holds
// their switch and queues, `navigations` the addresses a batch sent the tab to,
// and `worker` is the add-on's service worker - src/background.js, the one
// writer of the batch ledgers - that every panel on one store shares).

'use strict';

const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const { webcrypto } = require('node:crypto');
const miniDom = require('./mini-dom.js');

const SRC = path.join(__dirname, '..', 'src');
const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');

// ── a stand-in page ──────────────────────────────────────────────────────────

function makeEl(id, tag) {
  const el = {
    id, tagName: tag, value: '', checked: false, readOnly: false, disabled: false,
    placeholder: '', className: '', type: '', style: {}, dataset: {},
    children: [], listeners: {}, _text: '',
    get textContent() { return this._text; },
    set textContent(v) { this._text = String(v); this.children = []; },
    get innerHTML() { return ''; },
    set innerHTML(v) { this.children = []; },
    classList: {
      set: new Set(),
      add(...c) { c.forEach((x) => this.set.add(x)); },
      remove(...c) { c.forEach((x) => this.set.delete(x)); },
      toggle(c, on) {
        const want = on === undefined ? !this.set.has(c) : !!on;
        if (want) this.set.add(c);
        else this.set.delete(c);
        return want;
      },
      contains(c) { return this.set.has(c); },
    },
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
    appendChild(c) { this.children.push(c); return c; },
    insertBefore(c, ref) {
      const i = ref ? this.children.indexOf(ref) : -1;
      if (i < 0) this.children.push(c);
      else this.children.splice(i, 0, c);
      return c;
    },
    removeChild(c) {
      const i = this.children.indexOf(c);
      if (i < 0) throw new Error('removeChild: not a child');
      this.children.splice(i, 1);
      return c;
    },
    descendants() {
      return this.children.flatMap((c) => [c, ...c.descendants()]);
    },
    querySelectorAll(sel) {
      if (sel === 'input:checked') {
        return this.descendants().filter((e) => e.tagName === 'input' && e.checked);
      }
      if (sel === 'input') return this.descendants().filter((e) => e.tagName === 'input');
      return [];
    },
    querySelector() { return null; },
    fire(type) { return Promise.all((this.listeners[type] || []).map((f) => f({}))); },
  };
  return el;
}

function makeDocument() {
  const html = read('panel.html');
  const els = {};
  for (const m of html.matchAll(/<([a-z0-9]+)\b[^>]*\bid="([^"]+)"/g)) els[m[2]] = makeEl(m[2], m[1]);
  const radios = [...html.matchAll(/name="assetMode" value="([^"]+)"( checked)?/g)].map((m) => {
    const r = makeEl(null, 'input');
    r.value = m[1];
    r.checked = !!m[2];
    return r;
  });
  let ready = null;
  return {
    els,
    radios,
    body: makeEl('body', 'body'),
    getElementById: (id) => els[id] || null,
    createElement: (tag) => makeEl(null, tag),
    querySelector(sel) {
      if (sel === 'input[name="assetMode"]:checked') return radios.find((r) => r.checked) || null;
      const m = /^input\[name="assetMode"\]\[value="([^"]+)"\]$/.exec(sel);
      if (m) return radios.find((r) => r.value === m[1]) || null;
      return null;
    },
    querySelectorAll(sel) {
      return sel === 'input[name="assetMode"]' ? radios : [];
    },
    addEventListener(type, f) { if (type === 'DOMContentLoaded') ready = f; },
    ready: () => ready(),
  };
}

// An OffscreenCanvas that draws nothing: enough for clipCanvas/combined to run.
class FakeCanvas {
  constructor(w, h) { this.width = w; this.height = h; }
  getContext() {
    return new Proxy({}, {
      get: (t, k) => (k === 'measureText' ? (s) => ({ width: String(s).length * 10 })
        : k in t ? t[k] : () => {}),
      set: (t, k, v) => { t[k] = v; return true; },
    });
  }
  async convertToBlob() { return new Blob(['jpeg'], { type: 'image/jpeg' }); }
}

class FakeFileReader {
  readAsDataURL() {
    this.result = 'data:application/octet-stream;base64,AAAA';
    setTimeout(() => this.onload(), 0);
  }
}

const tick = () => new Promise((r) => setTimeout(r, 0));
const clone = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));
const EXT_ID = 'fha-capture-extension';

// ── one browser profile: its storage, and the add-on's service worker ───────

// What every panel window (and the service worker) on one chrome.storage.local
// shares: who hears its changes, a write fault, the storage reads made, and
// the service worker.
const profiles = new WeakMap();
function profileOf(store) {
  if (!profiles.has(store)) profiles.set(store, { listeners: [], fault: null, readLogs: [], worker: null });
  return profiles.get(store);
}

// chrome.storage.local over `store`, kept as JSON (as Chrome keeps it), for
// a page whose chrome object is `ch` (its runtime.lastError).
function storageArea(store, prof, ch) {
  return {
    get: (keys, cb) => {
      const out = {};
      if (typeof keys === 'string') keys = [keys];
      const names = Array.isArray(keys) ? keys : Object.keys(keys || {});
      for (const log of prof.readLogs) log.push(...names);
      if (Array.isArray(keys)) {
        for (const k of keys) if (k in store) out[k] = clone(store[k]);
      } else {
        for (const [k, d] of Object.entries(keys || {})) out[k] = k in store ? clone(store[k]) : d;
      }
      cb(out);
    },
    set: (obj, cb) => {
      const why = prof.fault && Object.keys(obj).map((k) => prof.fault(k)).find(Boolean);
      if (why) {
        ch.runtime.lastError = { message: why };
        if (cb) cb();
        ch.runtime.lastError = undefined;
        return;
      }
      const changes = {};
      for (const [k, v] of Object.entries(obj)) changes[k] = { oldValue: store[k], newValue: clone(v) };
      Object.assign(store, clone(obj));
      if (cb) cb();
      for (const f of prof.listeners.slice()) f(changes, 'local');
    },
    remove: (k, cb) => {
      const changes = {};
      for (const x of [].concat(k)) {
        changes[x] = { oldValue: store[x] };
        delete store[x];
      }
      if (cb) cb();
      for (const f of prof.listeners.slice()) f(changes, 'local');
    },
  };
}

function makePort(name, sender) {
  const listeners = [];
  const port = {
    name, sender, other: null, open: true,
    onDisconnect: { addListener: (f) => listeners.push(f) },
    // The far end hears it (as in Chrome, never the end that disconnected).
    disconnect() {
      if (!port.open) return;
      port.open = false;
      port.other.hear();
    },
    hear() {
      if (!port.open) return;
      port.open = false;
      for (const f of listeners.slice()) f(port);
    },
  };
  return port;
}

// The add-on's service worker: src/background.js, loaded as Chrome loads it
// (importScripts of its libraries), over the profile's storage.
//   holdNext()         the next message waits until the release() answered;
//   restart()          the browser stops it and starts it again: what was in
//                      memory is gone, every port to it closes;
//   down = true        it does not answer at all (no receiving end);
//   loseReplies = n    the next n intents are applied but never answered;
//   stopAfter = fn     the first message fn(msg) picks is applied, then the
//                      browser stops the service worker before it answers
//                      (and starts it again: restart);
//   PACING             its copy of lib/capture-batch.js PACING (the breaks it
//                      plans); kept across a restart.
//   delivered          every message it was sent.
function makeWorker(store, prof) {
  const w = { down: false, loseReplies: 0, restarts: 0, delivered: [], ports: [] };
  function boot() {
    const self = {};
    const onMessage = [];
    const onConnect = [];
    const ch = {
      runtime: {
        id: EXT_ID, lastError: undefined,
        onMessage: { addListener: (f) => onMessage.push(f) },
        onConnect: { addListener: (f) => onConnect.push(f) },
        onInstalled: { addListener: () => {} },
      },
      action: { onClicked: { addListener: () => {} } },
      sidePanel: {},
    };
    ch.storage = { local: storageArea(store, prof, ch) };
    const importScripts = (...files) => {
      for (const f of files) new Function('self', 'chrome', read(f))(self, ch);
    };
    new Function('self', 'chrome', 'importScripts', read('background.js'))(self, ch, importScripts);
    const before = w.PACING;
    w.self = self;
    w.PACING = self.FHA.captureBatch.PACING;
    if (before) Object.assign(w.PACING, before);
    w.onMessage = onMessage;
    w.onConnect = onConnect;
  }
  boot();
  w.restart = () => {
    w.restarts++;
    for (const port of w.ports.splice(0)) port.worker.disconnect();
    boot();
  };
  // Hold the next message delivered until the returned release().
  let held = null;
  w.holdNext = () => {
    let release = null;
    held = new Promise((r) => { release = r; });
    return () => release();
  };
  // A message as chrome.runtime.sendMessage delivers it from a panel.
  w.deliver = async (msg) => {
    if (held) {
      const wait = held;
      held = null;
      await wait;
    }
    return deliverNow(msg);
  };
  const deliverNow = (msg) => new Promise((resolve) => {
    w.delivered.push(clone(msg));
    let waiting = false;
    for (const f of w.onMessage) {
      if (f(clone(msg), { id: EXT_ID }, (r) => resolve(clone(r))) === true) waiting = true;
    }
    if (!waiting) resolve(undefined);
  });
  w.connect = (name, panelPorts) => {
    const panelSide = makePort(name, null);
    const workerSide = makePort(name, { id: EXT_ID });
    panelSide.other = workerSide;
    workerSide.other = panelSide;
    w.ports.push({ panel: panelSide, worker: workerSide });
    panelPorts.push(panelSide);
    for (const f of w.onConnect) f(workerSide);
    return panelSide;
  };
  return w;
}

// What a scripted content script answers to play a page that unloaded before
// it could answer: the panel's message port closes (chrome.runtime.lastError).
const PORT_CLOSED = Symbol('port closed');
async function settle() { for (let i = 0; i < 20; i++) await tick(); }

// ── one panel, freshly loaded ────────────────────────────────────────────────

// `respond(msg, tab)` plays the content script: return a value, or a promise
// to hold the answer back. `host` makes the archive connection answer.
// `seenIt` is the Seen It add-on: { 'img:…': 'filed' | 'captured' |
// { state, sid } } it knows, undefined when it is not installed, or 'off'
// when it is installed but not in Advanced mode.
// `fullPage` replaces the newspaper page download (to hold it back, or to
// say it met a "slow down": return { rateHits }).
// `fetch` is the network the panel itself reaches (Find a Grave's photos):
// every request is recorded in `fetched`; without it, any request fails.
// `waitReady: false` returns as soon as the panel starts (its first read of
// the page may still be on its way); `p.ready` settles when it is done.
// `storage` is what chrome.storage.local holds when the panel opens (the
// batch switch, its ledgers); it is kept, so `p.storage` shows what the
// panel wrote. Without it the store starts empty, as on a fresh install.
// `beforePanel(window)` runs after the libraries load, before panel.js.
// `picture` is the size the browser finds when it opens a picture
// ({ width, height }); without it, no file opens as a picture. Every file
// asked about is listed in `decoded`.
// `titleFor(url)` is the title a tab shows once a batch sends it to `url`.
// `loadFor(url, n)` says how the n-th load of `url` (1 = the first, 2 = the
// next after a reload) goes: 'ok' (the default), 'never' (a slow connection:
// no "complete" ever comes), or 'quiet' (the page is complete but the
// "complete" event was missed); a number is a page that finishes that many
// milliseconds later. `reloads` lists every tabs.reload.
// `sharedStore` is a chrome.storage.local two panels (two windows) share, used
// as it is - with its one service worker (`p.worker`).
async function openPanel({ url, respond, realBytes, host, seenIt, fullPage, fetch, storage, beforePanel, titleFor, loadFor,
  sharedStore, picture, waitReady = true }) {
  const getHolds = new Map(); // tab id -> promise the next tabs.get answer waits on
  const doc = makeDocument();
  const tab = { id: 7, url };
  // Every tab in the window, and the one in front (openTab / activate).
  const tabs = new Map([[tab.id, tab]]);
  let active = tab;
  const sentTo = []; // the tab id each message in `sent` went to
  const sent = [];
  const written = [];
  const filed = [];
  const writeFails = new Set();
  const sendFails = new Set();
  const onUpdated = []; // every tabs.onUpdated listener (the panel's, a batch's)
  const fireUpdated = (id, info) => Promise.all(onUpdated.slice().map((f) => f(id, info)));
  const external = [];
  // chrome.storage.local, kept as JSON (as Chrome keeps it).
  const store = sharedStore || JSON.parse(JSON.stringify(storage || {}));
  const prof = profileOf(store);
  const storageReads = []; // the keys of every get (the service worker's too)
  prof.readLogs.push(storageReads);
  const navigations = []; // { id, url } of every tabs.update
  const reloads = []; // the tab id of every tabs.reload
  const loadCount = new Map(); // url -> loads so far
  function load(id, url) {
    const n = (loadCount.get(url) || 0) + 1;
    loadCount.set(url, n);
    const t = tabs.get(id);
    const how = loadFor ? loadFor(url, n) : 'ok';
    t.status = how === 'never' || how === 'stuck' || typeof how === 'number' ? 'loading' : 'complete';
    if (how === 'ok' || typeof how === 'number') {
      setTimeout(() => {
        t.status = 'complete';
        fireUpdated(id, { status: 'complete' });
      }, how === 'ok' ? 0 : how);
    }
    return how;
  }
  let downloadFault = null; // fn(filename): why the browser refuses the file, or null
  const downloads = []; // chrome.downloads.download calls (the ledger's reading copy)
  const ports = []; // this panel's ports to the service worker
  const opened = []; // the addresses of the tabs the panel opened (tabs.create)
  const chrome = {
    runtime: {
      id: EXT_ID,
      lastError: undefined,
      // To the add-on's own service worker: sendMessage(msg, cb).
      // To another extension (Seen It): sendMessage(extId, msg, cb) - answers
      // from `seenIt`, else "not there".
      sendMessage(extId, msg, cb) {
        if (typeof extId !== 'string') {
          toWorker(extId, msg);
          return;
        }
        external.push({ extId, msg });
        setTimeout(() => {
          if (!seenIt) {
            chrome.runtime.lastError = { message: 'Could not establish connection. Receiving end does not exist.' };
            cb(undefined);
            chrome.runtime.lastError = undefined;
            return;
          }
          // Installed, but not in Advanced mode: it knows nothing, and says so.
          if (seenIt === 'off') {
            cb({ ok: true, keys: {}, knownAt: null, advanced: false });
            return;
          }
          const keys = {};
          const sids = {};
          for (const k of msg.keys || []) {
            if (!(k in seenIt)) continue;
            const v = seenIt[k];
            keys[k] = typeof v === 'string' ? v : v.state;
            if (v && v.sid) sids[k] = v.sid;
          }
          cb({ ok: true, keys, sids });
        }, 0);
      },
      connect: ({ name } = {}) => worker().connect(name, ports),
      getURL: (rel) => 'chrome-extension://' + EXT_ID + '/' + String(rel).replace(/^\/+/, ''),
    },
    tabs: {
      query: (q, cb) => cb([active]),
      create: (props, cb) => {
        opened.push(props.url);
        if (cb) setTimeout(() => cb({ id: 100 + opened.length, url: props.url }), 0);
      },
      get: (id, cb) => {
        if (getHolds.has(id)) {
          const held = getHolds.get(id);
          getHolds.delete(id);
          held.then(() => cb(tabs.get(id)));
          return undefined;
        }
        if (tabs.has(id)) return cb(tabs.get(id));
        chrome.runtime.lastError = { message: 'No tab with id: ' + id + '.' };
        cb(undefined);
        chrome.runtime.lastError = undefined;
        return undefined;
      },
      sendMessage: (id, msg, cb) => {
        sent.push(msg);
        sentTo.push(id);
        Promise.resolve(respond(msg, tabs.get(id))).then((r) => setTimeout(() => {
          if (r !== PORT_CLOSED) {
            cb(r);
            return;
          }
          // The page went away before it answered, as Chrome reports it.
          chrome.runtime.lastError = { message: 'The message port closed before a response was received.' };
          cb(undefined);
          chrome.runtime.lastError = undefined;
        }, 0));
      },
      onUpdated: {
        addListener: (f) => { onUpdated.push(f); },
        removeListener: (f) => {
          const i = onUpdated.indexOf(f);
          if (i >= 0) onUpdated.splice(i, 1);
        },
      },
      // The tab loads the address it is sent to, and says so when done.
      update: (id, props, cb) => {
        navigations.push({ id, url: props.url });
        const t = tabs.get(id);
        if (!t) {
          chrome.runtime.lastError = { message: 'No tab with id: ' + id + '.' };
          if (cb) cb(undefined);
          chrome.runtime.lastError = undefined;
          return;
        }
        // A page that has not started to arrive ('never') has not committed:
        // as in Chrome, the tab still holds the previous page's address and title.
        if (load(id, props.url) !== 'never') {
          t.url = props.url;
          t.title = titleFor ? titleFor(props.url) : t.title;
        }
        if (cb) cb(t);
      },
      reload: (id, props, cb) => {
        reloads.push(id);
        const t = tabs.get(id);
        if (typeof props === 'function') cb = props;
        if (cb) cb();
        load(id, t.url);
      },
    },
    scripting: { executeScript: async () => {} },
    storage: {
      onChanged: { addListener: (f) => prof.listeners.push(f) },
    },
    downloads: {
      download: (opts, cb) => {
        const why = downloadFault && downloadFault(opts.filename);
        if (!why) downloads.push(opts);
        if (cb) setTimeout(() => {
          chrome.runtime.lastError = why ? { message: why } : undefined;
          cb(why ? undefined : downloads.length);
          chrome.runtime.lastError = undefined;
        }, 0);
      },
      erase: (q, cb) => { if (cb) cb([]); },
    },
  };
  chrome.storage.local = storageArea(store, prof, chrome);
  const worker = () => prof.worker || (prof.worker = makeWorker(store, prof));
  worker();
  function toWorker(msg, cb) {
    const w = worker();
    setTimeout(async () => {
      const lose = (why) => {
        chrome.runtime.lastError = { message: why };
        cb(undefined);
        chrome.runtime.lastError = undefined;
      };
      if (w.down) return lose('Could not establish connection. Receiving end does not exist.');
      const r = await w.deliver(msg);
      // Stopped by the browser after making the change, before answering.
      if (w.stopAfter && w.stopAfter(msg)) {
        w.stopAfter = null;
        w.restart();
        return lose('The message port closed before a response was received.');
      }
      if (w.loseReplies > 0) {
        w.loseReplies--;
        return lose('The message port closed before a response was received.');
      }
      cb(r);
    }, 0);
  }
  const fetched = [];
  const window = {
    FHA: {},
    // The browser's HTML parser, as far as the panel uses it (a page another
    // site sent, read for its <img> tags): tag-name selectors only.
    DOMParser: class {
      parseFromString(html) {
        const root = miniDom.parse(html);
        return {
          querySelectorAll(sel) {
            const out = [];
            const walk = (n) => {
              for (const c of n.childNodes || []) {
                if (c.nodeType !== 1) continue;
                if (c.tagName === String(sel).toUpperCase()) out.push(c);
                walk(c);
              }
            };
            walk(root);
            return out;
          },
        };
      }
    },
    fetch: async (u, init) => {
      fetched.push({ url: u, init });
      if (!fetch) throw new TypeError('Failed to fetch');
      return fetch(u, init);
    },
  };
  new Function('window', read('lib/capture-json.js'))(window);
  new Function('window', 'module', read('lib/login-values.js'))(window, undefined);
  new Function('window', read('lib/findagrave.js'))(window);
  window.FHA.findagrave.pauseMs = () => 0;
  new Function('window', read('lib/wvculture.js'))(window);
  new Function('window', 'module', read('lib/wikitree-record.js'))(window, undefined);
  window.FHA.wikitree.pauseMs = () => 0;
  new Function('window', read('lib/archiveorg-record.js'))(window);
  window.FHA.archiveorg.pauseMs = () => 0;
  new Function('window', 'OffscreenCanvas', read('lib/newspapers.js'))(window, FakeCanvas);
  window.FHA.newspapers.fullPage = async (info) => {
    // `fullPage` may also say how many "slow down" answers the download
    // waited out ({ rateHits }), as lib/newspapers.js fullPage reports them.
    const said = fullPage ? await fullPage(info) : null;
    return { pageId: info.pageId, canvas: new FakeCanvas(info.pageWidth, info.pageHeight), reduced: 0, tiles: 1,
      rateHits: (said && said.rateHits) || 0 };
  };
  window.FHA.bundle = {
    // Left as its base64 text, unless a test asks for the real bytes.
    base64ToBlob: (b, t) => new Blob([realBytes ? Buffer.from(b, 'base64') : b], { type: t }),
    async writeBundle(spec) {
      if (writeFails.has(written.length + filed.length)) {
        writeFails.delete(written.length + filed.length);
        throw new Error('the download was blocked');
      }
      written.push(spec);
      return { dir: 'fha-inbox/' + spec.bundleName, filePath: '/dl/fha-inbox/' + spec.bundleName + '/page.html' };
    },
  };
  // `host.lists` plays the download folder's record lists for the batch
  // (`{ name: text }`, kept and changed in place as the helper would);
  // `host.rewriteFails` makes every rewrite fail; `host.beforeRewrite(name)`
  // runs just before a rewrite (an agent appending to the list meanwhile).
  const hostLists = host && typeof host === 'object' && host.lists ? host.lists : {};
  const listCalls = [];
  const stampOf = (t) => 'h' + String(t).length + ':' + String(t);
  window.FHA.nativeHost = {
    hasPermission: async () => !!host,
    // `host.silent` plays a helper that never answers: 'ping' (not even whether
    // it is there) or 'checkUrl' (no question about an address).
    isAvailable: () => (host && host.silent === 'ping' ? new Promise(() => {}) : Promise.resolve(!!host)),
    // `host.maxFiles` plays the helper's per-check cap on lists read.
    async batchLists(known) {
      listCalls.push({ action: 'batchLists', known });
      const settled = new Set(known || []);
      const all = Object.keys(hostLists).filter((n) => /^batch-add.*\.(txt|json)$/i.test(n)).sort()
        .filter((name) => !settled.has(stampOf(hostLists[name])))
        .map((name) => Object.assign({ name, text: hostLists[name], stamp: stampOf(hostLists[name]) },
          host.encodings && host.encodings[name] ? { encoding: host.encodings[name] } : {}));
      const max = host.maxFiles || Infinity;
      return { ok: true, folder: '/dl/fha-inbox', files: all.slice(0, max),
        skipped: all.slice(max).map((f) => ({ name: f.name, reason: 'more lists than one check reads; it is read at the next check' })) };
    },
    // `host.held` lists the addresses the archive already has a page from.
    async checkUrl(url) {
      listCalls.push({ action: 'checkUrl', url });
      if (host.silent === 'checkUrl') return new Promise(() => {});
      return { ok: true, known: !!(host.held && host.held.includes(url)) };
    },
    async rewriteBatchList(spec) {
      listCalls.push(Object.assign({ action: 'batchListRewrite' }, spec));
      if (host.rewriteFails) return { ok: false, error: 'the disk is full' };
      if (host.beforeRewrite) host.beforeRewrite(spec.name);
      if (!(spec.name in hostLists)) return { ok: true, gone: true };
      if (stampOf(hostLists[spec.name]) !== spec.stamp) return { ok: true, changed: true };
      if (spec.text == null || !String(spec.text).trim()) {
        delete hostLists[spec.name];
        return { ok: true, removed: true };
      }
      hostLists[spec.name] = spec.text;
      return { ok: true, written: true, stamp: stampOf(spec.text) };
    },
    async sendBundle(spec) {
      if (sendFails.has(written.length + filed.length)) {
        sendFails.delete(written.length + filed.length);
        throw new Error('Error when communicating with the native messaging host.');
      }
      filed.push(spec);
      return { stub: 'inbox/' + spec.bundleName };
    },
  };
  // The batch downloads' two scripts, loaded as panel.html loads them: they
  // do nothing until panel.js installs them (switched on only).
  new Function('window', read('lib/capture-batch.js'))(window);
  new Function('window', 'chrome', read('lib/tree-leads.js'))(window, chrome);
  new Function('window', 'document', 'chrome', read('batch.js'))(window, doc, chrome);
  if (beforePanel) beforePanel(window);
  const decoded = [];
  const createImageBitmap = async (blob) => {
    decoded.push(blob);
    if (!picture) throw new Error('The source image could not be decoded.');
    return { width: picture.width, height: picture.height, close() {} };
  };
  // panel.js reads FHA as the page global that window.FHA is in a browser.
  // `crypto` is the page's Web Crypto (a global in a browser and in newer Node).
  new Function('window', 'FHA', 'document', 'chrome', 'FileReader', 'navigator', 'crypto',
    'createImageBitmap', read('panel.js'))(
    window, window.FHA, doc, chrome, FakeFileReader, {}, webcrypto, createImageBitmap
  );
  const ready = doc.ready();
  if (waitReady) {
    await ready;
    await settle();
  }
  const $ = (id) => doc.els[id];
  let nextTabId = 8;
  return {
    doc, $, tab, sent, sentTo, written, filed, decoded, writeFails, sendFails, external, fetched, ready,
    host, storage: store, storageReads, navigations, reloads, downloads, opened, window, chrome, hostLists, listCalls,
    get worker() { return worker(); },
    // A write the browser refuses: fn(key) gives the reason, or null.
    setStorageFault(fn) { prof.fault = fn; },
    setDownloadFault(fn) { downloadFault = fn; },
    // The panel is closed: its ports to the service worker close.
    close() { for (const port of ports.splice(0)) port.disconnect(); },
    // The batch box's element named `name` (its data-batch tag), or undefined.
    batchEl: (name) => doc.body.descendants().concat([doc.body]).find((e) => e.dataset && e.dataset.batch === name),
    // Hold the next tabs.get answer for tab `id` until the returned release().
    holdNextGet(id) {
      let release = null;
      getHolds.set(id, new Promise((r) => { release = r; }));
      return () => release();
    },
    async navigate(newUrl) {
      tab.url = newUrl;
      await fireUpdated(tab.id, { status: 'complete' });
      await tick();
    },
    // Another tab, opened in front of the panel's own (she clicked to it).
    openTab(newUrl) {
      const t = { id: nextTabId++, url: newUrl };
      tabs.set(t.id, t);
      active = t;
      return t;
    },
    activate(t) { active = t; },
    // A tab other than the panel's own loading a new page.
    async navigateTab(t, newUrl) {
      t.url = newUrl;
      await fireUpdated(t.id, { status: 'complete' });
      await tick();
    },
    // The two Re-read buttons (each holds its "reading…" a moment on purpose).
    async reread() {
      await $('btn-rescrape').fire('click');
      await settle();
    },
    async rereadFile() {
      await $('btn-rescrape-file').fire('click');
      await settle();
    },
    // The fetch log under the automatic-saving box, one string per line.
    log: () => $('auto-log').children.map((li) => (li.children.length
      ? li.children.map((c) => c.textContent).filter(Boolean).join(' ') : li.textContent)),
    autoBox: () => ({ cls: $('auto-box').className, text: $('auto-text').textContent }),
    async capture() {
      await $('btn-capture').fire('click');
      await settle();
    },
    result: () => $('stage-result').textContent,
    resultClass: () => $('stage-result').className,
    capJson: (spec) => spec.captureJson,
    files: (spec) => spec.assets.map((a) => a.filename),
    tickClip(title) {
      const label = $('np-clips').children.find(
        (c) => c.children && c.children[1] && c.children[1].textContent.startsWith(title));
      assert.ok(label, 'no checkbox for ' + title);
      label.children[0].checked = true;
      return label.children[0].fire('change');
    },
  };
}

// Wrap a scripted content script so the FIRST `action` message waits until
// release() - the moment to move the tab while a capture is in flight. Later
// messages answer at once. The answer is computed when released, from the tab
// as it is THEN (a content script answers from the page it is on).
function holdFirst(respond, action) {
  const h = { held: false, release: null, used: false };
  h.respond = (msg, tab) => {
    if (msg.action !== action || h.used) return respond(msg, tab);
    h.used = true;
    h.held = true;
    return new Promise((resolve) => {
      h.release = () => {
        h.held = false;
        resolve(respond(msg, tab));
      };
    });
  };
  return h;
}

module.exports = { openPanel, settle, tick, read, holdFirst, PORT_CLOSED };
