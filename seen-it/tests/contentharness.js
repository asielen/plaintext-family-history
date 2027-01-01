// contentharness.js - run a content script under node on a pretend page.
//
// Just enough of a page for a content script to start: an empty document
// whose queries are recorded (so a test can see whether the script drew its
// pills on that page), the location, timers, and chrome.storage /
// chrome.runtime that answer with nothing. No real DOM, no network.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function fakeElement(tag) {
  const el = {
    tagName: String(tag || 'div').toUpperCase(), children: [], childNodes: [], style: {}, dataset: {},
    classList: { add() {}, remove() {}, toggle() {}, contains: (c) => String(el.className || '').split(/\s+/).includes(c) },
    innerText: '', id: '',
    appendChild(c) { el.children.push(c); c.parentNode = el; return c; },
    insertAdjacentElement() {}, setAttribute() {}, getAttribute: () => null,
    remove() { if (el.parentNode) el.parentNode.children = el.parentNode.children.filter((c) => c !== el); el.parentNode = null; },
    addEventListener() {}, querySelector: () => null, querySelectorAll: () => [], closest: () => null,
    getBoundingClientRect: () => ({ top: 0, left: 0, width: 0, height: 0 }),
  };
  // As on a page, setting the text replaces what the element held, so a badge
  // drawn again (box.textContent = '') shows only its new pills.
  let text = '';
  Object.defineProperty(el, 'textContent', {
    get: () => text,
    set: (v) => { text = String(v); el.children = []; },
    enumerable: true,
  });
  return el;
}

function loadContentScript(file, { pathname, search = '', origin, querySelector, querySelectorAll, getElementById, storage, title = '', fetch: pageFetch, clock }) {
  // The address, which a test may change (Ancestry's viewer moves to the next
  // photo without loading a new page), and the storage listeners, which a
  // test fires with fireChange (a setting switched in the toolbar window).
  const location = { pathname, search, origin, href: origin + pathname + search, hostname: new URL(origin).hostname };
  const changed = [];
  const queries = [];
  const listeners = {};
  const sent = [];
  const document = {
    scripts: [], title, visibilityState: 'visible', readyState: 'complete',
    body: fakeElement('body'), documentElement: fakeElement('html'),
    querySelectorAll: (sel) => { queries.push(sel); return querySelectorAll ? querySelectorAll(sel) : []; },
    querySelector: (sel) => { queries.push(sel); return querySelector ? querySelector(sel) : null; },
    // The page's own elements come from the test; the script's own (a badge
    // it added to the page) are found where it put them.
    getElementById: (id) => (getElementById && getElementById(id)) || document.body.children.find((c) => c.id === id) || null,
    createElement: fakeElement,
    createTextNode: (t) => ({ textContent: t }),
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
  };
  // The page's own requests, which a test hands over with fireRequests, and its clock.
  const watching = [];
  const mutations = [];
  const timers = [];
  const keep = (t) => { timers.push(t); return t; };
  const context = vm.createContext({
    document,
    location,
    chrome: {
      storage: { local: { get: async () => (storage || {}), set: async () => {} }, onChanged: { addListener(fn) { changed.push(fn); } } },
      runtime: { sendMessage: async (m) => { sent.push(m); return null; }, getURL: (p) => p },
    },
    console: { log() {}, warn() {}, error() {} },
    setTimeout: (...a) => keep(setTimeout(...a)),
    clearTimeout,
    setInterval: (...a) => keep(setInterval(...a)),
    clearInterval,
    MutationObserver: class { constructor(fn) { mutations.push(fn); } observe() {} disconnect() {} },
    PerformanceObserver: class { constructor(fn) { watching.push(fn); } observe() {} },
    performance: { now: clock || (() => Date.now()) },
    IntersectionObserver: class { observe() {} unobserve() {} disconnect() {} },
    URL, URLSearchParams,
    fetch: pageFetch || (async () => ({ ok: false, status: 0, json: async () => ({}) })),
  });
  context.window = context;
  context.window.addEventListener = () => {};
  const dir = path.join(__dirname, '..');
  // One script named alone loads the way Chrome loads it: with the files the
  // manifest lists before it (sitekeys.js), so a test fails if the manifest
  // leaves one out.
  let files = [].concat(file);
  if (files.length === 1) {
    const manifest = JSON.parse(fs.readFileSync(path.join(dir, 'manifest.json'), 'utf8'));
    const entry = manifest.content_scripts.find((cs) => (cs.js || []).includes(files[0]));
    if (entry) files = entry.js;
  }
  for (const f of files) {
    vm.runInContext(fs.readFileSync(path.join(dir, f), 'utf8'), context, { filename: f });
  }
  return {
    document,
    queries,
    listeners,
    sent,
    location,
    fireChange: (changes) => changed.forEach((fn) => fn(changes, 'local')),
    fireMutation: () => mutations.forEach((fn) => fn([])),
    fireRequests: (entries) => watching.forEach((fn) => fn({ getEntries: () => entries })),
    stop: () => { for (const t of timers) { clearTimeout(t); clearInterval(t); } },
  };
}

module.exports = { loadContentScript, fakeElement };
