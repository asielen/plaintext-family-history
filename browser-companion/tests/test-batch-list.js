// The list of records a batch download still has to save (src/batch-list.html,
// lib/batch-list.js), and the panel button that opens it.
//
// What it guards, in the owner's terms:
//   - the list shows the records still waiting, the ones set aside with the
//     reason the batch gave, and the ones saved without all their pictures;
//     the ones already saved only when she asks;
//   - each record's link opens that record's own page, rebuilt from its
//     number, never an address stored with it;
//   - a title read off a web page is shown as words, never run as markup;
//   - an empty queue says "Nothing waiting";
//   - the page reads no queue with batch downloads switched off, and the
//     panel shows the button only with them switched on.
//
//   node --test browser-companion/tests/test-batch-list.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const CB = require('../src/lib/capture-batch.js');
const BL = require('../src/lib/batch-list.js');
const { openPanel, settle } = require('./panel-harness.js');

const SRC = path.join(__dirname, '..', 'src');
const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');

// ── a small page: elements that hold text and children, and nothing else ────
// Setting innerHTML throws: the list must never build markup from strings.

function makeEl(tag) {
  const e = {
    tagName: tag, children: [], listeners: {}, _text: '', className: '', checked: false, disabled: false,
    get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); },
    set textContent(v) { this._text = String(v); this.children = []; },
    get innerHTML() { throw new Error('innerHTML read'); },
    set innerHTML(v) { throw new Error('innerHTML set: ' + v); },
    get lastChild() { return this.children[this.children.length - 1] || null; },
    appendChild(c) { this.children.push(c); return c; },
    get firstChild() { return this.children[0] || null; },
    insertBefore(c, at) { this.children.splice(at ? this.children.indexOf(at) : this.children.length, 0, c); return c; },
    removeChild(c) { this.children.splice(this.children.indexOf(c), 1); return c; },
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
    all() { return this.children.flatMap((c) => [c, ...c.all()]); },
  };
  return e;
}
function makeDoc() {
  const els = { 'batch-list': makeEl('div'), 'show-done': makeEl('input') };
  return { els, getElementById: (id) => els[id] || null, createElement: (t) => makeEl(t) };
}
const links = (root) => root.all().filter((e) => e.tagName === 'a');
const headings = (root, tag) => root.all().filter((e) => e.tagName === tag).map((e) => e.textContent);

// ── the queues, as the batch leaves them in storage ─────────────────────────

const ledger = (items) => ({ version: 1, created: '2026-11-01T00:00:00.000Z', items, order: Object.keys(items),
  pacing: null, log: [] });

function newspapers() {
  return ledger({
    501: { id: 501, url: 'https://www.newspapers.com/article/the-fairview-champion-hartley-wedding/501/',
      title: 'Hartley wedding', persons: ['Margaret Hartley'], foundFor: ['Thomas Hartley'], state: 'queued', tries: 0 },
    502: { id: 502, url: 'https://www.newspapers.com/article/x/502/', title: 'Fire at the mill',
      state: 'failed', tries: 2, lastError: 'the clipping marks no area on its page' },
    503: { id: 503, url: 'https://www.newspapers.com/article/x/503/', title: 'Obituary of Caleb Hartley',
      state: 'partial', tries: 0, note: 'saved without the full page' },
    504: { id: 504, url: 'https://www.newspapers.com/article/x/504/', title: 'Fair results', state: 'done',
      bundle: 'fair-results-20261101' },
    // A stored address that leads off the site: never a link.
    505: { id: 505, url: 'https://elsewhere.example/article/x/505/', title: 'Odd address', state: 'queued', tries: 0 },
  });
}

function ancestry() {
  return ledger({
    // The address stored is not the record's: the link is rebuilt from the ids.
    '90001:1000001': { key: '90001:1000001', dbId: '90001', recordId: '1000001',
      url: 'https://elsewhere.example/', title: '<img src=x onerror="alert(1)">1880 census & more',
      persons: ['Calvin Hartley'], state: 'retry', tries: 1, lastError: 'the page shows no record yet',
      setAsideBefore: 'Ancestry reported trouble with this record' },
    'med:0a1b2c3d-0000-4000-8000-000000000001': { key: 'med:0a1b2c3d-0000-4000-8000-000000000001',
      mediaId: '0a1b2c3d-0000-4000-8000-000000000001',
      url: 'https://www.ancestry.com/mediaui-viewer/tree/1/person/2/media/0a1b2c3d-0000-4000-8000-000000000001',
      title: '', state: 'queued', tries: 0 },
    // An entry filed under another record's number: listed, with no link.
    '90002:2000001': { key: '90002:2000001', dbId: '90002', recordId: '2000009', title: 'Mixed up',
      state: 'queued', tries: 0 },
  });
}

const familysearch = () => ledger({
  'MXYZ-123': { fsId: 'mxyz-123', title: 'Ethel Hartley, death', state: 'queued', tries: 0 },
  'fsimg:3QS7-L9ZZ-ZZZ1': { imageId: '3QS7-L9ZZ-ZZZ1', title: 'Fairview deed book, 1871', state: 'queued', tries: 0 },
  'fsimg:3QS7-L9ZZ-ZZZ2': { imageId: '3QS7-L9ZZ-ZZZ2', title: '', state: 'queued', tries: 0 },
});
const findagrave = () => ledger({
  900000001: { memorialId: '900000001', slug: 'harriet-hartley', title: 'Harriet Hartley', state: 'failed',
    tries: 1, lastError: 'no memorial at this address' },
});

// ── the list itself ──────────────────────────────────────────────────────────

test('records are grouped as waiting, set aside, saved in part and done, in the queue order', () => {
  const s = BL.siteList(CB, 'newspapers', newspapers());
  assert.deepStrictEqual(s.groups.waiting.map((r) => r.key), ['501', '505']);
  assert.deepStrictEqual(s.groups.setAside.map((r) => r.key), ['502']);
  assert.deepStrictEqual(s.groups.partial.map((r) => r.key), ['503']);
  assert.deepStrictEqual(s.groups.done.map((r) => r.key), ['504']);
  assert.deepStrictEqual(s.counts, { waiting: 2, setAside: 1, partial: 1, done: 1 });
  const set = s.groups.setAside[0];
  assert.strictEqual(set.tries, 2);
  assert.strictEqual(set.lastError, 'the clipping marks no area on its page');
  assert.strictEqual(s.groups.partial[0].note, 'saved without the full page');
  // Who it was queued for: the people it was found for first, then the rest.
  assert.deepStrictEqual(s.groups.waiting[0].people, ['Thomas Hartley', 'Margaret Hartley']);
  // A record tried once and queued again at the end is still waiting.
  assert.strictEqual(BL.siteList(CB, 'ancestry', ancestry()).groups.waiting.length, 3);
});

test('each link is the record’s own page, rebuilt from its number, never the address stored', () => {
  const url = (site, L, key) => BL.siteList(CB, site, L).groups.waiting.concat(
    BL.siteList(CB, site, L).groups.setAside).find((r) => r.key === key).url;
  assert.strictEqual(url('ancestry', ancestry(), '90001:1000001'),
    'https://www.ancestry.com/search/collections/90001/records/1000001');
  assert.strictEqual(url('ancestry', ancestry(), 'med:0a1b2c3d-0000-4000-8000-000000000001'),
    'https://www.ancestry.com/mediaui-viewer/tree/1/person/2/media/0a1b2c3d-0000-4000-8000-000000000001');
  assert.strictEqual(url('ancestry', ancestry(), '90002:2000001'), null);
  assert.strictEqual(url('newspapers', newspapers(), '501'),
    'https://www.newspapers.com/article/the-fairview-champion-hartley-wedding/501/');
  assert.strictEqual(url('newspapers', newspapers(), '505'), null);
  assert.strictEqual(url('familysearch', familysearch(), 'MXYZ-123'),
    'https://www.familysearch.org/ark:/61903/1:1:MXYZ-123');
  assert.strictEqual(url('familysearch', familysearch(), 'fsimg:3QS7-L9ZZ-ZZZ1'),
    'https://www.familysearch.org/ark:/61903/3:1:3QS7-L9ZZ-ZZZ1');
  assert.strictEqual(url('findagrave', findagrave(), '900000001'),
    'https://www.findagrave.com/memorial/900000001/harriet-hartley');
  // The same address the batch itself sends the tab to.
  for (const [site, L] of [['ancestry', ancestry()], ['familysearch', familysearch()], ['findagrave', findagrave()]]) {
    for (const key of L.order) {
      const it = Object.assign({ key }, L.items[key]);
      const batchWould = CB.SITES[site].keyOf(it) === key ? CB.SITES[site].urlOf(it) : null;
      const row = BL.rowOf(CB, site, key, L.items[key]);
      assert.strictEqual(row.url, batchWould, site + ' ' + key);
    }
  }
});

test('the page shows titles as words, links open in a new tab, done ones only on request', () => {
  const doc = makeDoc();
  const root = doc.els['batch-list'];
  const lists = [BL.siteList(CB, 'newspapers', newspapers()), BL.siteList(CB, 'ancestry', ancestry())];
  BL.render(doc, root, lists, false);
  const all = links(root);
  const census = all.find((a) => a.href === 'https://www.ancestry.com/search/collections/90001/records/1000001');
  assert.ok(census);
  assert.strictEqual(census.textContent, '<img src=x onerror="alert(1)">1880 census & more');
  for (const a of all) {
    assert.strictEqual(a.target, '_blank');
    assert.match(a.rel, /\bnoopener\b/);
    assert.match(a.href, /^https:\/\/www\.(newspapers|ancestry)\.com\//);
  }
  const text = root.textContent;
  assert.match(text, /^Still to save: 5 records waiting, 1 set aside, 1 saved in part\. 1 already saved\./);
  assert.match(text, /Why: the clipping marks no area on its page/);
  assert.match(text, /Last time: the page shows no record yet/);
  assert.match(text, /Set aside before: Ancestry reported trouble/);
  assert.match(text, /What is missing: saved without the full page/);
  assert.match(text, /Queued for: Thomas Hartley, Margaret Hartley/);
  assert.match(text, /Tried 2 times/);
  assert.match(text, /Ancestry photo or document med:0a1b2c3d/);
  assert.doesNotMatch(text, /Fair results/);
  assert.ok(!headings(root, 'h3').some((h) => /^Already saved/.test(h)));
  BL.render(doc, root, lists, true);
  assert.match(root.textContent, /Fair results/);
  assert.ok(headings(root, 'h3').includes('Already saved (1)'));
});

test('a FamilySearch film image is named as one, with a title or without; a record is not', () => {
  const doc = makeDoc();
  const root = doc.els['batch-list'];
  BL.render(doc, root, [BL.siteList(CB, 'familysearch', familysearch())], false);
  const rows = root.all().filter((e) => e.tagName === 'li').map((e) => e.textContent);
  assert.deepStrictEqual(rows, ['Ethel Hartley, death', 'Fairview deed book, 1871FamilySearch film image',
    'FamilySearch film image 3QS7-L9ZZ-ZZZ2']);
});

test('an empty or missing queue says "Nothing waiting"', () => {
  for (const L of [undefined, null, {}, ledger({}), 'not a ledger']) {
    const s = BL.siteList(CB, 'familysearch', L);
    assert.deepStrictEqual(s.counts, { waiting: 0, setAside: 0, partial: 0, done: 0 });
  }
  const doc = makeDoc();
  const root = doc.els['batch-list'];
  BL.render(doc, root, ['newspapers', 'ancestry', 'familysearch', 'findagrave'].map((s) => BL.siteList(CB, s)), false);
  assert.match(root.textContent, /^Nothing waiting\. No records are queued\./);
  assert.deepStrictEqual(headings(root, 'h2'), ['Newspapers.com', 'Ancestry', 'FamilySearch', 'Find a Grave']);
  assert.strictEqual(links(root).length, 0);
  // Only done ones left: said so, with how many, and the done one not listed.
  const doneOnly = ledger({ 7: { memorialId: '7', title: 'Saved', state: 'done' } });
  BL.render(doc, root, [BL.siteList(CB, 'findagrave', doneOnly)], false);
  assert.match(root.textContent, /^Nothing waiting\. Every record queued has been saved \(1 record\)\./);
  assert.doesNotMatch(root.textContent, /Saved/);
});

// ── the page, booted as the browser boots it ────────────────────────────────

async function openListPage(storage) {
  const doc = makeDoc();
  const reads = [];
  const listeners = [];
  const store = JSON.parse(JSON.stringify(storage));
  const sent = [];
  const downloads = [];
  // The add-on's service worker, on the same storage.
  const worker = require('../src/lib/batch-store.js').create({ captureBatch: CB, treeLeads: require('../src/lib/tree-leads.js'),
    get: async (k) => store[k],
    set: async (o) => {
      Object.assign(store, JSON.parse(JSON.stringify(o)));
      for (const f of listeners) f(o, 'local');
    } });
  const chrome = {
    runtime: { sendMessage: (msg, cb) => {
      sent.push(msg);
      if (storage.refuse) setTimeout(() => cb({ ok: false }), 0);
      else worker.handle(msg).then(cb);
    } },
    downloads: {
      download: (opts, cb) => setTimeout(() => {
        if (!storage.refuseFile) downloads.push(opts);
        chrome.runtime.lastError = storage.refuseFile ? { message: 'Invalid filename' } : undefined;
        cb(storage.refuseFile ? undefined : downloads.length);
        chrome.runtime.lastError = undefined;
      }, 0),
    },
    storage: {
      onChanged: { addListener: (f) => listeners.push(f) },
      local: {
        get(keys, cb) {
          const out = {};
          if (Array.isArray(keys)) {
            for (const k of keys) {
              reads.push(k);
              if (k in store) out[k] = JSON.parse(JSON.stringify(store[k]));
            }
          } else {
            for (const [k, d] of Object.entries(keys)) {
              reads.push(k);
              out[k] = k in store ? store[k] : d;
            }
          }
          setTimeout(() => cb(out), 0);
        },
      },
    },
  };
  const window = { FHA: {} };
  for (const [, rel] of read('batch-list.html').matchAll(/<script src="([^"]+)"/g)) {
    new Function('window', 'document', 'chrome', read(rel))(window, doc, chrome);
  }
  await settle();
  return { doc, root: doc.els['batch-list'], reads, store, listeners, sent, downloads };
}

test('the page lists every site’s queue from the add-on’s storage, and follows a running batch', async () => {
  const p = await openListPage({ batchDownloads: true, npBatchLedger: newspapers(), ancBatchLedger: ancestry(),
    fagBatchLedger: findagrave() });
  assert.deepStrictEqual(headings(p.root, 'h2'), ['Newspapers.com', 'Ancestry', 'FamilySearch', 'Find a Grave']);
  assert.match(p.root.textContent, /Harriet Hartley/);
  assert.match(p.root.textContent, /FamilySearchNothing waiting\./);
  // A batch saves the waiting FamilySearch record meanwhile.
  p.store.fsBatchLedger = familysearch();
  for (const f of p.listeners) f({ fsBatchLedger: { newValue: p.store.fsBatchLedger } }, 'local');
  await settle();
  assert.match(p.root.textContent, /Ethel Hartley, death/);
  // "Also show the records already saved".
  assert.doesNotMatch(p.root.textContent, /Fair results/);
  p.doc.els['show-done'].checked = true;
  for (const f of p.doc.els['show-done'].listeners.change) f({});
  assert.match(p.root.textContent, /Fair results/);
});

test('the kept links are listed after the four sites, as words, and only web addresses are links', async () => {
  assert.strictEqual(BL.LEADS_KEY, require('../src/lib/tree-leads.js').STORAGE_KEY);
  const lead = (link, title) => ({ person: 'Calvin Hartley', link, title, why: 'the batch cannot save pages from example.org',
    day: '2026-12-30' });
  const p = await openListPage({ batchDownloads: true,
    treeLeads: { links: [lead('https://example.org/hartleys', '<b>county history</b>'), lead('javascript:alert(1)', 'bad'),
      Object.assign(lead('', 'Hartley family Bible'), { citation: 'In the hands of Margaret Cole' })] } });
  assert.deepStrictEqual(headings(p.root, 'h2').slice(4), ['Other sources of your tree’s people']);
  assert.deepStrictEqual(links(p.root).map((a) => [a.href, a.textContent, a.target, a.rel]),
    [['https://example.org/hartleys', '<b>county history</b>', '_blank', 'noopener noreferrer']]);
  assert.match(p.root.textContent, /2 sources the batch cannot save\..*On: Calvin HartleyWhy: the batch cannot save pages from example\.org \(2026-12-30\)RemoveHartley family BibleIn the hands of Margaret Cole/);
  delete p.store.treeLeads;
  for (const f of p.listeners) f({ treeLeads: {} }, 'local');
  await settle();
  assert.strictEqual(headings(p.root, 'h2').length, 4);
});

test('each kept link has a Remove button that asks the one writer to take it off, and says so when it cannot', async () => {
  const lead = { person: 'Calvin Hartley', link: 'https://example.org/hartleys', title: 'county history', why: 'x', day: '2026-12-30' };
  for (const refuse of [false, true]) {
    const p = await openListPage({ batchDownloads: true, refuse, npBatchLedger: newspapers(), treeLeads: { links: [lead] } });
    const buttons = p.root.all().filter((e) => e.tagName === 'button');
    assert.deepStrictEqual(buttons.map((b) => [b.textContent, b.ariaLabel]), [['Remove', 'Remove county history from this list']]);
    buttons[0].listeners.click[0]();
    await settle();
    assert.deepStrictEqual(p.sent[0], { type: 'fha-batch-leads', remove: lead });
    assert.strictEqual(/Could not remove it/.test(p.root.textContent), refuse);
    if (refuse) assert.deepStrictEqual(p.downloads, []);
  }
});

test('Remove writes the file again without the entry, set-aside records and all; a refused file is said and owed', async () => {
  const lead = (title) => ({ person: 'Calvin Hartley', link: 'https://example.org/' + title, title, why: 'x', day: '2026-12-30' });
  const npBatchLedger = newspapers();
  npBatchLedger.items[502].persons = ['Margaret Hartley'];
  for (const refuseFile of [false, true]) {
    const p = await openListPage({ batchDownloads: true, refuseFile, captureFolder: 'family', npBatchLedger,
      treeLeads: { links: [lead('history'), lead('register')], listed: 3, file: '_tree-leads-2026-12-30.json' } });
    p.root.all().find((e) => e.tagName === 'button').listeners.click[0]();
    await settle();
    assert.deepStrictEqual(p.store.treeLeads.links.map((x) => x.title), ['register']);
    assert.strictEqual(/_tree-leads-2026-12-30\.json could not be written again.*Invalid filename/.test(p.root.textContent), refuseFile);
    if (refuseFile) {
      assert.notStrictEqual(p.store.treeLeads.listed, 2, 'the file is still owed a write');
      continue;
    }
    assert.deepStrictEqual(p.downloads.map((d) => [d.filename, d.conflictAction]), [['family/_tree-leads-2026-12-30.json', 'overwrite']]);
    const body = JSON.parse(await (await fetch(p.downloads[0].url)).text());
    assert.deepStrictEqual(body.links.map((x) => x.title), ['register', 'Fire at the mill']);
    assert.strictEqual(p.store.treeLeads.listed, 2);
  }
});

test('switched off, the page reads no queue and says why', async () => {
  for (const sw of [{}, { batchDownloads: false }, { batchDownloads: 'true' }]) {
    const p = await openListPage(Object.assign({ npBatchLedger: newspapers() }, sw));
    assert.deepStrictEqual(p.reads, ['batchDownloads']);
    assert.match(p.root.textContent, /switched off in this browser/);
    assert.strictEqual(links(p.root).length, 0);
  }
});

test('no network: the list page and its library make no request; its one message goes to the kept list', () => {
  for (const rel of ['batch-list.js', 'lib/batch-list.js', 'batch-list.html']) {
    const src = read(rel);
    assert.doesNotMatch(src, /\bfetch\(|XMLHttpRequest|innerHTML|insertAdjacentHTML|document\.write|storage\.local\.set/, rel);
    assert.deepStrictEqual(src.match(/sendMessage\(.*/g) || [],
      rel === 'batch-list.js' ? ["sendMessage(Object.assign({ type: 'fha-batch-leads' }, msg), (r) => {"] : [], rel);
  }
});

// ── the panel's button ───────────────────────────────────────────────────────

test('the panel shows the button only with batch downloads switched on, and it opens the list', async () => {
  const url = 'https://www.ancestry.com/search/collections/90001/records/1000001';
  const respond = () => ({ ok: true, prefill: { url, title: 'x', people: [] } });
  for (const storage of [{}, { batchDownloads: false }, { batchDownloads: 'true' }]) {
    const off = await openPanel({ url, respond, storage });
    assert.strictEqual(off.batchEl('list'), undefined, JSON.stringify(storage));
  }
  const p = await openPanel({ url, respond, storage: { batchDownloads: true } });
  const btn = p.batchEl('list');
  assert.ok(btn);
  assert.strictEqual(btn.textContent, 'Open the list of records still to save');
  await btn.fire('click');
  await settle();
  assert.deepStrictEqual(p.opened, ['chrome-extension://fha-capture-extension/src/batch-list.html']);
  assert.strictEqual(p.batchEl('list-status').textContent, '');
  // The page it opens loads the scripts it needs, in order.
  const html = read('batch-list.html');
  const scripts = [...html.matchAll(/<script src="([^"]+)"/g)].map((m) => m[1]);
  assert.deepStrictEqual(scripts, ['lib/capture-json.js', 'lib/login-values.js', 'lib/capture-batch.js',
    'lib/tree-leads.js', 'lib/batch-list.js', 'batch-list.js']);
  // The list page points to the clear button and has none of its own.
  assert.match(html, /To clear these, use the button in the Batch downloads box\./);
  assert.doesNotMatch(read('batch-list.js') + read('lib/batch-list.js'), /clearUnsaved/);
});

// ── "Clear the records still to save", in the panel ─────────────────────────

const ANC_URL = 'https://www.ancestry.com/search/collections/90001/records/1000001';
const answer = () => ({ ok: true, prefill: { url: ANC_URL, title: 'x', people: [] } });

function mixedAncestry(pacing) {
  const L = CB.newLedger(Date.parse('2026-11-01T00:00:00Z'));
  const rec = (id) => ({ dbId: '90001', recordId: String(id) });
  CB.addRecords('ancestry', L, [rec(1), rec(2), rec(3), rec(4), rec(5), rec(6)], 'file: a.ged');
  CB.markDone(L, '90001:1', 'b1');
  CB.markSetAside(L, '90001:3', 'no record at this address');
  CB.markPartial(L, '90001:4', 'b4', 'saved without its image');
  CB.markRetry(L, '90001:5', 'the page shows no record yet');
  L.pacing = pacing || null;
  return L;
}

test('the clear button is there only with the switch on, asks with the numbers, and "No" changes nothing', async () => {
  for (const storage of [{}, { batchDownloads: false }]) {
    const off = await openPanel({ url: ANC_URL, respond: answer, storage });
    assert.strictEqual(off.batchEl('anc-clear'), undefined);
  }
  const p = await openPanel({ url: ANC_URL, respond: answer,
    storage: { batchDownloads: true, ancBatchLedger: mixedAncestry() } });
  for (const s of ['np', 'anc', 'fs', 'fag']) assert.ok(p.batchEl(s + '-clear'), s);
  assert.strictEqual(p.batchEl('anc-clear').textContent, 'Clear the records still to save…');
  assert.strictEqual(p.batchEl('anc-clear-ask').style.display, 'none');
  const before = JSON.parse(JSON.stringify(p.storage.ancBatchLedger));
  await p.batchEl('anc-clear').fire('click');
  await settle();
  assert.strictEqual(p.batchEl('anc-clear-ask').style.display, '');
  assert.strictEqual(p.batchEl('anc-clear-question').textContent, 'Remove 3 waiting, 1 set aside and 1 saved in part ' +
    'from the Ancestry queue? Records already saved are kept. Nothing in your archive or Downloads is touched.');
  await p.batchEl('anc-clear-no').fire('click');
  await settle();
  assert.strictEqual(p.batchEl('anc-clear-ask').style.display, 'none');
  assert.strictEqual(p.batchEl('anc-status').textContent, 'Nothing was cleared.');
  assert.deepStrictEqual(p.storage.ancBatchLedger, before);
  // Yes: the unsaved ones go, the done one stays, the reading copy is written.
  await p.batchEl('anc-clear').fire('click');
  await settle();
  await p.batchEl('anc-clear-yes').fire('click');
  await settle();
  const L = p.storage.ancBatchLedger;
  assert.deepStrictEqual(L.order, ['90001:1']);
  assert.match(L.log[L.log.length - 1], /cleared 5 records not yet saved/);
  assert.match(p.batchEl('anc-status').textContent, /^Cleared 5 records not yet saved\. 1 done, 0 to go\./);
  assert.ok(p.downloads.some((d) => d.filename === 'fha-inbox/_ancestry-batch-ledger.json'));
  // Nothing left: said, and no question asked.
  await p.batchEl('anc-clear').fire('click');
  await settle();
  assert.strictEqual(p.batchEl('anc-clear-ask').style.display, 'none');
  assert.match(p.batchEl('anc-status').textContent, /^Nothing to clear/);
});

test('Codex P2: records added while the question is open are kept; only the ones it counted are cleared', async () => {
  const L0 = CB.newLedger(Date.parse('2026-11-01T00:00:00Z'));
  CB.addRecords('ancestry', L0, [{ dbId: '90001', recordId: '1' }, { dbId: '90001', recordId: '2' }], 'file: a.ged');
  CB.markDone(L0, '90001:2', 'b2');
  const p = await openPanel({ url: ANC_URL, respond: answer,
    storage: { batchDownloads: true, ancBatchLedger: L0 } });
  await p.batchEl('anc-clear').fire('click');
  await settle();
  assert.match(p.batchEl('anc-clear-question').textContent, /^Remove 1 waiting from the Ancestry queue\?/);
  // A GEDCOM imported (here, or in another window) before she answers.
  const r = await p.worker.deliver({ type: 'fha-batch', id: 'other.1', site: 'ancestry',
    ops: [['addRecords', [{ dbId: '90002', recordId: '7' }], 'file: b.ged', 'b.ged']] });
  assert.ok(r.ok);
  await p.batchEl('anc-clear-yes').fire('click');
  await settle();
  const L = p.storage.ancBatchLedger;
  assert.deepStrictEqual(L.order, ['90001:2', '90002:7']);
  assert.strictEqual(L.items['90002:7'].state, 'queued');
  assert.match(p.batchEl('anc-status').textContent,
    /^Cleared 1 record not yet saved\. 1 record added since you pressed Clear was kept\. /);
});

test('the queue is never cleared while a batch runs, in this window or another', async () => {
  // Another window holds the run.
  const lease = { owner: 'another-window', site: 'findagrave', until: Date.now() + 5 * 60 * 1000 };
  const p = await openPanel({ url: ANC_URL, respond: answer,
    storage: { batchDownloads: true, ancBatchLedger: mixedAncestry(), batchLease: lease } });
  await p.batchEl('anc-clear').fire('click');
  await settle();
  assert.strictEqual(p.batchEl('anc-clear-ask').style.display, 'none');
  assert.match(p.batchEl('anc-status').textContent, /^A batch is running in another window\. Press Pause there/);
  assert.strictEqual(p.storage.ancBatchLedger.order.length, 6);
  // A question asked before the other window started: its "Yes" is refused too.
  delete p.storage.batchLease;
  await p.batchEl('anc-clear').fire('click');
  await settle();
  assert.strictEqual(p.batchEl('anc-clear-ask').style.display, '');
  p.storage.batchLease = lease;
  await p.batchEl('anc-clear-yes').fire('click');
  await settle();
  assert.match(p.batchEl('anc-status').textContent, /^A batch is running in another window/);
  assert.strictEqual(p.storage.ancBatchLedger.order.length, 6);

  // This window's own run, waiting out a "slow down" break.
  const pacing = { sinceShort: 0, shortEvery: 40, rateEvents: 1, resumeAt: Date.now() + 60 * 60 * 1000,
    resumeReason: 'ratelimit' };
  const q = await openPanel({ url: ANC_URL, respond: answer,
    storage: { batchDownloads: true, ancBatchLedger: mixedAncestry(pacing) } });
  const run = q.batchEl('anc-start').fire('click');
  await settle();
  assert.strictEqual(q.batchEl('anc-clear').disabled, true);
  await q.batchEl('anc-clear').fire('click');
  await settle();
  assert.match(q.batchEl('anc-status').textContent, /^A batch is running\. Press its Pause/);
  assert.strictEqual(q.batchEl('anc-clear-ask').style.display, 'none');
  await q.batchEl('anc-pause').fire('click');
  await run;
  await settle();
  assert.strictEqual(q.storage.ancBatchLedger.order.length, 6);
  assert.strictEqual(q.batchEl('anc-clear').disabled, false);
});
