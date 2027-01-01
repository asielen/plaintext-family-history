// FamilySearch tree-person pages for the tests, played by the whole of
// content.js: a Collaborate page whose comments appear only once their "View
// Comments" button is pressed, a person's tabs with their counts, and one
// Memories item at its own address. Invented people, words and numbers; the
// structure is that of saved pages.

'use strict';

const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { parse } = require('./mini-dom.js');

const sample = (name) => fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures', 'capture-samples', name + '.html'), 'utf8');
const COLLABORATE = sample('familysearch-collaborate');
const MEMORY = sample('familysearch-memory-open');

function walk(node, visit) {
  for (const c of node.childNodes || []) {
    if (c.nodeType === 1) visit(c);
    walk(c, visit);
  }
}

// One comment as the page draws it, under its day when it is the day's first.
const comment = ({ day, author, time, text }) => (day ? '<span>' + day + '</span>' : '') +
  '<div><div aria-hidden="true"><div><div>F</div></div></div><div right-aligned="false"><div><span>' + author + '</span><span>' + time +
  '</span></div><div><div><button type="button" aria-label="Open message options"><div current-is-author="false">' +
  '<div current-is-author="false">' + text.split('\n').map((l) => '<p><span>' + l + '</span></p>').join('') + '</div></div></button></div>' +
  '<div><div data-testid="popper"><ul role="menu"><li role="menuitem">Report Abuse</li></ul></div></div></div></div></div>';

// Gives each "View Comments" button of `tree` its page's behaviour: pressing it
// opens the panel under it and draws the comments of `comments[n]` (the n-th
// discussion's); with none given, the panel stays empty. Answers the presses.
function comments(tree, given, onPress) {
  const presses = [];
  const buttons = [];
  walk(tree, (e) => {
    if (e.getAttribute('data-testid') === 'toggle-comments-button') buttons.push(e);
  });
  buttons.forEach((button, n) => {
    button.click = () => {
      presses.push(n);
      if (onPress) onPress(n);
      const item = button.parentNode.parentNode.parentNode;
      walk(item, (e) => {
        if (e.getAttribute('inert') === null) return;
        delete e.attrs.inert;
        const list = (given || [])[n];
        if (list) e.childNodes = parse('<div><div>' + list.map(comment).join('') + '</div><form><p>Message</p></form></div>').childNodes;
        for (const c of e.childNodes) c.parentNode = e;
      });
    };
  });
  return presses;
}

// The whole content.js on a page, as Chrome runs it. `o`: { html, comments,
// onPress, fetch, entries, switchOn }. Waits of a second or less are not waited.
function contentScript(url, o) {
  const tree = parse(o.html);
  const listeners = [];
  const entries = o.entries || [];
  const document = { title: tree.title, cookie: 'fssessionid=fs-session-SECRET-0000', doctype: null, body: { innerText: '', textContent: '' },
    baseURI: url, documentElement: { cloneNode: () => ({ querySelector: () => null, querySelectorAll: () => [], getAttributeNames: () => [],
      outerHTML: '<html></html>' }) },
    scripts: [], images: [], querySelector: () => null, querySelectorAll: () => [], getElementById: () => null, childNodes: tree.childNodes };
  const box = { document, location: new URL(url), navigator: { userAgent: 'test' }, URL, Blob, TextDecoder,
    setTimeout: (f, ms) => setTimeout(f, ms > 1000 ? ms : 0), clearTimeout, console,
    getComputedStyle: () => ({ display: 'block', visibility: 'visible' }),
    fetch: o.fetch || (async () => { throw new Error('FamilySearch must not be asked'); }),
    performance: { now: () => 100, getEntriesByType: () => entries, setResourceTimingBufferSize: () => {} },
    FileReader: class { readAsDataURL(blob) {
      blob.arrayBuffer().then((b) => { this.result = 'data:x/x;base64,' + Buffer.from(b).toString('base64'); this.onload(); });
    } },
    chrome: { storage: { local: { get: (d, cb) => cb(Object.assign({}, d, { batchDownloads: !!o.switchOn })) } },
      runtime: { getManifest: () => ({ version: '9.9.9' }), onMessage: { addListener: (f) => listeners.push(f) } } } };
  box.window = box;
  box.self = box;
  vm.createContext(box);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'src', 'content.js'), 'utf8'), box);
  const ask = (msg) => new Promise((resolve) => listeners[0](msg, {}, (r) => resolve(JSON.parse(JSON.stringify(r)))));
  return Object.assign(ask, { tree, presses: comments(tree, o.comments, o.onPress && ((n) => o.onPress(n, entries))) });
}

module.exports = { COLLABORATE, MEMORY, comments, contentScript };
