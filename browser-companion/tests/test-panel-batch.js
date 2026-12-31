// The owner's batch downloads, driven end to end in the capture panel
// without a browser (tests/panel-harness.js). The sites are played by the
// real readers in src/lib over the scrubbed fixture pages (the fictional
// Hartleys of Fairview, invented ids), as the single-capture tests play them.
//
// What it guards, in the owner's terms:
//   - switched off (every ordinary install), the panel shows no batch box,
//     reads no batch queue, asks no page a batch question and moves no tab;
//     a record saved by hand is not noted anywhere for a batch;
//   - switched on, each record is saved as Capture saves it - the same
//     files, the same capture.json - into the download folder, even when the
//     archive connection is on;
//   - the first "slow down" stops the run, and the next Start waits out a
//     long break before its first request;
//   - a record the archive already holds (Seen It, asked about that record
//     only) is never downloaded;
//   - a page showing another record than the one queued saves nothing, and
//     that record is set aside with the reason.
//
//   node --test browser-companion/tests/test-panel-batch.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const { openPanel, settle, PORT_CLOSED } = require('./panel-harness.js');
const anc = require('../src/lib/ancestry-record.js');
const fag = require('../src/lib/findagrave-record.js');
const BS = require('../src/lib/batch-sources.js');
const { parse } = require('./mini-dom.js');

const SAMPLES = path.join(__dirname, '..', '..', 'tests', 'fixtures', 'capture-samples');
const sample = (name) => fs.readFileSync(path.join(SAMPLES, name + '.html'), 'utf8');

const CALVIN = 'https://www.ancestry.com/search/collections/90001/records/1000001';
const HARRIET = 'https://www.ancestry.com/search/collections/90001/records/1000002';
const ETHEL = 'https://www.ancestry.com/search/collections/90002/records/2000001';
const PAGES = {
  [CALVIN]: 'ancestry-record-census',
  [HARRIET]: 'ancestry-record-census',
  [ETHEL]: 'ancestry-record-death-index',
};
const ON = { batchDownloads: true };
const BATCH_ACTIONS = ['newspapersList', 'ancestryPersonSources', 'ancestryPersonGallery', 'familysearchPersonSources',
  'findagraveLinks'];

// Ancestry, as content.js composes the lib for each record page. `image` is
// how the scan fetch answers; `shows` makes every page show that record
// (a site that redirects the batch to another record).
function ancestrySite({ image, shows } = {}) {
  return (msg, tab) => {
    const url = shows || tab.url;
    const doc = parse(sample(PAGES[url] || 'ancestry-record-census'));
    switch (msg.action) {
      case 'prefill':
        return { ok: true, prefill: { url: tab.url, title: doc.title, people: [], recipeHint: 'ancestry',
          ancestryRecord: !!anc.ancParseRecordPage(tab.url) } };
      case 'ancestryRecordInfo': {
        const info = anc.ancRecordFrom(doc, url, { title: doc.title, origin: 'https://www.ancestry.com' });
        if (!info.ok) return info;
        info.hints = anc.ancHints(info.record, info.fields);
        info.title = anc.ancTitle(info.record, msg.formTitle);
        return info;
      }
      case 'ancestryImage':
        return image || { ok: true, base64: 'AAAA', ext: 'jpg', contentType: 'image/jpeg' };
      case 'pagehtml': return { ok: true, html: '<html>' + doc.title + '</html>' };
      case 'singlefile': return { ok: true, html: '<html>copy of ' + tab.url + '</html>' };
      default: return { ok: false, error: 'unexpected ' + msg.action };
    }
  };
}

// A queue already in storage, as the batch (or the archive copy's 0.6.x
// batch) leaves it.
function ancLedger(urls) {
  const L = { version: 1, created: '2026-11-01T00:00:00.000Z', items: {}, order: [], pacing: null, log: [] };
  for (const u of urls) {
    const id = anc.ancParseRecordPage(u);
    const key = id.dbId + ':' + id.recordId;
    L.items[key] = { key, url: u, dbId: id.dbId, recordId: id.recordId, persons: [], title: '', state: 'queued', tries: 0 };
    L.order.push(key);
  }
  return L;
}

// No waiting in tests: the gaps and settles are zero, the breaks stay real -
// in the panel (settles, list pauses) and in the service worker (the gaps and
// breaks it plans). Answers both: set a range on each to change it.
function quick(p) {
  const both = [p.window.FHA.captureBatch.PACING, p.worker.PACING];
  for (const P of both) {
    P.betweenMs = [0, 0];
    P.settleMs = [0, 0];
    P.listPauseMs = [0, 0];
    P.shortBreakMs = [0, 0];
    P.askRetryMs = 1;
    P.readRetryMs = 1;
    P.loadTimeoutMs = 40;
    P.loadRetryMs = 40;
    P.loadReloadMs = 40;
  }
  // Reads as the service worker's PACING; set() changes a range in both.
  return Object.assign(Object.create(p.worker.PACING), { set(k, v) { for (const P of both) P[k] = v; } });
}

async function start(p, site) {
  await p.batchEl(site + '-start').fire('click');
  await settle();
}

// The bundle name's time and random token differ by construction.
const stripName = (n) => n.replace(/-\d{8}-\d{6}(-\d{3})?-[0-9a-z]{6}$/, '');
async function snapshot(spec) {
  const files = [];
  for (const a of spec.assets) files.push([a.filename, await a.blob.text()]);
  return { name: stripName(spec.bundleName), pageHtml: spec.pageHtml, captureJson: spec.captureJson, files };
}

// ── switched off ─────────────────────────────────────────────────────────────

test('switched off: no batch box, no queue read, no batch question, no tab moved - and on, the box is there', async () => {
  for (const storage of [{}, { batchDownloads: false }, { batchDownloads: 'true' }, { batchDownloads: 1 }]) {
    // A queue left in storage by an earlier install changes nothing.
    const p = await openPanel({ url: CALVIN, respond: ancestrySite(),
      storage: Object.assign({ ancBatchLedger: ancLedger([CALVIN, ETHEL]) }, storage) });
    assert.strictEqual(p.batchEl('box'), undefined, 'batch box shown with ' + JSON.stringify(storage));
    // Nothing but the drop zone's file picker is added to the page.
    assert.deepStrictEqual(p.doc.body.children.map((c) => c.tagName), ['input']);
    assert.ok(p.storageReads.includes('batchDownloads'), 'the switch is read');
    for (const k of ['npBatchLedger', 'ancBatchLedger', 'fsBatchLedger', 'fagBatchLedger']) {
      assert.ok(!p.storageReads.includes(k), k + ' read with the switch off');
    }
    // An ordinary capture: saved as always, and noted in no batch queue.
    await p.capture();
    assert.strictEqual(p.written.length, 1, p.result());
    assert.deepStrictEqual(p.storage.ancBatchLedger, ancLedger([CALVIN, ETHEL]));
    assert.deepStrictEqual(p.sent.filter((m) => BATCH_ACTIONS.includes(m.action)), []);
    assert.deepStrictEqual(p.navigations, []);
    assert.deepStrictEqual(p.downloads, []);
  }
  // The same panel with the switch on shows the box (so the test above
  // could see one if it were there).
  const on = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: ON });
  assert.ok(on.batchEl('box'));
  assert.ok(on.batchEl('anc-start') && on.batchEl('np-start') && on.batchEl('fs-start') && on.batchEl('fag-start'));
});

test('switched off, the panel never calls the batch code at all; switched on, it does', async () => {
  for (const on of [false, true]) {
    let installed = 0;
    const p = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: on ? ON : {},
      beforePanel: (w) => {
        const real = w.FHA.batchPanel.install;
        w.FHA.batchPanel.install = (hooks) => {
          installed++;
          return real(hooks);
        };
      } });
    await p.capture();
    assert.strictEqual(p.written.length, 1, p.result());
    assert.strictEqual(installed, on ? 1 : 0);
  }
});

// ── switched on: each record as Capture saves it ─────────────────────────────

test('switched on: each queued record is staged exactly as a single Capture of it stages it', async () => {
  // Single captures, one fresh panel each, the ordinary way.
  const single = [];
  for (const url of [CALVIN, ETHEL]) {
    const s = await openPanel({ url, respond: ancestrySite() });
    await s.capture();
    assert.strictEqual(s.written.length, 1, s.result());
    single.push(await snapshot(s.written[0]));
  }
  // The batch, from a panel opened on another Ancestry record.
  const p = await openPanel({ url: HARRIET, respond: ancestrySite(), storage: Object.assign({}, ON,
    { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }) });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN, ETHEL]);
  assert.strictEqual(p.written.length, 2, p.batchEl('anc-status').textContent);
  for (let i = 0; i < 2; i++) assert.deepStrictEqual(await snapshot(p.written[i]), single[i]);
  // Done, each with the bundle that holds it; the reading copy written.
  const L = p.storage.ancBatchLedger;
  assert.deepStrictEqual(L.order.map((k) => L.items[k].state), ['done', 'done']);
  assert.strictEqual(L.items['90001:1000001'].bundle, p.written[0].bundleName);
  assert.ok(p.downloads.some((d) => d.filename === 'fha-inbox/_ancestry-batch-ledger.json' &&
    d.conflictAction === 'overwrite'));
  assert.match(p.batchEl('anc-status').textContent, /^Finished\. 2 done, 0 to go\./);
  // Capture is the owner's again.
  assert.strictEqual(p.$('btn-capture').disabled, false);
});

test('switched on: a batch stages to the download folder even with the archive connection on', async () => {
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: true,
    storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([ETHEL]) }) });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 1);
  assert.strictEqual(p.filed.length, 0);
  // ...while Capture by hand still files straight in.
  p.$('btn-capture').disabled = false;
  await p.capture();
  assert.strictEqual(p.filed.length, 1, p.result());
});

test('switched on: two people on one census page - the page is downloaded once', async () => {
  const p = await openPanel({ url: ETHEL, respond: ancestrySite(), storage: Object.assign({}, ON,
    { ancBatchLedger: ancLedger([CALVIN, HARRIET]) }) });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 2);
  assert.deepStrictEqual(p.sent.filter((m) => m.action === 'ancestryImage').length, 1);
  assert.match(p.storage.ancBatchLedger.items['90001:1000002'].note, /^page already saved in the capture of/);
});

// ── slow down ────────────────────────────────────────────────────────────────

test('the first "slow down" stops the run; the next Start waits out the break before any request', async () => {
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON,
    { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
  respond: ancestrySite({ image: { ok: false, error: 'the Ancestry image service returned HTTP 429' } }) });
  const P = quick(p);
  const t0 = Date.now();
  await start(p, 'anc');
  // Calvin's index was saved (as Capture saves it when the scan will not
  // come) and the run stopped there: Ethel was never asked for.
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.strictEqual(p.written.length, 1);
  const L = p.storage.ancBatchLedger;
  // Saved without its scan: in part, so a later Start comes back for it.
  assert.strictEqual(L.items['90001:1000001'].state, 'partial');
  assert.strictEqual(L.items['90001:1000001'].imageKey, 'img:90001:4000123_00045');
  assert.match(L.items['90001:1000001'].note, /HTTP 429/);
  assert.strictEqual(L.items['90002:2000001'].state, 'queued');
  assert.ok(L.pacing.resumeAt >= t0 + P.rateBreakMs[0], 'a long break before the next request');
  assert.match(p.batchEl('anc-status').textContent, /^Stopped: Ancestry asked us to slow down/);
  assert.strictEqual(p.$('btn-capture').disabled, false);

  // Start again at once: it waits, asking nothing of anyone, until Pause.
  P.rateBreakMs = [60 * 60 * 1000, 60 * 60 * 1000];
  const run = p.batchEl('anc-start').fire('click');
  await settle();
  assert.match(p.batchEl('anc-status').textContent, /asked us to slow down, so the batch waits/);
  const asked = p.sent.length;
  await p.batchEl('anc-pause').fire('click');
  await run;
  await settle();
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.strictEqual(p.sent.length, asked);
  assert.match(p.batchEl('anc-status').textContent, /^Paused\./);
});

// Find a Grave, as content.js composes the lib, and its image host.
function fagSite() {
  return async (msg, tab) => {
    const doc = parse(sample('findagrave-memorial'));
    switch (msg.action) {
      case 'prefill': {
        const info = fag.fagMemorialFrom(doc, tab.url, {});
        return { ok: true, prefill: { url: tab.url, title: fag.fagTitle(info.record), recipeHint: 'findagrave',
          people: [info.record.name], findagraveMemorial: !!fag.fagParseMemorial(tab.url) } };
      }
      case 'findagraveMemorialInfo': {
        const info = fag.fagMemorialFrom(doc, tab.url, { today: msg.today });
        if (!info.ok) return info;
        info.hints = fag.fagHints(info.record);
        info.title = fag.fagTitle(info.record);
        return info;
      }
      case 'findagraveGallery': {
        const got = await fag.fagGallery(msg.memorialId, msg.slug, {
          fetch: async () => ({ ok: true, status: 200, text: async () => sample('findagrave-memorial-photos') }),
          parse, base: 'https://www.findagrave.com',
        });
        const counts = {};
        for (const ph of got.photos || []) ph.role = fag.fagPhotoRole(ph.type, counts);
        return got;
      }
      case 'pagehtml': return { ok: true, html: '<html>' + tab.url + '</html>' };
      case 'singlefile': return { ok: true, html: '<html>copy of ' + tab.url + '</html>' };
      default: return { ok: false, error: 'unexpected ' + msg.action };
    }
  };
}
const FAG_CALVIN = 'https://www.findagrave.com/memorial/900000001/calvin-george-hartley';

test('Find a Grave: a 429 from the photo host stops the run after that memorial, no photo asked for after it', async () => {
  const L = { version: 1, items: {}, order: [], log: [] };
  for (const [id, slug] of [['900000001', 'calvin-george-hartley'], ['900000002', 'harriet-frances-hartley']]) {
    L.items[id] = { key: id, memorialId: id, slug, url: 'https://www.findagrave.com/memorial/' + id + '/' + slug,
      persons: [], title: '', state: 'queued', tries: 0 };
    L.order.push(id);
  }
  const p = await openPanel({ url: FAG_CALVIN, respond: fagSite(), storage: Object.assign({}, ON, { fagBatchLedger: L }),
    fetch: async (url) => ({ ok: false, status: 429, url, headers: { get: () => 'text/html' } }) });
  quick(p);
  await start(p, 'fag');
  // One photo asked for, refused with 429; no other photo, no other memorial.
  assert.strictEqual(p.fetched.length, 1);
  assert.match(p.fetched[0].url, /^https:\/\/images\.findagrave\.com\/photos\//);
  assert.strictEqual(p.fetched[0].init.credentials, 'omit');
  assert.strictEqual(p.fetched[0].init.redirect, 'error');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [FAG_CALVIN]);
  assert.strictEqual(p.written.length, 1);
  const out = p.storage.fagBatchLedger;
  assert.strictEqual(out.items['900000001'].state, 'partial');
  assert.strictEqual(out.items['900000002'].state, 'queued');
  assert.ok(out.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
  assert.match(p.batchEl('fag-status').textContent, /^Stopped: Find a Grave asked us to slow down/);
});

// ── FamilySearch: the login stays with FamilySearch ─────────────────────────

const fsr = require('../src/lib/familysearch-record.js');
const FIX = JSON.parse(fs.readFileSync(path.join(SAMPLES, 'familysearch-gedcomx.json'), 'utf8'));
const TOKEN = 'fs-session-SECRET-0000';
const ark = (id) => 'https://www.familysearch.org/ark:/61903/1:1:' + id;

// FamilySearch, as content.js composes the lib, with every request recorded.
// `over(url)` may answer a request instead (a status number, or a response).
function familysearchSite(calls, over) {
  const fetch = async (url, init) => {
    calls.push({ url, auth: !!(init && init.headers && init.headers.Authorization) });
    const o = over && over(url);
    if (typeof o === 'number') return { ok: false, status: o, text: async () => '' };
    if (o) return o;
    const j = (x) => ({ ok: true, status: 200, text: async () => JSON.stringify(x) });
    let m = /\/ark:\/61903\/1:1:([A-Z0-9-]+)$/.exec(url);
    if (m && FIX.records[m[1]]) return j(FIX.records[m[1]]);
    m = /\/ark:\/61903\/3:1:([A-Z0-9-]+)$/.exec(url);
    if (m && FIX.images[m[1]]) return j(FIX.images[m[1]]);
    if (/dist\.jpg$/.test(url)) {
      return { ok: true, status: 200, blob: async () => new Blob([Buffer.alloc(40 * 1024)], { type: 'image/jpeg' }) };
    }
    return { ok: false, status: 404, text: async () => '' };
  };
  const answer = async (msg, tab) => {
    const deps = { fetch, base: tab.url, token: TOKEN, toBase64: async (b) => Buffer.from(await b.arrayBuffer()).toString('base64') };
    const rec = fsr.fsParseRecordPage(tab.url);
    switch (msg.action) {
      case 'prefill':
        return { ok: true, prefill: { url: tab.url, title: 'A FamilySearch page', people: [], recipeHint: 'familysearch',
          familysearchRecord: !!rec } };
      case 'familysearchImageCheck': {
        const info = await fsr.fsRecordInfo(tab.url, deps);
        if (!info.ok) return { ok: false, error: info.error };
        return Object.assign({}, await fsr.fsImageCheck(info.record.imageId, deps), { record: true, fsId: info.record.fsId });
      }
      case 'familysearchRecordInfo': {
        const info = await fsr.fsRecordInfo(tab.url, deps);
        if (info.ok) info.bundleTitle = fsr.fsTitle(info.record, msg.formTitle, '');
        return info;
      }
      case 'familysearchImage':
        return fsr.fsImage(msg.imageId, deps).catch((e) => ({ ok: false, error: String((e && e.message) || e) }));
      case 'pagehtml': return { ok: true, html: '<html>FamilySearch page ' + tab.url + '</html>' };
      case 'singlefile': return { ok: true, html: '<html>copy of ' + tab.url + '</html>' };
      default: return { ok: false, error: 'unexpected ' + msg.action };
    }
  };
  return Object.assign(answer, { fetch });
}

// A record whose image description points off FamilySearch (a moved CDN, a
// tampered answer): the census record, re-pointed at the fixture's HRT1-EVIL.
FIX.records['HRT1-EVR1'] = JSON.parse(JSON.stringify(FIX.records['HRT1-CEN1'])
  .replace(/1:1:HRT1-CEN1/g, '1:1:HRT1-EVR1').replace(/3:1:HRT1-IMG1/g, '3:1:HRT1-EVIL'));
const fsLedger = (ids) => {
  const L = { version: 1, items: {}, order: [], log: [] };
  for (const id of ids) {
    L.items[id] = { key: id, fsId: id, url: ark(id), persons: [], title: '', state: 'queued', tries: 0 };
    L.order.push(id);
  }
  return L;
};

test('FamilySearch: each record saved with its data; the login went to FamilySearch only, never to the address its answer named elsewhere', async () => {
  const calls = [];
  const p = await openPanel({ url: ark('HRT1-CEN2'), respond: familysearchSite(calls),
    storage: Object.assign({}, ON, { fsBatchLedger: fsLedger(['HRT1-EVR1', 'HRT1-DTH1']) }) });
  quick(p);
  await start(p, 'fs');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [ark('HRT1-EVR1'), ark('HRT1-DTH1')]);
  assert.strictEqual(p.written.length, 2, p.batchEl('fs-status').textContent);
  assert.ok(p.files(p.written[0]).includes('record-data.json'));
  // Both kinds of request happened: with the login, to FamilySearch...
  assert.ok(calls.some((c) => c.auth), 'no request carried the login');
  for (const c of calls) {
    if (c.auth) assert.match(c.url, /^https:\/\/([a-z0-9-]+\.)*familysearch\.org\//, c.url);
  }
  // ...and to the address elsewhere, without it.
  const away = calls.filter((c) => /familysearch\.org\.evil\.com/.test(c.url));
  assert.ok(away.length > 0, 'the off-site image address was never asked');
  assert.ok(away.every((c) => !c.auth), 'the login went off FamilySearch');
});

test('FamilySearch: a record restricted to a FamilySearch center is set aside, and the run goes on (F6/F13)', async () => {
  const calls = [];
  const p = await openPanel({ url: ark('HRT1-CEN2'), storage: Object.assign({}, ON,
    { fsBatchLedger: fsLedger(['HRT1-CEN1', 'HRT1-DTH1']) }),
  respond: familysearchSite(calls, (u) => (/\/ark:\/61903\/1:1:HRT1-CEN1$/.test(u) ? 403 : null)) });
  quick(p);
  await start(p, 'fs');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [ark('HRT1-CEN1'), ark('HRT1-DTH1')]);
  const L = p.storage.fsBatchLedger;
  assert.strictEqual(L.items['HRT1-CEN1'].state, 'failed');
  assert.match(L.items['HRT1-CEN1'].lastError, /restricted to a FamilySearch center/);
  assert.strictEqual(L.items['HRT1-DTH1'].state, 'done');
  assert.strictEqual(p.written.length, 1);
});

// ── never twice ──────────────────────────────────────────────────────────────

test('a record Seen It says the archive holds is never downloaded; Seen It is asked about that record only', async () => {
  const p = await openPanel({ url: HARRIET, respond: ancestrySite(),
    seenIt: { 'rec:90001:1000001': { state: 'filed', sid: 'S-0a1b2c3d4e' } },
    storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }) });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [ETHEL]);
  assert.strictEqual(p.written.length, 1);
  const L = p.storage.ancBatchLedger;
  assert.strictEqual(L.items['90001:1000001'].state, 'done');
  assert.strictEqual(L.items['90001:1000001'].bundle, '(already in the archive, source S-0a1b2c3d4e)');
  // Only narrow questions, by key - never "everything you know".
  assert.ok(p.external.length >= 2);
  for (const e of p.external) {
    assert.ok(Array.isArray(e.msg.keys) && !('prefix' in e.msg), JSON.stringify(e.msg));
  }
  assert.deepStrictEqual(p.external[0].msg.keys, ['rec:90001:1000001']);
});

test('a record saved by hand joins the queue as done, so a batch never downloads it again', async () => {
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: Object.assign({}, ON,
    { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }) });
  quick(p);
  await p.capture();
  await settle();
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'done');
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].note, 'saved by hand');
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [ETHEL]);
  assert.strictEqual(p.written.length, 2);
});

// ── the wrong record ─────────────────────────────────────────────────────────

test('a page showing another record than the one queued saves nothing; that one is set aside and the run goes on', async () => {
  const p = await openPanel({ url: ETHEL, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }),
    respond: ancestrySite({ shows: HARRIET }) });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 0);
  assert.strictEqual(p.sent.filter((m) => m.action === 'ancestryImage').length, 0, 'nothing downloaded');
  const it = p.storage.ancBatchLedger.items['90001:1000001'];
  assert.strictEqual(it.state, 'failed');
  assert.match(it.lastError, /Ancestry record 90001:1000002, not the one queued/);
  assert.match(p.batchEl('anc-status').textContent, /^Finished\. 0 done, 0 to go, 1 set aside\./);
});

test('only an address built from a checked id is visited, whatever an older queue stored', async () => {
  const L = ancLedger([CALVIN]);
  // A queue from an older copy: a stored address elsewhere, and an id that is not one.
  L.items['90001:1000001'].url = 'https://evil.example/steal?from=ancestry';
  L.items['9/../x:1'] = { key: '9/../x:1', dbId: '9/../x', recordId: '1', url: 'https://evil.example/2',
    persons: [], state: 'queued', tries: 0 };
  L.order.push('9/../x:1');
  const p = await openPanel({ url: ETHEL, respond: ancestrySite(), storage: Object.assign({}, ON, { ancBatchLedger: L }) });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.strictEqual(p.written.length, 1);
  assert.strictEqual(p.storage.ancBatchLedger.items['9/../x:1'].state, 'failed');
});

test('one batch at a time: a batch running in another panel window keeps this Start from asking anything', async () => {
  const lease = { owner: 'another-window', site: 'findagrave', until: Date.now() + 5 * 60 * 1000 };
  const p = await openPanel({ url: ETHEL, respond: ancestrySite(), storage: Object.assign({}, ON,
    { ancBatchLedger: ancLedger([CALVIN]), batchLease: lease }) });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations, []);
  assert.strictEqual(p.written.length, 0);
  assert.match(p.batchEl('anc-status').textContent, /^A batch is running in another window/);
  assert.deepStrictEqual(p.storage.batchLease, lease);
  // A lease run out (its panel was closed mid-run) holds nothing up; this
  // run's own lease is let go when it ends.
  p.storage.batchLease = Object.assign({}, lease, { until: Date.now() - 1 });
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.strictEqual(p.storage.batchLease, undefined);
});

test('a GEDCOM from the tree fills the queue, with the people each record is cited for', async () => {
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: ON });
  const ged = [
    '0 HEAD', '0 @I1@ INDI', '1 NAME Calvin /Hartley/', '1 BIRT', '2 SOUR @S1@', '3 _APID 1,90001::1000001',
    '0 @I2@ INDI', '1 NAME Ethel /Hartley/', '1 DEAT', '2 SOUR @S2@', '3 _APID 1,90002::2000001',
    '1 RESI', '2 SOUR @S1@', '3 _APID 1,90001::1000001', '0 TRLR',
  ].join('\r\n');
  const input = p.batchEl('anc-file');
  input.files = [{ name: 'hartley-tree.ged', text: async () => ged }];
  await input.fire('change');
  await settle();
  const L = p.storage.ancBatchLedger;
  assert.deepStrictEqual(L.order, ['90001:1000001', '90002:2000001']);
  assert.deepStrictEqual(L.items['90001:1000001'].persons, ['Calvin Hartley', 'Ethel Hartley']);
  assert.strictEqual(L.items['90001:1000001'].url, CALVIN);
  assert.match(p.batchEl('anc-status').textContent, /hartley-tree\.ged: 2 found, 2 new to the queue/);
});

test('Capture by hand waits while a batch moves the tab', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const base = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }),
    respond: async (msg, tab) => {
      if (msg.action === 'ancestryRecordInfo') await gate;
      return base(msg, tab);
    } });
  quick(p);
  const run = p.batchEl('anc-start').fire('click');
  await settle();
  p.$('btn-capture').disabled = false; // even if she could press it
  await p.capture();
  assert.match(p.result(), /^A batch download is moving this tab/);
  release();
  await run;
  await settle();
  assert.strictEqual(p.written.length, 1);
});

// ── Newspapers.com: every clipping she made ─────────────────────────────────

const ME = { id: 7, username: 'HartleyResearch' };
const NP_A = 'https://www.newspapers.com/article/the-fairview-gazette-obituary/101/';
const NP_B = 'https://www.newspapers.com/article/the-fairview-gazette-wedding/202/';
const NP_LIST = 'https://www.newspapers.com/clippings/my-clippings/';

function npClip(id, title, url) {
  return {
    id, pageId: 5550001, title, tags: '', userId: ME.id, username: ME.username,
    rects: [{ x: 10, y: 20, w: 300, h: 400, rotation: 0 }], pageDate: '1931-03-03', pageNo: '5',
    publication: { name: 'The Fairview Gazette', location: 'Fairview, Kansas' }, url,
  };
}
function npInfo(clip) {
  return {
    ok: true, kind: 'article', focusClipId: clip.id, pageId: 5550001, pageWidth: 3000, pageHeight: 4000,
    token: 'eyJ.test.pass', me: ME, publication: { name: 'The Fairview Gazette', location: 'Fairview, Kansas' },
    pageDate: '1931-03-03', pageNo: '5', ownClips: [clip], unusable: [], openedUnusable: false,
    otherClipCount: 0, focusOwner: null,
  };
}
function npSite(lists) {
  const pages = { [NP_A]: npClip(101, 'Obituary for Calvin Hartley', NP_A), [NP_B]: npClip(202, 'Hartley wedding', NP_B) };
  return (msg, tab) => {
    switch (msg.action) {
      case 'prefill':
        return { ok: true, prefill: { url: tab.url, title: 'A page', people: [], recipeHint: 'newspapers', newspapers: true } };
      case 'newspapersInfo': return pages[tab.url] ? npInfo(pages[tab.url]) : { ok: false, error: 'not a clipping page' };
      case 'newspapersList': return lists.shift();
      case 'pagehtml': return { ok: true, html: '<html>' + tab.url + '</html>' };
      case 'singlefile': return { ok: true, html: '<html>copy of ' + tab.url + '</html>' };
      case 'newspapersClipText': return { ok: true, ocr: { text: 'machine text', complete: true } };
      default: return { ok: false, error: 'unexpected ' + msg.action };
    }
  };
}
const listed = (id, title, url, who) => ({ clipping_id: id, page_id: 5550001, title, url,
  user_username: who || ME.username, created: '2025-01-0' + (id % 9) + 'T00:00:00Z' });

test('Newspapers.com: only her own clippings are queued, and a page that met a "slow down" stops the run once saved', async () => {
  const lists = [{ ok: true, user: ME.username, more: false, nextCursor: null, clippings: [
    listed(101, 'Obituary for Calvin Hartley', '/article/the-fairview-gazette-obituary/101/'),
    listed(202, 'Hartley wedding', NP_B),
    listed(303, 'Someone else\'s clipping', '/article/x/303/', 'otherclipper'),
    listed(404, 'An address off the site', 'https://example.org/article/404/'),
  ] }];
  let pageDownloads = 0;
  const p = await openPanel({ url: NP_A, respond: npSite(lists), storage: ON,
    fullPage: () => ({ rateHits: ++pageDownloads === 1 ? 1 : 0 }) });
  quick(p);
  await start(p, 'np');
  const L = p.storage.npBatchLedger;
  assert.deepStrictEqual(L.order, ['101', '202']);
  assert.strictEqual(L.user, ME.username);
  assert.deepStrictEqual(p.sent.filter((m) => m.action === 'newspapersList').map((m) => m.cursor), [0]);
  // The list page, then the first clipping - saved, then the run stopped.
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [NP_LIST, NP_A]);
  assert.strictEqual(p.written.length, 1);
  assert.strictEqual(p.capJson(p.written[0]).url, NP_A);
  assert.strictEqual(L.items['101'].state, 'done');
  assert.strictEqual(L.items['202'].state, 'queued');
  assert.ok(L.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
  assert.match(p.batchEl('np-status').textContent, /^Stopped: Newspapers\.com asked us to slow down while this one was saved/);
});

// ── PR #224 audit: one record never holds up the queue ──────────────────────

const NP_C = 'https://www.newspapers.com/article/the-fairview-gazette-reunion/505/';
function npPages(infoFor) {
  const base = npSite([]);
  return (lists) => (msg, tab) => {
    if (msg.action === 'newspapersList') return lists.shift();
    if (msg.action === 'newspapersInfo' && infoFor[tab.url]) return infoFor[tab.url]();
    return base(msg, tab);
  };
}

test('Newspapers.com: a clipping that marks no area is set aside (alone, or beside a usable one) and the run goes on (F1/F6/F13)', async () => {
  const lists = [{ ok: true, user: ME.username, more: false, nextCursor: null, clippings: [
    listed(101, 'Unusable alone', NP_A), listed(202, 'Unusable beside another', NP_B), listed(505, 'Reunion', NP_C),
  ] }];
  const other = npClip(303, 'A usable one on the same page', 'https://www.newspapers.com/article/x/303/');
  const respond = npPages({
    [NP_A]: () => Object.assign(npInfo(npClip(101, 'Unusable alone', NP_A)), { ownClips: [], openedUnusable: true }),
    [NP_B]: () => Object.assign(npInfo(npClip(202, 'Unusable beside another', NP_B)), { ownClips: [other], openedUnusable: true }),
    [NP_C]: () => npInfo(npClip(505, 'Reunion', NP_C)),
  })(lists);
  const p = await openPanel({ url: NP_A, respond, storage: ON });
  quick(p);
  await start(p, 'np');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [NP_LIST, NP_A, NP_B, NP_C]);
  const L = p.storage.npBatchLedger;
  assert.strictEqual(L.items['101'].state, 'failed');
  assert.match(L.items['101'].lastError, /marks no area/);
  assert.strictEqual(L.items['202'].state, 'failed');
  assert.match(L.items['202'].lastError, /tick at least one|marks no area/);
  assert.strictEqual(L.items['505'].state, 'done');
  assert.strictEqual(p.written.length, 1);
  assert.strictEqual(p.capJson(p.written[0]).url, NP_C);
  assert.match(p.batchEl('np-status').textContent, /^Finished\. 1 done, 0 to go, 2 set aside\./);
});

test('Newspapers.com: a page showing another of her clippings than the one queued saves nothing, and fetches no page (F18)', async () => {
  const lists = [{ ok: true, user: ME.username, more: false, nextCursor: null, clippings: [listed(202, 'Hartley wedding', NP_B)] }];
  let pageDownloads = 0;
  const respond = npPages({ [NP_B]: () => npInfo(npClip(101, 'Obituary for Calvin Hartley', NP_A)) })(lists);
  const p = await openPanel({ url: NP_A, respond, storage: ON, fullPage: () => { pageDownloads++; return {}; } });
  quick(p);
  await start(p, 'np');
  assert.strictEqual(p.written.length, 0);
  assert.strictEqual(pageDownloads, 0, 'the newspaper page was downloaded');
  const it = p.storage.npBatchLedger.items['202'];
  assert.strictEqual(it.state, 'failed');
  assert.match(it.lastError, /not the one queued \(202\)/);
});

test('Newspapers.com: a capture that met a "slow down" but saved nothing still starts the break (F10/F16)', async () => {
  const lists = [{ ok: true, user: ME.username, more: false, nextCursor: null, clippings: [
    listed(101, 'Obituary for Calvin Hartley', NP_A), listed(202, 'Hartley wedding', NP_B)] }];
  const p = await openPanel({ url: NP_A, respond: npSite(lists), storage: ON, fullPage: () => ({ rateHits: 1 }) });
  quick(p);
  p.writeFails.add(0);
  await start(p, 'np');
  assert.strictEqual(p.written.length, 0);
  const L = p.storage.npBatchLedger;
  assert.strictEqual(L.items['101'].state, 'queued');
  assert.ok(L.pacing.resumeAt > Date.now() + 25 * 60 * 1000, 'no break after the slow down');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [NP_LIST, NP_A]);
  assert.match(p.batchEl('np-status').textContent, /^Stopped: Newspapers\.com asked us to slow down/);
});

test('saved in part: the next Start asks Seen It about the missing scan, not the record, and captures it again (F2/F8/F14)', async () => {
  let image = { ok: false, error: 'the Ancestry image service returned HTTP 429' };
  const base = ancestrySite();
  const seenIt = {};
  const p = await openPanel({ url: HARRIET, seenIt, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => (msg.action === 'ancestryImage' && image ? image : base(msg, tab)) });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'partial');
  assert.match(p.batchEl('anc-status').textContent, /1 saved in part/);
  // The break is over, the record's index is now in the inbox (Seen It
  // knows rec:), and Ancestry hands the scan over.
  p.storage.ancBatchLedger.pacing.resumeAt = 0;
  seenIt['rec:90001:1000001'] = 'captured';
  image = null;
  const asked = p.external.length;
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN, CALVIN, ETHEL]);
  assert.deepStrictEqual(p.external[asked].msg.keys, ['img:90001:4000123_00045']);
  const L = p.storage.ancBatchLedger;
  assert.strictEqual(L.items['90001:1000001'].state, 'done');
  assert.strictEqual(L.items['90002:2000001'].state, 'done');
  assert.strictEqual(p.written.length, 3);
  assert.ok(p.files(p.written[1]).includes('record.jpg'));
});

test('Find a Grave: a memorial whose photos were cut short is captured again at the next Start (F14)', async () => {
  const L = { version: 1, items: {}, order: [], log: [] };
  for (const [id, slug] of [['900000001', 'calvin-george-hartley'], ['900000002', 'harriet-frances-hartley']]) {
    L.items[id] = { key: id, memorialId: id, slug, url: 'https://www.findagrave.com/memorial/' + id + '/' + slug,
      persons: [], title: '', state: 'queued', tries: 0 };
    L.order.push(id);
  }
  let slow = true;
  const p = await openPanel({ url: FAG_CALVIN, respond: fagSite(), storage: Object.assign({}, ON, { fagBatchLedger: L }),
    fetch: async (url) => (slow ? { ok: false, status: 429, url, headers: { get: () => 'text/html' } }
      : { ok: true, status: 200, url, headers: { get: () => 'image/jpeg' }, blob: async () => new Blob(['photo'], { type: 'image/jpeg' }) }) });
  quick(p);
  await start(p, 'fag');
  assert.strictEqual(p.storage.fagBatchLedger.items['900000001'].state, 'partial');
  p.storage.fagBatchLedger.pacing.resumeAt = 0;
  slow = false;
  const asked = p.external.length;
  await start(p, 'fag');
  assert.deepStrictEqual(p.navigations.map((n) => n.url).slice(1), [FAG_CALVIN,
    'https://www.findagrave.com/memorial/900000002/harriet-frances-hartley']);
  assert.deepStrictEqual(p.external[asked].msg.keys, ['fag:900000001']);
  assert.strictEqual(p.storage.fagBatchLedger.items['900000001'].state, 'done');
});

function fagLedger(n) {
  const L = { version: 1, items: {}, order: [], log: [] };
  for (let i = 1; i <= n; i++) {
    const id = '90000000' + i;
    L.items[id] = { key: id, memorialId: id, url: 'https://www.findagrave.com/memorial/' + id, persons: [], title: '',
      state: 'queued', tries: 0 };
    L.order.push(id);
  }
  return L;
}

test('Find a Grave: a busy page at a memorial\'s address stops the run with the break; nothing is set aside as removed (F15)', async () => {
  const p = await openPanel({ url: FAG_CALVIN, respond: fagSite(), titleFor: () => '503 Service Temporarily Unavailable',
    storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(3) }) });
  quick(p);
  await start(p, 'fag');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), ['https://www.findagrave.com/memorial/900000001']);
  assert.strictEqual(p.written.length, 0);
  const L = p.storage.fagBatchLedger;
  assert.deepStrictEqual(L.order.map((k) => L.items[k].state), ['queued', 'queued', 'queued']);
  assert.ok(L.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
  assert.match(p.batchEl('fag-status').textContent, /^Stopped: Find a Grave answered with a busy or error page/);
});

test('Find a Grave: a memorial page with no memorial on it is tried once more, never set aside as removed at once; three in a row stop the run (F15)', async () => {
  const base = fagSite();
  const noMemorial = { ok: false, error: 'this page shows no memorial - it may have been removed or merged into another. ' +
    'Search Find a Grave for the person and open the memorial it shows now' };
  // Memorial 1 never shows; 2 does.
  const p = await openPanel({ url: FAG_CALVIN, storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(2) }),
    respond: (msg, tab) => (msg.action === 'findagraveMemorialInfo' && /900000001$/.test(tab.url) ? noMemorial : base(msg, tab)),
    fetch: async (url) => ({ ok: true, status: 200, url, headers: { get: () => 'image/jpeg' },
      blob: async () => new Blob(['photo'], { type: 'image/jpeg' }) }) });
  quick(p);
  await start(p, 'fag');
  assert.deepStrictEqual(p.navigations.map((n) => n.url.replace(/^.*\//, '')), ['900000001', '900000002', '900000001']);
  const L = p.storage.fagBatchLedger;
  assert.strictEqual(L.items['900000002'].state, 'done');
  assert.strictEqual(L.items['900000001'].state, 'failed');
  // Every memorial page empty: the third in a row stops the run.
  const q = await openPanel({ url: FAG_CALVIN, storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(4) }),
    respond: (msg, tab) => (msg.action === 'findagraveMemorialInfo' ? noMemorial : base(msg, tab)) });
  quick(q);
  await start(q, 'fag');
  assert.strictEqual(q.navigations.length, 3);
  assert.match(q.batchEl('fag-status').textContent, /^Stopped: 3 records in a row could not be saved/);
});

test('a record the site refuses on two Starts is set aside, so it never holds up the queue (F13, third audit M1)', async () => {
  const base = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN
      ? { ok: false, error: 'the site refused this record (HTTP 403)' } : base(msg, tab)) });
  quick(p);
  await start(p, 'anc');
  assert.match(p.batchEl('anc-status').textContent, /^Stopped: the site refused this record/);
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'queued');
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN, CALVIN, ETHEL]);
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'failed');
  assert.strictEqual(p.storage.ancBatchLedger.items['90002:2000001'].state, 'done');
});

test('"Try the set-aside ones again" queues them again for the next Start (F9)', async () => {
  const L = ancLedger([CALVIN]);
  L.items['90001:1000001'].state = 'failed';
  L.items['90001:1000001'].lastError = 'the page shows Ancestry record 90001:1000002, not the one queued';
  const p = await openPanel({ url: ETHEL, respond: ancestrySite(), storage: Object.assign({}, ON, { ancBatchLedger: L }) });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations, []);
  await p.batchEl('anc-retry').fire('click');
  await settle();
  assert.match(p.batchEl('anc-status').textContent, /^1 set-aside record is queued again/);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'done');
});

// ── PR #224 audit: Start, the lease and the switch ──────────────────────────

test('Start waits while a Capture by hand is still saving: the tab is never moved under it (F4/F11/F17)', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const base = ancestrySite();
  const p = await openPanel({ url: CALVIN, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([ETHEL]) }),
    respond: async (msg, tab) => {
      if (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN) await gate;
      return base(msg, tab);
    } });
  quick(p);
  const hand = p.$('btn-capture').fire('click');
  await settle();
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations, []);
  assert.match(p.batchEl('anc-status').textContent, /^A capture is still saving/);
  release();
  await hand;
  await settle();
  assert.strictEqual(p.written.length, 1);
  assert.strictEqual(p.capJson(p.written[0]).url, CALVIN);
});

test('another window that takes the batch over stops this run at its next step; the lease is not written over (F5/F12)', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const base = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: async (msg, tab) => {
      if (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN) await gate;
      return base(msg, tab);
    } });
  quick(p);
  const run = p.batchEl('anc-start').fire('click');
  await settle();
  const theirs = { owner: 'another-window', site: 'ancestry', until: Date.now() + 5 * 60 * 1000 };
  p.storage.batchLease = theirs;
  release();
  await run;
  await settle();
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.deepStrictEqual(p.storage.batchLease, theirs);
  assert.match(p.batchEl('anc-status').textContent, /^Stopped: another panel window started a batch/);
});

test('batch downloads switched off mid-run: the run stops after the record being saved (F5)', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const base = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: async (msg, tab) => {
      if (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN) await gate;
      return base(msg, tab);
    } });
  quick(p);
  const run = p.batchEl('anc-start').fire('click');
  await settle();
  p.chrome.storage.local.remove('batchDownloads');
  release();
  await run;
  await settle();
  assert.strictEqual(p.written.length, 1);
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.match(p.batchEl('anc-status').textContent, /^Stopped: batch downloads were switched off/);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
});

// ── PR #224 stand-in review D1-D4 ───────────────────────────────────────────

test('D1: a clipping whose title holds a number like 503 is a record, not a busy page', async () => {
  const lists = [{ ok: true, user: ME.username, more: false, nextCursor: null, clippings: [
    listed(101, 'Fire at 503 Elm Street', NP_A), listed(202, 'Hartley wedding', NP_B)] }];
  const p = await openPanel({ url: NP_A, respond: npSite(lists), storage: ON,
    titleFor: (u) => (u === NP_A ? 'Fire at 503 Elm Street - Newspapers.com' : 'Clipping 500 of 504 - Newspapers.com') });
  quick(p);
  await start(p, 'np');
  assert.strictEqual(p.written.length, 2, p.batchEl('np-status').textContent);
  assert.match(p.batchEl('np-status').textContent, /^Finished\. 2 done/);
});

test('D1 (third audit M2): a record whose address shows a busy page Start after Start is set aside after 3, as site trouble, and the queue moves on', async () => {
  const p = await openPanel({ url: FAG_CALVIN, respond: fagSite(), storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(2) }),
    titleFor: (u) => (/900000001$/.test(u) ? '503 Service Temporarily Unavailable' : 'A memorial - Find a Grave'),
    fetch: async (url) => ({ ok: true, status: 200, url, headers: { get: () => 'image/jpeg' },
      blob: async () => new Blob(['photo'], { type: 'image/jpeg' }) }) });
  quick(p);
  for (let i = 0; i < 2; i++) {
    await start(p, 'fag');
    assert.strictEqual(p.storage.fagBatchLedger.items['900000001'].state, 'queued', 'set aside after ' + (i + 1));
    p.storage.fagBatchLedger.pacing.resumeAt = 0;
  }
  await start(p, 'fag');
  const it = p.storage.fagBatchLedger.items['900000001'];
  assert.strictEqual(it.state, 'failed');
  assert.match(it.lastError, /^Find a Grave reported trouble with this record 3 times; it is set aside\./);
  p.storage.fagBatchLedger.pacing.resumeAt = 0;
  await start(p, 'fag');
  assert.deepStrictEqual(p.navigations.map((n) => n.url.replace(/^.*\//, '')), ['900000001', '900000001', '900000001', '900000002']);
  assert.strictEqual(p.storage.fagBatchLedger.items['900000002'].state, 'done');
});

test('D2: a scan refused for good is saved once, done without it - no false "sign in" stop, no second bundle', async () => {
  for (const error of [
    'Ancestry refused (HTTP 403) - sign in on this page, or the collection may not allow downloads',
    'Ancestry refused the image download (HTTP 403)',
    'the image came back too small to be the full record (12 KB)',
  ]) {
    const base = ancestrySite();
    const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
      respond: (msg, tab) => (msg.action === 'ancestryImage' ? { ok: false, error } : base(msg, tab)) });
    quick(p);
    await start(p, 'anc');
    await start(p, 'anc');
    assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN, ETHEL], error);
    assert.strictEqual(p.written.length, 2, error);
    const it = p.storage.ancBatchLedger.items['90001:1000001'];
    assert.strictEqual(it.state, 'done', error);
    assert.match(it.note, /^image not saved: /);
    assert.doesNotMatch(p.batchEl('anc-status').textContent, /sign in/, error);
  }
});

test('D2: a lost login (HTTP 401) on the scan still stops the run, and the record is tried again', async () => {
  const base = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => (msg.action === 'ancestryImage'
      ? { ok: false, error: 'Ancestry refused (HTTP 401) - sign in on this page, or the collection may not allow downloads' }
      : base(msg, tab)) });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'partial');
  assert.match(p.batchEl('anc-status').textContent, /^Stopped: Ancestry asked you to sign in/);
});

test('D3 (revised): FamilySearch having trouble (HTTP 500) stops the run; a short outage over two Starts sets nothing aside', async () => {
  const calls = [];
  const p = await openPanel({ url: ark('HRT1-CEN2'), storage: Object.assign({}, ON,
    { fsBatchLedger: fsLedger(['HRT1-CEN1', 'HRT1-DTH1']) }),
  respond: familysearchSite(calls, (u) => (/\/ark:\/61903\/1:1:HRT1-CEN1$/.test(u) ? 500 : null)) });
  quick(p);
  await start(p, 'fs');
  await start(p, 'fs');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [ark('HRT1-CEN1'), ark('HRT1-CEN1')]);
  assert.strictEqual(p.storage.fsBatchLedger.items['HRT1-CEN1'].state, 'queued');
  assert.match(p.batchEl('fs-status').textContent, /^Stopped: FamilySearch is having trouble \(HTTP 500\)/);
});

test('a record FamilySearch persistently reports trouble with (HTTP 5xx) is set aside after 3 Starts, and the next record is reached', async () => {
  const calls = [];
  const p = await openPanel({ url: ark('HRT1-CEN2'), storage: Object.assign({}, ON,
    { fsBatchLedger: fsLedger(['HRT1-CEN1', 'HRT1-DTH1']) }),
  respond: familysearchSite(calls, (u) => (/\/ark:\/61903\/1:1:HRT1-CEN1$/.test(u) ? 502 : null)) });
  quick(p);
  for (let i = 0; i < 3; i++) await start(p, 'fs');
  const it = p.storage.fsBatchLedger.items['HRT1-CEN1'];
  assert.strictEqual(it.state, 'failed');
  assert.match(it.lastError, /^FamilySearch reported trouble with this record 3 times; it is set aside\. When the site is working again, press 'Try the set-aside ones again'\./);
  assert.strictEqual(p.storage.fsBatchLedger.items['HRT1-DTH1'].state, 'done');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [ark('HRT1-CEN1'), ark('HRT1-CEN1'), ark('HRT1-CEN1'), ark('HRT1-DTH1')]);
  // A lost login never counts: the same record, signed out, is never set aside.
  const q = await openPanel({ url: ark('HRT1-CEN2'), storage: Object.assign({}, ON,
    { fsBatchLedger: fsLedger(['HRT1-CEN1', 'HRT1-DTH1']) }),
  respond: familysearchSite([], (u) => (/\/ark:\/61903\/1:1:HRT1-CEN1$/.test(u) ? 401 : null)) });
  quick(q);
  for (let i = 0; i < 4; i++) await start(q, 'fs');
  assert.strictEqual(q.storage.fsBatchLedger.items['HRT1-CEN1'].state, 'queued');
});

test('D4: switching batches off during a slow-down break keeps the break owed', async () => {
  const L = ancLedger([CALVIN]);
  const until = Date.now() + 30 * 60 * 1000;
  L.pacing = { sinceShort: 0, shortEvery: 40, rateEvents: 1, resumeAt: until, resumeReason: 'ratelimit' };
  const p = await openPanel({ url: ETHEL, respond: ancestrySite(), storage: Object.assign({}, ON, { ancBatchLedger: L }) });
  quick(p);
  const run = p.batchEl('anc-start').fire('click');
  await settle();
  assert.match(p.batchEl('anc-status').textContent, /asked us to slow down, so the batch waits/);
  p.chrome.storage.local.remove('batchDownloads');
  await run;
  await settle();
  assert.match(p.batchEl('anc-status').textContent, /^Stopped: batch downloads were switched off/);
  assert.strictEqual(p.storage.ancBatchLedger.pacing.resumeAt, until);
  assert.deepStrictEqual(p.navigations, []);
});

test('a record a batch saves never carries a field she typed for the record the panel showed before', async () => {
  const p = await openPanel({ url: HARRIET, respond: ancestrySite(), storage: Object.assign({}, ON,
    { ancBatchLedger: ancLedger([ETHEL]) }) });
  quick(p);
  p.$('f-title').value = 'Harriet, typed by hand';
  await p.$('f-title').fire('input');
  p.$('f-notes').value = 'A note for Harriet';
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 1);
  const cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.title, 'Ethel Hartley - California, U.S., Death Index, 1940-1997');
  assert.ok(!String(cap.notes || '').includes('A note for Harriet'));
});

// ── PR #224 Codex review (4503786095, -098, -101, -102) ─────────────────────

const PHOTO_OK = async (url) => ({ ok: true, status: 200, url, headers: { get: () => 'image/jpeg' },
  blob: async () => new Blob(['photo'], { type: 'image/jpeg' }) });

test('Codex 4503786095: a Find a Grave 503, for a photo or a later page of the photo list, stops the run with the break', async () => {
  // A photo answers 503.
  const p = await openPanel({ url: FAG_CALVIN, respond: fagSite(), storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(2) }),
    fetch: async (url) => ({ ok: false, status: 503, url, headers: { get: () => 'text/html' } }) });
  quick(p);
  await start(p, 'fag');
  assert.strictEqual(p.fetched.length, 1, 'photos asked for after the 503');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), ['https://www.findagrave.com/memorial/900000001']);
  const L = p.storage.fagBatchLedger;
  assert.strictEqual(L.items['900000001'].state, 'partial');
  assert.strictEqual(L.items['900000002'].state, 'queued');
  assert.ok(L.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
  assert.match(p.batchEl('fag-status').textContent, /^Stopped: Find a Grave asked us to slow down/);
  // A later page of the photo list answers 503: no photo is asked for.
  const base = fagSite();
  const q = await openPanel({ url: FAG_CALVIN, fetch: PHOTO_OK, storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(2) }),
    respond: async (msg, tab) => {
      if (msg.action !== 'findagraveGallery') return base(msg, tab);
      const got = await base(msg, tab);
      return Object.assign(got, { partial: true, partialStatus: 503,
        partialError: 'Find a Grave is having trouble (HTTP 503). Try again in a little while' });
    } });
  quick(q);
  await start(q, 'fag');
  assert.strictEqual(q.fetched.length, 0);
  assert.strictEqual(q.navigations.length, 1);
  assert.ok(q.storage.fagBatchLedger.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
});

test('Codex 4503786098: photos lost to a dropped connection leave the memorial to be fetched again, not done', async () => {
  const p = await openPanel({ url: FAG_CALVIN, respond: fagSite(), storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(2) }),
    fetch: async () => { throw new TypeError('Failed to fetch'); } });
  quick(p);
  await start(p, 'fag');
  const L = p.storage.fagBatchLedger;
  assert.strictEqual(L.items['900000001'].state, 'partial');
  assert.strictEqual(L.items['900000002'].state, 'partial');
  assert.match(p.batchEl('fag-status').textContent, /2 saved in part/);
});

test('Codex 4503786098: a scan the fetcher marks transient is saved in part, whatever its wording', async () => {
  const base = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }),
    respond: (msg, tab) => (msg.action === 'ancestryImage'
      ? { ok: false, transient: true, error: 'the scan stopped coming part way' } : base(msg, tab)) });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'partial');
});

test('Codex 4503786101: two windows pressing Start together stage each record once', async () => {
  const sharedStore = JSON.parse(JSON.stringify(Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) })));
  const a = await openPanel({ url: HARRIET, respond: ancestrySite(), sharedStore });
  const b = await openPanel({ url: HARRIET, respond: ancestrySite(), sharedStore });
  quick(a);
  quick(b);
  await Promise.all([a.batchEl('anc-start').fire('click'), b.batchEl('anc-start').fire('click')]);
  await settle();
  const staged = a.written.concat(b.written).map((spec) => spec.captureJson.url).sort();
  assert.deepStrictEqual(staged, [CALVIN, ETHEL].sort());
  assert.strictEqual(a.navigations.length + b.navigations.length, 2);
  const said = [a.batchEl('anc-status').textContent, b.batchEl('anc-status').textContent];
  assert.ok(said.some((t) => /^A batch is running in another window/.test(t)), said.join(' | '));
  assert.ok(said.some((t) => /^Finished\. 2 done/.test(t)), said.join(' | '));
  assert.strictEqual(sharedStore.batchLease, undefined, 'the lease was let go');
});

test('Codex 4503786102: a ledger the browser will not save keeps a batch from starting', async () => {
  const p = await openPanel({ url: HARRIET, respond: ancestrySite(), storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }) });
  quick(p);
  p.setStorageFault((k) => (k === 'ancBatchLedger' ? 'QUOTA_BYTES quota exceeded' : null));
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations, []);
  assert.strictEqual(p.written.length, 0);
  assert.match(p.batchEl('anc-status').textContent,
    /^Did not start: the browser could not save the batch’s progress \(QUOTA_BYTES quota exceeded\), so nothing was downloaded/);
});

test('Codex 4503786102: a ledger write that fails mid-run stops before the next download', async () => {
  const base = ancestrySite();
  let p = null;
  p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => {
      // The browser's storage fills up while Calvin's record is saved.
      if (msg.action === 'ancestryImage') p.setStorageFault((k) => (k === 'ancBatchLedger' ? 'QUOTA_BYTES quota exceeded' : null));
      return base(msg, tab);
    } });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.strictEqual(p.written.length, 1);
  assert.match(p.batchEl('anc-status').textContent,
    /^Stopped: the browser could not save the batch’s progress \(QUOTA_BYTES quota exceeded\), so nothing more was downloaded/);
});

// ── PR #224 Codex 4503849177: a slow-down in a capture that then failed ─────

test('Codex 4503849177: a Newspapers.com page that met a "slow down" and then lost a tile still starts the break', async () => {
  const lists = [{ ok: true, user: ME.username, more: false, nextCursor: null, clippings: [
    listed(101, 'Obituary for Calvin Hartley', NP_A), listed(202, 'Hartley wedding', NP_B)] }];
  // As lib/newspapers.js fullPage throws it: 429, then the tile came, then a later tile's connection dropped.
  const p = await openPanel({ url: NP_A, respond: npSite(lists), storage: ON,
    fullPage: () => {
      throw Object.assign(new Error('could not reach Newspapers.com for the page image, so the capture stopped'),
        { rateHits: 1, slowDown: true });
    } });
  quick(p);
  await start(p, 'np');
  assert.strictEqual(p.written.length, 0);
  const L = p.storage.npBatchLedger;
  assert.strictEqual(L.items['101'].state, 'queued');
  assert.ok(L.pacing.resumeAt > Date.now() + 25 * 60 * 1000, 'no break after the slow down');
  assert.match(p.batchEl('np-status').textContent, /^Stopped: Newspapers\.com asked us to slow down/);
});

test('Codex 4503849177: a slow-down met by the Ancestry scan or a Find a Grave photo reaches the batch when the save then fails', async () => {
  // Ancestry: the scan answered 429, then the bundle could not be written.
  const base = ancestrySite();
  const a = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => (msg.action === 'ancestryImage'
      ? { ok: false, slowDown: true, transient: true, error: 'the Ancestry image service returned HTTP 429' } : base(msg, tab)) });
  quick(a);
  a.writeFails.add(0);
  await start(a, 'anc');
  assert.strictEqual(a.written.length, 0);
  assert.deepStrictEqual(a.navigations.map((n) => n.url), [CALVIN]);
  assert.ok(a.storage.ancBatchLedger.pacing.resumeAt > Date.now() + 25 * 60 * 1000, 'Ancestry: no break');
  // Find a Grave: a photo answered 429, then the bundle could not be written.
  const f = await openPanel({ url: FAG_CALVIN, respond: fagSite(), storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(2) }),
    fetch: async (url) => ({ ok: false, status: 429, url, headers: { get: () => 'text/html' } }) });
  quick(f);
  f.writeFails.add(0);
  await start(f, 'fag');
  assert.strictEqual(f.written.length, 0);
  assert.strictEqual(f.navigations.length, 1);
  assert.ok(f.storage.fagBatchLedger.pacing.resumeAt > Date.now() + 25 * 60 * 1000, 'Find a Grave: no break');
});

// ── PR #224 Codex 4504189301: one ledger writer at a time ───────────────────

const gedFor = (dbId, recordId, name) => ['0 HEAD', '0 @I1@ INDI', '1 NAME ' + name, '1 BIRT', '2 SOUR @S1@',
  '3 _APID 1,' + dbId + '::' + recordId, '0 TRLR'].join('\n');
async function importGed(p, name, text) {
  const input = p.batchEl('anc-file');
  input.files = [{ name, text: async () => text }];
  await input.fire('change');
}

test('Codex 4504189301: two windows queuing a GEDCOM each at the same moment keep both records', async () => {
  const sharedStore = JSON.parse(JSON.stringify(ON));
  const a = await openPanel({ url: CALVIN, respond: ancestrySite(), sharedStore });
  const b = await openPanel({ url: CALVIN, respond: ancestrySite(), sharedStore });
  await Promise.all([importGed(a, 'calvin.ged', gedFor('90001', '1000001', 'Calvin /Hartley/')),
    importGed(b, 'ethel.ged', gedFor('90002', '2000001', 'Ethel /Hartley/'))]);
  await settle();
  const L = sharedStore.ancBatchLedger;
  assert.deepStrictEqual(Object.keys(L.items).sort(), ['90001:1000001', '90002:2000001']);
  assert.deepStrictEqual(L.order.slice().sort(), ['90001:1000001', '90002:2000001']);
});

test('Codex 4504189301: a GEDCOM queued in one window while another notes a record saved by hand keeps both', async () => {
  const sharedStore = JSON.parse(JSON.stringify(ON));
  let manualB = null;
  const a = await openPanel({ url: CALVIN, respond: ancestrySite(), sharedStore });
  const b = await openPanel({ url: CALVIN, respond: ancestrySite(), sharedStore,
    beforePanel: (w) => {
      const real = w.FHA.batchPanel.install;
      w.FHA.batchPanel.install = (hooks) => {
        const got = real(hooks);
        manualB = got.recordManual;
        return got;
      };
    } });
  assert.ok(manualB);
  await Promise.all([
    importGed(a, 'ethel.ged', gedFor('90002', '2000001', 'Ethel /Hartley/')),
    manualB({ ok: true, site: 'ancestry', key: 'rec:90001:1000001', bundle: 'calvin-bundle',
      record: { dbId: '90001', recordId: '1000001', name: 'Calvin Hartley' } }),
  ]);
  await settle();
  const L = sharedStore.ancBatchLedger;
  assert.strictEqual(L.items['90002:2000001'].state, 'queued');
  assert.strictEqual(L.items['90001:1000001'].state, 'done');
  assert.strictEqual(L.items['90001:1000001'].note, 'saved by hand');
});

test('Codex 4504189301: two imports overlapping in one window keep both records', async () => {
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: ON });
  const input = p.batchEl('anc-file');
  const one = (name, text) => { input.files = [{ name, text: async () => text }]; return input.fire('change'); };
  await Promise.all([one('calvin.ged', gedFor('90001', '1000001', 'Calvin /Hartley/')),
    one('ethel.ged', gedFor('90002', '2000001', 'Ethel /Hartley/'))]);
  await settle();
  assert.deepStrictEqual(Object.keys(p.storage.ancBatchLedger.items).sort(), ['90001:1000001', '90002:2000001']);
});

// ── PR #224 Codex 4504294846: a slow-down while the page is read ────────────

test('Codex 4504294846: FamilySearch saying slow down to the image check stops the run before the capture', async () => {
  const calls = [];
  const p = await openPanel({ url: ark('HRT1-CEN2'), storage: Object.assign({}, ON,
    { fsBatchLedger: fsLedger(['HRT1-CEN1', 'HRT1-DTH1']) }),
  respond: familysearchSite(calls, (u) => (/dist\.jpg$/.test(u) ? 429 : null)) });
  quick(p);
  // The panel's own read of the page it opened on asked too; count from Start.
  const before = calls.filter((c) => /dist\.jpg$/.test(c.url)).length;
  await start(p, 'fs');
  assert.strictEqual(p.written.length, 0, 'a capture went on after the slow down');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [ark('HRT1-CEN1')]);
  assert.strictEqual(calls.filter((c) => /dist\.jpg$/.test(c.url)).length - before, 1, 'the image was asked for again');
  const L = p.storage.fsBatchLedger;
  assert.strictEqual(L.items['HRT1-CEN1'].state, 'queued');
  assert.ok(L.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
  assert.match(p.batchEl('fs-status').textContent, /^Stopped: FamilySearch asked us to slow down while the page was being read/);
});

test('Codex 4504294846: Newspapers.com saying slow down to the clippings list on the page stops the run before the page download', async () => {
  const lists = [{ ok: true, user: ME.username, more: false, nextCursor: null, clippings: [listed(101, 'Obituary', NP_A)] }];
  let pageDownloads = 0;
  const respond = npPages({ [NP_A]: () => Object.assign(npInfo(npClip(101, 'Obituary', NP_A)),
    { listError: 'Newspapers.com would not send the list of clippings on this page (HTTP 429)' }) })(lists);
  const p = await openPanel({ url: NP_A, respond, storage: ON, fullPage: () => { pageDownloads++; return {}; } });
  quick(p);
  await start(p, 'np');
  assert.strictEqual(pageDownloads, 0);
  assert.strictEqual(p.written.length, 0);
  assert.ok(p.storage.npBatchLedger.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
});

test('Codex 4504294846: a slow-down while a person\'s sources are read holds that site\'s batch back, and queues nothing', async () => {
  const person = 'https://www.familysearch.org/tree/person/details/KWHR-T01';
  const p = await openPanel({ url: person, storage: ON, respond: (msg) => (msg.action === 'familysearchPersonSources'
    ? { ok: false, slowDown: true, error: 'FamilySearch asked us to slow down (HTTP 429). Wait a few minutes, then press Capture again' }
    : msg.action === 'prefill' ? { ok: true, prefill: { url: person, title: 'A person', people: [] } } : { ok: false }) });
  await p.batchEl('fs-page').fire('click');
  await settle();
  const L = p.storage.fsBatchLedger;
  assert.ok(L && L.pacing.resumeAt > Date.now() + 25 * 60 * 1000, 'no break was kept');
  assert.strictEqual(L.order.length, 0);
  assert.match(p.batchEl('fs-status').textContent, /^FamilySearch asked us to slow down while this page was read/);
});

// ── PR #224 Codex 4504294850: a person's sources come from their sources list only

test('Codex 4504294850: on a census record, "Add the sources of the person in front of you" queues nothing', async () => {
  const BS = require('../src/lib/batch-sources.js');
  const base = ancestrySite();
  const p = await openPanel({ url: CALVIN, storage: ON, respond: (msg, tab) => (msg.action === 'ancestryPersonSources'
    ? BS.batchAncPersonSources(parse(sample('ancestry-record-census')), tab.url) : base(msg, tab)) });
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.ok(!p.storage.ancBatchLedger || p.storage.ancBatchLedger.order.length === 0, 'the household was queued');
  assert.match(p.batchEl('anc-status').textContent, /^This is not a person’s page with a sources list/);
});

// ── PR #224 Codex 4504415455: another window's writes survive a running batch

// A batch in window A, held at its first record's details until release().
async function heldRun(site, url, respondFor, storeExtra, gateAction, gateUrl) {
  const sharedStore = JSON.parse(JSON.stringify(Object.assign({}, ON, storeExtra)));
  let release;
  const gate = new Promise((r) => { release = r; });
  const base = respondFor();
  const a = await openPanel({ url, sharedStore, respond: async (msg, tab) => {
    if (msg.action === gateAction && tab.url === gateUrl) await gate;
    return base(msg, tab);
  } });
  quick(a);
  const run = a.batchEl(site + '-start').fire('click');
  await settle();
  return { a, run, release, sharedStore };
}

test('Codex 4504415455: a "slow down" another window met during the first record holds the run, and its break is kept', async () => {
  const calls = [];
  const h = await heldRun('fs', ark('HRT1-CEN2'), () => familysearchSite(calls),
    { fsBatchLedger: fsLedger(['HRT1-CEN1', 'HRT1-DTH1']) }, 'familysearchRecordInfo', ark('HRT1-CEN1'));
  // Window B: FamilySearch says slow down while a person's sources are read.
  const person = 'https://www.familysearch.org/tree/person/details/KWHR-T01';
  const b = await openPanel({ url: person, sharedStore: h.sharedStore, respond: (msg) => (msg.action === 'familysearchPersonSources'
    ? { ok: false, slowDown: true, error: 'FamilySearch asked us to slow down (HTTP 429). Wait a few minutes' }
    : msg.action === 'prefill' ? { ok: true, prefill: { url: person, title: 'A person', people: [] } } : { ok: false }) });
  await b.batchEl('fs-page').fire('click');
  await settle();
  const owed = h.sharedStore.fsBatchLedger.pacing.resumeAt;
  assert.ok(owed > Date.now() + 25 * 60 * 1000);
  h.release();
  await settle();
  await settle();
  assert.match(h.a.batchEl('fs-status').textContent, /asked us to slow down, so the batch waits/);
  await h.a.batchEl('fs-pause').fire('click');
  await h.run;
  await settle();
  assert.deepStrictEqual(h.a.navigations.map((n) => n.url), [ark('HRT1-CEN1')]);
  assert.strictEqual(h.sharedStore.fsBatchLedger.pacing.resumeAt, owed);
  assert.strictEqual(h.sharedStore.fsBatchLedger.items['HRT1-DTH1'].state, 'queued');
});

test('Codex 4504415455: "Try the set-aside ones again" pressed in another window during a run is not undone', async () => {
  const L = ancLedger([CALVIN, ETHEL]);
  L.items['90002:2000001'].state = 'failed';
  L.items['90002:2000001'].lastError = 'not the one queued';
  const h = await heldRun('anc', HARRIET, () => ancestrySite(), { ancBatchLedger: L }, 'ancestryRecordInfo', CALVIN);
  const b = await openPanel({ url: HARRIET, respond: ancestrySite(), sharedStore: h.sharedStore });
  await b.batchEl('anc-retry').fire('click');
  await settle();
  assert.strictEqual(h.sharedStore.ancBatchLedger.items['90002:2000001'].state, 'queued');
  h.release();
  await h.run;
  await settle();
  assert.deepStrictEqual(h.a.navigations.map((n) => n.url), [CALVIN, ETHEL]);
  assert.strictEqual(h.sharedStore.ancBatchLedger.items['90002:2000001'].state, 'done');
});

test('Codex 4504415455: a person another window adds to a queued record during a run is kept', async () => {
  const h = await heldRun('anc', HARRIET, () => ancestrySite(), { ancBatchLedger: ancLedger([CALVIN]) }, 'ancestryRecordInfo', CALVIN);
  const b = await openPanel({ url: HARRIET, respond: ancestrySite(), sharedStore: h.sharedStore });
  await importGed(b, 'harriet.ged', gedFor('90001', '1000001', 'Harriet /Hartley/'));
  await settle();
  h.release();
  await h.run;
  await settle();
  assert.deepStrictEqual(h.sharedStore.ancBatchLedger.items['90001:1000001'].persons, ['Harriet Hartley']);
  assert.strictEqual(h.sharedStore.ancBatchLedger.items['90001:1000001'].state, 'done');
});

// ── PR #224 Codex 4504468051: the batch's own resets survive its saves ──────

function withPacing(L, pacing) {
  L.pacing = Object.assign({ sinceShort: 0, shortEvery: 40, resumeReason: 'ratelimit', resumeAt: Date.now() - 1000,
    rateAt: Date.now() - 60 * 1000 }, pacing);
  return L;
}

test('Codex 4504468051: a clean capture after a slow-down resets the count to 0, and it stays 0 once saved', async () => {
  const p = await openPanel({ url: HARRIET, respond: ancestrySite(), storage: Object.assign({}, ON,
    { ancBatchLedger: withPacing(ancLedger([CALVIN]), { rateEvents: 1 }) }) });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 1);
  assert.strictEqual(p.storage.ancBatchLedger.pacing.rateEvents, 0);
});

test('Codex 4504468051: the third slow-down resets the count to 0, keeps it 0, and keeps its long break', async () => {
  const base = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON,
    { ancBatchLedger: withPacing(ancLedger([CALVIN, ETHEL]), { rateEvents: 2 }) }),
  respond: (msg, tab) => (msg.action === 'ancestryImage'
    ? { ok: false, slowDown: true, transient: true, error: 'the Ancestry image service returned HTTP 429' } : base(msg, tab)) });
  quick(p);
  await start(p, 'anc');
  const pacing = p.storage.ancBatchLedger.pacing;
  assert.strictEqual(pacing.rateEvents, 0);
  assert.strictEqual(pacing.resumeReason, 'long');
  assert.ok(pacing.resumeAt > Date.now() + 3.5 * 3600 * 1000, 'the long break was shortened');
});

test('Codex 4504468051: a slow-down another window met after this run\'s reset survives this run\'s next save', async () => {
  const sharedStore = JSON.parse(JSON.stringify(Object.assign({}, ON, { fsBatchLedger: fsLedger(['HRT1-CEN1', 'HRT1-DTH1']) })));
  const calls = [];
  const a = await openPanel({ url: ark('HRT1-CEN2'), respond: familysearchSite(calls), sharedStore });
  quick(a).set('betweenMs', [60 * 1000, 60 * 1000]);
  const run = a.batchEl('fs-start').fire('click');
  await settle();
  // A has saved CEN1 (its count reset to 0) and waits before the next record.
  assert.strictEqual(sharedStore.fsBatchLedger.items['HRT1-CEN1'].state, 'done');
  const person = 'https://www.familysearch.org/tree/person/details/KWHR-T01';
  const b = await openPanel({ url: person, sharedStore, respond: (msg) => (msg.action === 'familysearchPersonSources'
    ? { ok: false, slowDown: true, error: 'FamilySearch asked us to slow down (HTTP 429)' }
    : msg.action === 'prefill' ? { ok: true, prefill: { url: person, title: 'A person', people: [] } } : { ok: false }) });
  await b.batchEl('fs-page').fire('click');
  await settle();
  const owed = sharedStore.fsBatchLedger.pacing.resumeAt;
  assert.strictEqual(sharedStore.fsBatchLedger.pacing.rateEvents, 1);
  await a.batchEl('fs-pause').fire('click');
  await run;
  await settle();
  assert.strictEqual(sharedStore.fsBatchLedger.pacing.rateEvents, 1, 'B\'s slow-down was lost');
  assert.strictEqual(sharedStore.fsBatchLedger.pacing.resumeAt, owed);
});

test('Codex 4504468051: "Read my clippings list again" pressed in another window while a list page is on its way restarts the list', async () => {
  const sharedStore = JSON.parse(JSON.stringify(ON));
  let release = null;
  const base = npSite([]);
  const page = (cursor) => (cursor === 24
    ? { ok: true, user: ME.username, more: false, nextCursor: null, clippings: [listed(202, 'Hartley wedding', NP_B)] }
    : { ok: true, user: ME.username, more: true, nextCursor: 24, clippings: [listed(101, 'Obituary', NP_A)] });
  const a = await openPanel({ url: NP_A, sharedStore, respond: async (msg, tab) => {
    if (msg.action !== 'newspapersList') return base(msg, tab);
    if (!release) await new Promise((r) => { release = r; });
    return page(msg.cursor);
  } });
  quick(a);
  const run = a.batchEl('np-start').fire('click');
  await settle();
  assert.ok(release, 'the first list page was not asked for');
  const b = await openPanel({ url: NP_A, respond: base, sharedStore });
  await b.batchEl('np-relist').fire('click');
  await settle();
  release();
  await run;
  await settle();
  assert.deepStrictEqual(a.sent.filter((m) => m.action === 'newspapersList').map((m) => m.cursor), [0, 0, 24]);
  assert.deepStrictEqual(sharedStore.npBatchLedger.order.slice().sort(), ['101', '202']);
});

// ── PR #224 Codex 4504508005: a file whose body broke off is tried again ────

const brokenBody = (type) => ({ ok: true, status: 200, headers: { get: () => type },
  blob: async () => { throw new TypeError('Failed to fetch'); }, text: async () => { throw new TypeError('Failed to fetch'); } });

test('Codex 4504508005: FamilySearch - the image\'s headers come, its body breaks off: partial, and the next Start saves it', async () => {
  const calls = [];
  let broken = true;
  const p = await openPanel({ url: ark('HRT1-CEN2'), storage: Object.assign({}, ON, { fsBatchLedger: fsLedger(['HRT1-CEN1']) }),
    respond: familysearchSite(calls, (u) => (broken && /dist\.jpg$/.test(u) ? brokenBody('image/jpeg') : null)) });
  quick(p);
  await start(p, 'fs');
  assert.strictEqual(p.storage.fsBatchLedger.items['HRT1-CEN1'].state, 'partial', p.batchEl('fs-status').textContent);
  broken = false;
  await start(p, 'fs');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [ark('HRT1-CEN1'), ark('HRT1-CEN1')]);
  assert.strictEqual(p.storage.fsBatchLedger.items['HRT1-CEN1'].state, 'done');
  assert.ok(p.files(p.written[1]).includes('record.jpg'));
});

test('Codex 4504508005: Ancestry - a scan that failed in words no rule knows is partial, never done, and the next Start saves it', async () => {
  const base = ancestrySite();
  let image = { ok: false, error: 'Failed to fetch' };
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }),
    respond: (msg, tab) => (msg.action === 'ancestryImage' && image ? image : base(msg, tab)) });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'partial');
  image = null;
  await start(p, 'anc');
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'done');
  assert.ok(p.files(p.written[1]).includes('record.jpg'));
});

test('Codex 4504508005: Find a Grave - photos whose bodies break off, or a photo list that broke off, leave the memorial partial', async () => {
  const p = await openPanel({ url: FAG_CALVIN, respond: fagSite(), storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(1) }),
    fetch: async (url) => Object.assign(brokenBody('image/jpeg'), { url }) });
  quick(p);
  await start(p, 'fag');
  assert.strictEqual(p.storage.fagBatchLedger.items['900000001'].state, 'partial');
  const base = fagSite();
  const q = await openPanel({ url: FAG_CALVIN, storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(1) }),
    respond: (msg, tab) => (msg.action === 'findagraveGallery' ? { ok: false, error: 'Failed to fetch' } : base(msg, tab)) });
  quick(q);
  await start(q, 'fag');
  assert.strictEqual(q.storage.fagBatchLedger.items['900000001'].state, 'partial');
});

test('Codex 4504508005: Newspapers.com - a page whose tile broke off saves nothing, keeps the clipping queued, and the next Start saves it', async () => {
  const lists = [{ ok: true, user: ME.username, more: false, nextCursor: null, clippings: [listed(101, 'Obituary', NP_A)] }];
  let broken = true;
  const p = await openPanel({ url: NP_A, respond: npSite(lists), storage: ON, fullPage: () => {
    if (broken) throw new Error('the connection to Newspapers.com broke off while the page image was coming down, so the capture stopped');
    return {};
  } });
  quick(p);
  await start(p, 'np');
  assert.strictEqual(p.written.length, 0);
  assert.strictEqual(p.storage.npBatchLedger.items['101'].state, 'queued');
  broken = false;
  await start(p, 'np');
  assert.strictEqual(p.storage.npBatchLedger.items['101'].state, 'done');
});

test('Codex 4504508005 / third audit M1: a record\'s details lost to "Failed to fetch" stop the run, Start after Start, and never count against it', async () => {
  const base = ancestrySite();
  let offline = true;
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => (offline && msg.action === 'ancestryRecordInfo'
      ? { ok: false, error: 'Failed to fetch' } : base(msg, tab)) });
  quick(p);
  for (let i = 0; i < 3; i++) await start(p, 'anc');
  assert.match(p.batchEl('anc-status').textContent, /^Stopped: Failed to fetch/);
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'queued');
  assert.ok(!p.storage.ancBatchLedger.items['90001:1000001'].stops);
  offline = false;
  await start(p, 'anc');
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'done');
  assert.strictEqual(p.storage.ancBatchLedger.items['90002:2000001'].state, 'done');
});

// ── PR #224 audit of 21179bc (ported from the auditor's repro scripts) ──────

const nap = (ms) => new Promise((r) => setTimeout(r, ms));
const personPage = 'https://www.familysearch.org/tree/person/details/KWHR-T01';
function slowSourcesWindow(url, sharedStore, site) {
  const action = site === 'anc' ? 'ancestryPersonSources' : 'familysearchPersonSources';
  return openPanel({ url, sharedStore, respond: (msg) => (msg.action === action
    ? { ok: false, slowDown: true, error: 'the site asked us to slow down (HTTP 429)' }
    : msg.action === 'prefill' ? { ok: true, prefill: { url, title: 'A person', people: [] } } : { ok: false }) });
}

test('audit F1: a longer break another window stores while the batch sleeps out an earlier one is taken too', async () => {
  const sharedStore = JSON.parse(JSON.stringify(Object.assign({}, ON, { fsBatchLedger: fsLedger(['HRT1-CEN1', 'HRT1-DTH1']) })));
  let release;
  const gate = new Promise((r) => { release = r; });
  const calls = [];
  const base = familysearchSite(calls);
  const a = await openPanel({ url: ark('HRT1-CEN2'), sharedStore, respond: async (msg, tab) => {
    if (msg.action === 'familysearchRecordInfo' && tab.url === ark('HRT1-CEN1')) await gate;
    return base(msg, tab);
  } });
  quick(a);
  const run = a.batchEl('fs-start').fire('click');
  try {
    await settle();
    const b = await slowSourcesWindow(personPage, sharedStore, 'fs');
    const BP = b.worker.PACING;
    const realBreak = BP.rateBreakMs.slice();
    BP.rateBreakMs = [1500, 1500]; // B's first break: short, so the test is quick
    await b.batchEl('fs-page').fire('click');
    await settle();
    release();
    await settle();
    await nap(200);
    assert.match(a.batchEl('fs-status').textContent, /asked us to slow down, so the batch waits/);
    BP.rateBreakMs = realBreak; // B's second break, while A sleeps out the first: the real one
    await b.batchEl('fs-page').fire('click');
    await settle();
    await nap(2500);
    await settle();
    assert.ok(!a.navigations.some((n) => /DTH1/.test(n.url)), 'A asked FamilySearch inside the second break');
    assert.ok(sharedStore.fsBatchLedger.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
  } finally {
    release();
    await a.batchEl('fs-pause').fire('click');
    await Promise.race([run, nap(3000)]);
  }
});

test('audit F2: two slow-downs close together in two windows count as two, so the third in a row gets the long break', async () => {
  const L = ancLedger([CALVIN, ETHEL]);
  L.pacing = { sinceShort: 0, shortEvery: 40, rateEvents: 1, rateAt: Date.now() - 60 * 60 * 1000,
    resumeReason: 'ratelimit', resumeAt: Date.now() - 1000 };
  const sharedStore = JSON.parse(JSON.stringify(Object.assign({}, ON, { ancBatchLedger: L })));
  let release;
  const gate = new Promise((r) => { release = r; });
  const base = ancestrySite();
  const a = await openPanel({ url: CALVIN, sharedStore, respond: async (msg, tab) => {
    if (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN) await gate;
    if (msg.action === 'ancestryImage') return { ok: false, slowDown: true, transient: true, error: 'the Ancestry image service returned HTTP 429' };
    return base(msg, tab);
  } });
  quick(a);
  const run = a.batchEl('anc-start').fire('click');
  await settle();
  const b = await slowSourcesWindow('https://www.ancestry.com/family-tree/person/tree/1/person/2/facts', sharedStore, 'anc');
  await b.batchEl('anc-page').fire('click');
  await settle();
  assert.strictEqual(sharedStore.ancBatchLedger.pacing.rateEvents, 2);
  release();
  await run;
  await settle();
  const p = sharedStore.ancBatchLedger.pacing;
  assert.strictEqual(p.resumeReason, 'long', 'the third slow-down in a row got only ' + p.resumeReason);
  assert.ok(p.resumeAt > Date.now() + 3.5 * 3600 * 1000);
});

test('audit F3: a Capture by hand in another window that met a slow-down - saved or failed - holds the running batch back', async () => {
  for (const failed of [false, true]) {
    const sharedStore = JSON.parse(JSON.stringify(Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) })));
      let release;
    const gate = new Promise((r) => { release = r; });
    const base = ancestrySite();
    const a = await openPanel({ url: CALVIN, sharedStore, respond: async (msg, tab) => {
      if (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN) await gate;
      return base(msg, tab);
    } });
    quick(a);
    const run = a.batchEl('anc-start').fire('click');
    try {
      await settle();
      // Window B: Harriet by hand. Ancestry says slow down - to the scan (saved
      // without it), or to the record's details (nothing saved).
      const b = await openPanel({ url: HARRIET, sharedStore, respond: (msg, tab) => {
        if (!failed && msg.action === 'ancestryImage') return { ok: false, slowDown: true, transient: true, error: 'the Ancestry image service returned HTTP 429' };
        if (failed && msg.action === 'ancestryRecordInfo') return { ok: false, error: 'Ancestry asked us to slow down (HTTP 429)' };
        return base(msg, tab);
      } });
      await b.capture();
      await settle();
      assert.ok(sharedStore.ancBatchLedger.pacing && sharedStore.ancBatchLedger.pacing.resumeAt > Date.now() + 25 * 60 * 1000,
        (failed ? 'failed' : 'saved') + ' hand capture: no break recorded');
      release();
      await settle();
      await settle();
      assert.ok(!a.navigations.some((n) => n.url === ETHEL), 'the batch asked Ancestry for Ethel straight after');
    } finally {
      release();
      await a.batchEl('anc-pause').fire('click');
      await Promise.race([run, nap(3000)]);
    }
  }
});

test('audit F4: a stamp an 0.8.0 ledger kept (here from a clock that ran ahead) decides nothing - the requeue holds', async () => {
  const L = ancLedger([CALVIN, ETHEL]);
  Object.assign(L.items['90002:2000001'], { state: 'failed', tries: 1, lastError: 'not the one queued',
    stateAt: Date.now() + 10 * 60 * 1000 });
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: Object.assign({}, ON, { ancBatchLedger: L }) });
  await p.batchEl('anc-retry').fire('click');
  await settle();
  assert.match(p.batchEl('anc-status').textContent, /^1 set-aside record is queued again/);
  assert.strictEqual(p.storage.ancBatchLedger.items['90002:2000001'].state, 'queued');
});

test('a Start refused once it has claimed the batch (a capture began meanwhile) lets its lease go at once', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const base = ancestrySite();
  const p = await openPanel({ url: CALVIN, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([ETHEL]) }),
    respond: async (msg, tab) => {
      if (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN) await gate;
      return base(msg, tab);
    } });
  quick(p);
  const answer = p.worker.holdNext(); // the claim waits in the service worker
  const started = p.batchEl('anc-start').fire('click');
  await nap(10);
  const hand = p.$('btn-capture').fire('click'); // a hand Capture starts during the claim
  answer();
  await started;
  await settle();
  assert.deepStrictEqual(p.navigations, []);
  assert.match(p.batchEl('anc-status').textContent, /^A capture is still saving/);
  assert.strictEqual(p.storage.batchLease, undefined, 'the refused Start left its lease behind');
  release();
  await hand;
  await settle();
});

// ── PR #224 second audit of 21179bc..2116f51 (ported from the auditor's repros)

test('second audit N1: a slow-down met while the page was read counts once, however many Captures are pressed on it', async () => {
  const calls = [];
  const base = familysearchSite(calls);
  let checks = 0;
  const p = await openPanel({ url: ark('HRT1-CEN1'), storage: Object.assign({}, ON), respond: async (msg, tab) => {
    if (msg.action === 'familysearchImageCheck') {
      checks++;
      if (checks === 1) return { ok: false, slowDown: true, error: 'FamilySearch asked us to slow down (HTTP 429)' };
    }
    return base(msg, tab);
  } });
  for (let i = 1; i <= 3; i++) {
    await p.capture();
    await settle();
    await nap(50);
  }
  assert.strictEqual(p.written.length, 3);
  const pc = p.storage.fsBatchLedger.pacing;
  assert.strictEqual(pc.rateEvents, 1, 'one slow-down counted ' + pc.rateEvents + ' times');
  assert.strictEqual(pc.resumeReason, 'ratelimit');
});

test('second audit N2: with stamps pinned ahead of the clock, "Read my clippings list again" still wins over a page on its way', async () => {
  const ahead = Date.now() + 24 * 3600 * 1000; // saved while the clock ran a day fast
  const L = { version: 1, items: {}, order: [], log: [], listComplete: true, listCursor: 0, user: ME.username, listAt: ahead };
  const sharedStore = JSON.parse(JSON.stringify(Object.assign({}, ON, { npBatchLedger: L })));
  sharedStore.npBatchLedger.listComplete = false;
  let release = null;
  const base = npSite([]);
  const page = (cursor) => (cursor === 24
    ? { ok: true, user: ME.username, more: false, nextCursor: null, clippings: [listed(202, 'Hartley wedding', NP_B)] }
    : { ok: true, user: ME.username, more: true, nextCursor: 24, clippings: [listed(101, 'Obituary', NP_A)] });
  const a = await openPanel({ url: NP_A, sharedStore, respond: async (msg, tab) => {
    if (msg.action !== 'newspapersList') return base(msg, tab);
    if (!release) await new Promise((r) => { release = r; });
    return page(msg.cursor);
  } });
  quick(a);
  const run = a.batchEl('np-start').fire('click');
  await settle();
  assert.ok(release, 'the first list page was not asked for');
  const b = await openPanel({ url: NP_A, respond: base, sharedStore });
  await b.batchEl('np-relist').fire('click');
  await settle();
  release();
  await run;
  await settle();
  assert.deepStrictEqual(a.sent.filter((m) => m.action === 'newspapersList').map((m) => m.cursor), [0, 0, 24]);
});

test('second audit N3 / third audit M1: a fault in the add-on at one record is set aside on the second Start, the next is reached; a real outage still stops', async () => {
  const base = ancestrySite();
  const fault = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN
      ? { ok: false, codeError: true, error: 'the capture add-on could not read this record (TypeError: x is undefined) - a fault in the add-on, not the site' }
      : base(msg, tab)) });
  quick(fault);
  await start(fault, 'anc');
  assert.strictEqual(fault.storage.ancBatchLedger.items['90001:1000001'].state, 'queued');
  await start(fault, 'anc');
  assert.strictEqual(fault.storage.ancBatchLedger.items['90001:1000001'].state, 'failed');
  assert.match(fault.storage.ancBatchLedger.items['90001:1000001'].lastError, /stopped the batch 2 times at this record/);
  assert.strictEqual(fault.storage.ancBatchLedger.items['90002:2000001'].state, 'done');
  // A real outage - every record fails: the run still stops, and sets nothing aside.
  const out = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => (msg.action === 'ancestryRecordInfo'
      ? { ok: false, transient: true, error: 'the connection broke off (Failed to fetch) - press Capture again later' }
      : base(msg, tab)) });
  quick(out);
  await start(out, 'anc');
  await start(out, 'anc');
  await start(out, 'anc');
  assert.match(out.batchEl('anc-status').textContent, /^Stopped: the connection broke off/);
  assert.strictEqual(out.written.length, 0);
  assert.strictEqual(out.storage.ancBatchLedger.items['90001:1000001'].state, 'queued');
});

test('second audit N4: a slow-down from a host that is not a batch site holds no batch back; one from a batch site holds back only that site', async () => {
  const base = ancestrySite();
  const asked = [];
  const p = await openPanel({ url: CALVIN, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([ETHEL]), fsBatchLedger: fsLedger(['HRT1-DTH1']) }),
    respond: (msg, tab) => {
      if (msg.action === 'fetchAsset') {
        asked.push(msg.url);
        return { ok: false, status: 429, error: 'the page refused that download (HTTP 429)' };
      }
      return base(msg, tab);
    } });
  p.$('f-asset-url').value = 'https://records.example-county.gov/scans/1880/calvin.jpg';
  await p.capture();
  await settle();
  await nap(50);
  assert.deepStrictEqual(asked, ['https://records.example-county.gov/scans/1880/calvin.jpg']);
  assert.ok(!(p.storage.ancBatchLedger.pacing && p.storage.ancBatchLedger.pacing.resumeAt > Date.now()),
    'the Ancestry batch was held back for another host\'s 429');
  // A typed address on FamilySearch: FamilySearch's batch, not Ancestry's.
  p.$('f-asset-url').value = 'https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG9';
  await p.capture();
  await settle();
  await nap(50);
  assert.ok(p.storage.fsBatchLedger.pacing && p.storage.fsBatchLedger.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
  assert.ok(!(p.storage.ancBatchLedger.pacing && p.storage.ancBatchLedger.pacing.resumeAt > Date.now()));
});

// ── PR #224 Codex 4504665602: a tolerated secondary request's slow-down ─────

test('Codex 4504665602: two clippings whose text requests get 429 while the tiles come - the batch takes the break', async () => {
  const lists = [{ ok: true, user: ME.username, more: false, nextCursor: null, clippings: [
    listed(101, 'Obituary for Calvin Hartley', NP_A), listed(202, 'Hartley wedding', NP_B)] }];
  const base = npSite(lists);
  const textAsks = [];
  const p = await openPanel({ url: NP_A, storage: ON, respond: (msg, tab) => {
    if (msg.action === 'newspapersClipText') {
      textAsks.push(msg.url);
      return { ok: false, status: 429, slowDown: true, error: 'HTTP 429' };
    }
    return base(msg, tab);
  } });
  quick(p);
  await start(p, 'np');
  assert.ok(textAsks.length >= 1, 'no clipping text was asked for');
  // The clipping was saved (its text is optional), and then the break.
  assert.strictEqual(p.written.length, 1);
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [NP_LIST, NP_A]);
  const L = p.storage.npBatchLedger;
  assert.strictEqual(L.items['202'].state, 'queued');
  assert.ok(L.pacing.resumeAt > Date.now() + 25 * 60 * 1000, 'no break after the text requests met 429');
});

test('Codex 4504665602 sweep: a batch site\'s host saying slow down to the page copy\'s pictures holds that batch back', async () => {
  const base = fagSite();
  const p = await openPanel({ url: FAG_CALVIN, storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(2) }),
    fetch: PHOTO_OK,
    respond: (msg, tab) => (msg.action === 'singlefile'
      ? { ok: true, html: '<html>copy</html>', slowHosts: ['images.findagrave.com'] } : base(msg, tab)) });
  quick(p);
  await start(p, 'fag');
  assert.strictEqual(p.navigations.length, 1);
  assert.ok(p.storage.fagBatchLedger.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
  // A host that is no batch site's holds nothing back.
  const q = await openPanel({ url: FAG_CALVIN, storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(2) }),
    fetch: PHOTO_OK,
    respond: (msg, tab) => (msg.action === 'singlefile'
      ? { ok: true, html: '<html>copy</html>', slowHosts: ['cdn.example.org'] } : base(msg, tab)) });
  quick(q);
  await start(q, 'fag');
  assert.strictEqual(q.navigations.length, 2);
});

test('Codex 4504894210: another batch site\'s host saying slow down during a capture holds THAT site back; this batch goes on', async () => {
  // A Find a Grave page whose pictures come from ancestrycdn.com (Ancestry's).
  const base = fagSite();
  const p = await openPanel({ url: FAG_CALVIN, storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(2) }),
    fetch: PHOTO_OK,
    respond: (msg, tab) => (msg.action === 'singlefile'
      ? { ok: true, html: '<html>copy</html>', slowHosts: ['www.ancestrycdn.com'] } : base(msg, tab)) });
  quick(p);
  await start(p, 'fag');
  const F = p.storage.fagBatchLedger;
  assert.strictEqual(p.navigations.length, 2);
  assert.deepStrictEqual(F.order.map((k) => F.items[k].state), ['done', 'done']);
  assert.ok(!(F.pacing && F.pacing.resumeAt > Date.now()), 'Find a Grave held back for Ancestry\'s slow-down');
  const A = p.storage.ancBatchLedger;
  assert.ok(A && A.pacing && A.pacing.resumeAt > Date.now() + 25 * 60 * 1000, 'no Ancestry break stored');
});

// ── PR #224 third audit (M1, M2), ported from the auditor's repros ──────────

// Over four Starts: past MAX_TROUBLE_TRIES, so a cause that ever counted would show (X1).
test('third audit M1, X1: no internet over four Starts sets nothing aside, and everything is saved once it is back', async () => {
  const OFFLINE = { ok: false, transient: true, error: 'could not reach FamilySearch - check your internet connection, then press Capture again' };
  let online = false;
  const calls = [];
  const base = familysearchSite(calls);
  const p = await openPanel({ url: ark('HRT1-CEN2'), storage: Object.assign({}, ON, { fsBatchLedger: fsLedger(['HRT1-CEN1', 'HRT1-DTH1']) }),
    respond: (msg, tab) => (!online && /^familysearch/.test(msg.action) ? OFFLINE : base(msg, tab)) });
  quick(p);
  for (let i = 1; i <= 5; i++) {
    if (i === 5) online = true;
    await start(p, 'fs');
    const L = p.storage.fsBatchLedger;
    assert.notStrictEqual(L.items['HRT1-CEN1'].state, 'failed', 'CEN1 set aside on Start ' + i);
    if (i < 5) assert.strictEqual(L.items['HRT1-CEN1'].stops || 0, 0, 'CEN1 counted on Start ' + i);
  }
  assert.strictEqual(p.storage.fsBatchLedger.items['HRT1-CEN1'].state, 'done');
  assert.strictEqual(p.storage.fsBatchLedger.items['HRT1-DTH1'].state, 'done');
});

test('third audit M1, X1: downloads the browser blocks over four Starts set nothing aside', async () => {
  const p = await openPanel({ url: HARRIET, respond: ancestrySite(), storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }) });
  quick(p);
  for (let i = 1; i <= 4; i++) {
    p.writeFails.add(p.written.length);
    await start(p, 'anc');
    const it = p.storage.ancBatchLedger.items['90001:1000001'];
    assert.deepStrictEqual([it.state, it.stops || 0], ['queued', 0], 'Start ' + i);
  }
  await start(p, 'anc');
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'done');
  assert.strictEqual(p.storage.ancBatchLedger.items['90002:2000001'].state, 'done');
});

test('third audit M2: "502 Bad Gateway" at a record over two Starts sets nothing aside; when the site is back it is saved', async () => {
  let down = true;
  const p = await openPanel({ url: HARRIET, respond: ancestrySite(),
    storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    titleFor: () => (down ? '502 Bad Gateway' : 'Calvin Hartley - 1880 census - Ancestry') });
  quick(p);
  for (let i = 1; i <= 3; i++) {
    if (i === 3) down = false;
    if (p.storage.ancBatchLedger.pacing) p.storage.ancBatchLedger.pacing.resumeAt = 0;
    await start(p, 'anc');
    if (i < 3) assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'queued', 'Start ' + i);
  }
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'done');
  assert.strictEqual(p.storage.ancBatchLedger.items['90002:2000001'].state, 'done');
});

test('third audit M1: a page that goes away before it answers (message port closed) counts as site trouble - 3 Starts, not 2', async () => {
  const base = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN ? PORT_CLOSED : base(msg, tab)) });
  quick(p);
  await start(p, 'anc');
  await start(p, 'anc');
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'queued');
  await start(p, 'anc');
  assert.strictEqual(p.storage.ancBatchLedger.items['90001:1000001'].state, 'failed');
  assert.match(p.storage.ancBatchLedger.items['90001:1000001'].lastError, /^Ancestry reported trouble with this record 3 times/);
  assert.strictEqual(p.storage.ancBatchLedger.items['90002:2000001'].state, 'done');
});

// ── PR #224 X1: a stop is sorted on its cause, never on the advice after it ──

// What content.js brokeOff answers for a fault thrown reading one clipping.
const NP_FAULT = { ok: false, codeError: true,
  error: "the capture add-on could not read this record (TypeError: Cannot read properties of undefined (reading 'rects')) - a fault in the add-on, not the site" };
const npQueue = () => ({ version: 1, items: {
  101: { id: 101, url: NP_A, pageId: 5550001, title: 'Obituary', state: 'queued', tries: 0 },
  202: { id: 202, url: NP_B, pageId: 5550001, title: 'Hartley wedding', state: 'queued', tries: 0 },
}, order: ['101', '202'], log: [], listComplete: true, listCursor: 0, user: ME.username });

test('X1: a fault reading one Newspapers.com clipping is set aside on the second Start, though the panel\'s advice names the panel; the next is saved', async () => {
  const p = await openPanel({ url: NP_B, respond: npPages({ [NP_A]: () => NP_FAULT })([]),
    storage: Object.assign({}, ON, { npBatchLedger: npQueue() }) });
  quick(p);
  await start(p, 'np');
  // The reason she sees still carries its advice; it decides nothing.
  assert.match(p.batchEl('np-status').textContent, /could not read this record.*open the panel again/);
  assert.deepStrictEqual([p.storage.npBatchLedger.items['101'].state, p.storage.npBatchLedger.items['101'].stops], ['queued', 1]);
  assert.strictEqual(p.written.length, 0);
  await start(p, 'np');
  const L = p.storage.npBatchLedger;
  assert.strictEqual(L.items['101'].state, 'failed');
  assert.match(L.items['101'].lastError, /stopped the batch 2 times at this record/);
  assert.strictEqual(L.items['202'].state, 'done');
  assert.deepStrictEqual(p.written.map((w) => p.capJson(w).url), [NP_B]);
});

test('X1: a clipping page the panel cannot use, in words no rule knows, is set aside after 3 Starts - "open the panel again" never makes it a run cause', async () => {
  for (const words of ['the page data does not match this address', 'could not re-read this page']) {
    const p = await openPanel({ url: NP_B, respond: npPages({ [NP_A]: () => ({ ok: false, error: words }) })([]),
      storage: Object.assign({}, ON, { npBatchLedger: npQueue() }) });
    quick(p);
    for (let i = 1; i <= 2; i++) {
      await start(p, 'np');
      const it = p.storage.npBatchLedger.items['101'];
      assert.deepStrictEqual([it.state, it.stops], ['queued', i], words + ', Start ' + i);
    }
    await start(p, 'np');
    const L = p.storage.npBatchLedger;
    assert.strictEqual(L.items['101'].state, 'failed', words);
    assert.match(L.items['101'].lastError, /stopped the batch 3 times at this record, so it is set aside/);
    assert.strictEqual(L.items['202'].state, 'done', words);
  }
});

test('X1: a stop cause nobody foresaw counts against its record - set aside after 3 Starts, and the next record is reached', async () => {
  const base = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN
      ? { ok: false, error: 'something nobody expected happened here' } : base(msg, tab)) });
  quick(p);
  for (let i = 1; i <= 2; i++) {
    await start(p, 'anc');
    const it = p.storage.ancBatchLedger.items['90001:1000001'];
    assert.deepStrictEqual([it.state, it.stops], ['queued', i], 'Start ' + i);
    assert.strictEqual(p.storage.ancBatchLedger.items['90002:2000001'].state, 'queued', 'Start ' + i);
  }
  await start(p, 'anc');
  const L = p.storage.ancBatchLedger;
  assert.strictEqual(L.items['90001:1000001'].state, 'failed');
  assert.match(L.items['90001:1000001'].lastError, /^something nobody expected happened here - it stopped the batch 3 times/);
  assert.strictEqual(L.items['90002:2000001'].state, 'done');
});

// ── PR #224 X1 correction: a 403 that says "sign in" is her session's, never a record's ──

test('X1 correction: every page image answering 403 "sign in" over four Starts sets nothing aside; once she signs in, all are saved', async () => {
  let signedIn = false;
  const q = npQueue();
  q.items['505'] = { id: 505, url: NP_C, pageId: 5550001, title: 'Hartley reunion', state: 'queued', tries: 0 };
  q.order.push('505');
  const p = await openPanel({ url: NP_B, storage: Object.assign({}, ON, { npBatchLedger: q }),
    respond: npPages({ [NP_C]: () => npInfo(npClip(505, 'Hartley reunion', NP_C)) })([]),
    fullPage: () => {
      if (signedIn) return {};
      // As lib/newspapers.js fullPage throws it for a 403 tile.
      throw new Error('Newspapers.com refused the page image (HTTP 403). Reload the page ' +
        '(its image pass lasts a day) and check you are signed in');
    } });
  quick(p);
  for (let i = 1; i <= 4; i++) {
    await start(p, 'np');
    const L = p.storage.npBatchLedger;
    for (const k of ['101', '202', '505']) {
      assert.deepStrictEqual([L.items[k].state, L.items[k].stops || 0], ['queued', 0], k + ', Start ' + i);
    }
    assert.match(p.batchEl('np-status').textContent, /^Stopped: .*signed in/, 'Start ' + i);
  }
  assert.strictEqual(p.written.length, 0);
  signedIn = true;
  await start(p, 'np');
  const L = p.storage.npBatchLedger;
  assert.deepStrictEqual(['101', '202', '505'].map((k) => L.items[k].state), ['done', 'done', 'done']);
  assert.strictEqual(p.written.length, 3);
});

test('X1 correction: a 403 for her own clippings list stops the run and counts nothing', async () => {
  const lists = [{ ok: false, error: 'Newspapers.com refused your clippings list (HTTP 403) - sign in and reload the page' }];
  // Her queue, its list not yet read to the end: the Start reads on.
  const r = await openPanel({ url: NP_A, respond: npSite(lists),
    storage: Object.assign({}, ON, { npBatchLedger: Object.assign(npQueue(), { listComplete: false }) }) });
  quick(r);
  await start(r, 'np');
  assert.match(r.batchEl('np-status').textContent, /^Stopped: could not read your clippings list: .*sign in/);
  assert.strictEqual(r.written.length, 0);
  const L = r.storage.npBatchLedger;
  assert.deepStrictEqual(['101', '202'].map((k) => [L.items[k].state, L.items[k].stops || 0]), [['queued', 0], ['queued', 0]]);
});

// Fifth audit Y1 (the auditor's r14): Newspapers.com coverage is per paper.
test('Y1: a clipping on a paper her subscription does not cover - the next one is saved, and it is set aside on the second Start', async () => {
  const uncovered = () => Object.assign(npInfo(npClip(101, 'Obituary', NP_A)), { ownClips: [],
    listError: 'Newspapers.com refused the list of clippings on this page (HTTP 403: you may need to sign in, ' +
      'or your subscription may not cover this paper)' });
  const p = await openPanel({ url: NP_B, respond: npPages({ [NP_A]: uncovered })([]),
    storage: Object.assign({}, ON, { npBatchLedger: npQueue() }) });
  quick(p);
  await start(p, 'np');
  let L = p.storage.npBatchLedger;
  assert.strictEqual(L.items['202'].state, 'done');
  assert.deepStrictEqual([L.items['101'].state, L.items['101'].stops], ['queued', 1]);
  assert.match(L.items['101'].lastError, /^Newspapers\.com would not give this clipping - your subscription may not cover this paper/);
  assert.deepStrictEqual(p.written.map((w) => p.capJson(w).url), [NP_B]);
  await start(p, 'np');
  L = p.storage.npBatchLedger;
  assert.strictEqual(L.items['101'].state, 'failed');
  assert.match(L.items['101'].lastError, /^Newspapers\.com would not give this clipping - your subscription may not cover this paper - it was refused on 2 Starts, so it is set aside/);
  assert.match(p.batchEl('np-status').textContent, /^Finished/);
});

// Fifth audit Y2 (the auditor's r15): offline, the tab shows the browser's own error page.
test('Y2: offline, a record page the add-on cannot read at all over three Starts sets nothing aside; once online, both are saved', async () => {
  let offline = true;
  const base = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    // On the browser's error page no content script answers.
    respond: (msg, tab) => (offline && tab.url !== HARRIET ? PORT_CLOSED : base(msg, tab)),
    titleFor: () => (offline ? 'www.ancestry.com' : 'A record - Ancestry') });
  quick(p);
  for (let i = 1; i <= 3; i++) {
    await start(p, 'anc');
    const it = p.storage.ancBatchLedger.items['90001:1000001'];
    assert.deepStrictEqual([it.state, it.stops || 0], ['queued', 0], 'Start ' + i);
  }
  offline = false;
  await start(p, 'anc');
  const L = p.storage.ancBatchLedger;
  assert.deepStrictEqual([L.items['90001:1000001'].state, L.items['90002:2000001'].state], ['done', 'done']);
});

// Sixth audit Z1 (the auditor's r16): signed out, with Seen It holding every
// other record - nothing asked of the site for those settles the probe.
test('Z1: signed out of FamilySearch, with every other record already held, two Starts count nothing; once signed in, all are saved', async () => {
  const SIGNED_OUT = { ok: false, error: 'FamilySearch asked you to sign in (HTTP 403). Sign in to FamilySearch in this tab, ' +
    'reload the page, then press Capture again' };
  // The ones not held are the fixture's records, so they can be saved once she signs in.
  const ids = ['HRT1-CEN1', 'HRT1-BBB1', 'HRT1-DTH1', 'HRT1-DDD1', 'HRT1-MAR1', 'HRT1-FFF1'];
  const held = { 'fsrec:HRT1-BBB1': 'captured', 'fsrec:HRT1-DDD1': 'captured', 'fsrec:HRT1-FFF1': 'captured' };
  let signedOut = true;
  const base = familysearchSite([]);
  const p = await openPanel({ url: ark('HRT1-CEN2'), seenIt: held, storage: Object.assign({}, ON, { fsBatchLedger: fsLedger(ids) }),
    respond: (msg, tab) => (signedOut && /^familysearch/.test(msg.action) && tab.url !== ark('HRT1-CEN2') ? SIGNED_OUT : base(msg, tab)) });
  quick(p);
  for (let i = 1; i <= 2; i++) {
    await start(p, 'fs');
    const L = p.storage.fsBatchLedger;
    for (const id of ['HRT1-CEN1', 'HRT1-DTH1', 'HRT1-MAR1']) {
      const it = L.items[id];
      assert.deepStrictEqual([it.state, it.stops || 0, !!it.ownRefusal], ['queued', 0, false], id + ', Start ' + i);
    }
    assert.match(p.batchEl('fs-status').textContent, /^Stopped: FamilySearch asked you to sign in/, 'Start ' + i);
  }
  signedOut = false;
  await start(p, 'fs');
  const L = p.storage.fsBatchLedger;
  assert.deepStrictEqual(ids.map((id) => L.items[id].state), ids.map(() => 'done'));
});

test('Z1: a probe passes only on a record the site answered - one Seen It holds is passed over, and the next is asked', async () => {
  // Every page image refused "...check you are signed in"; the clipping
  // between them is already in the archive, so nothing is asked of the site for it.
  let signedIn = false;
  const q = npQueue();
  q.items['505'] = { id: 505, url: NP_C, pageId: 5550001, title: 'Hartley reunion', state: 'queued', tries: 0 };
  q.order.push('505');
  const p = await openPanel({ url: NP_B, seenIt: { 'clip:202': 'captured' }, storage: Object.assign({}, ON, { npBatchLedger: q }),
    respond: npPages({ [NP_C]: () => npInfo(npClip(505, 'Hartley reunion', NP_C)) })([]),
    fullPage: () => {
      if (signedIn) return {};
      throw new Error('Newspapers.com refused the page image (HTTP 403). Reload the page ' +
        '(its image pass lasts a day) and check you are signed in');
    } });
  quick(p);
  for (let i = 1; i <= 2; i++) {
    await start(p, 'np');
    const L = p.storage.npBatchLedger;
    assert.strictEqual(L.items['202'].state, 'done', 'Start ' + i);
    for (const k of ['101', '505']) {
      assert.deepStrictEqual([L.items[k].state, L.items[k].stops || 0, !!L.items[k].ownRefusal], ['queued', 0, false], k + ', Start ' + i);
    }
    assert.match(p.batchEl('np-status').textContent, /^Stopped: .*signed in/, 'Start ' + i);
  }
  signedIn = true;
  await start(p, 'np');
  const L = p.storage.npBatchLedger;
  assert.deepStrictEqual(['101', '202', '505'].map((k) => L.items[k].state), ['done', 'done', 'done']);
});

// ── the one writer: the service worker (lib/batch-store.js) ─────────────────

const isOp = (name) => (msg) => msg.type === 'fha-batch' && (msg.ops || []).some((o) => o[0] === name);

test('one writer: the service worker stopped after counting a stop, before it answered - the stop counts once, and the next Start sets the clipping aside', async () => {
  const p = await openPanel({ url: NP_B, respond: npPages({ [NP_A]: () => NP_FAULT })([]),
    storage: Object.assign({}, ON, { npBatchLedger: npQueue() }) });
  quick(p);
  p.worker.stopAfter = isOp('markRefused');
  await start(p, 'np');
  assert.strictEqual(p.worker.restarts, 1);
  const L = p.storage.npBatchLedger;
  assert.deepStrictEqual([L.items['101'].state, L.items['101'].stops], ['queued', 1]);
  assert.match(p.batchEl('np-status').textContent, /^Stopped: Newspapers\.com: .*could not read this record/);
  // Sent again with its own id, and answered from what was stored.
  const asked = p.worker.delivered.filter(isOp('markRefused'));
  assert.deepStrictEqual([asked.length, asked[0].id === asked[1].id], [2, true]);
  await start(p, 'np');
  assert.deepStrictEqual([p.storage.npBatchLedger.items['101'].state, p.storage.npBatchLedger.items['202'].state],
    ['failed', 'done']);
});

test('one writer: the service worker restarted between two records - the run goes on, saves both, and lets its lease go', async () => {
  const p = await openPanel({ url: HARRIET, respond: ancestrySite(), storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }) });
  quick(p);
  p.worker.stopAfter = isOp('markDone');
  await start(p, 'anc');
  assert.strictEqual(p.worker.restarts, 1);
  const L = p.storage.ancBatchLedger;
  assert.deepStrictEqual([L.items['90001:1000001'].state, L.items['90002:2000001'].state], ['done', 'done']);
  assert.strictEqual(p.written.length, 2, 'a record was saved twice');
  assert.strictEqual(L.log.filter((l) => / done 90001:1000001 /.test(l)).length, 1, 'the save was noted twice');
  assert.match(p.batchEl('anc-status').textContent, /^Finished\. 2 done/);
  assert.strictEqual(p.storage.batchLease, undefined);
});

test('one writer: a service worker that does not answer stops the run plainly - nothing more is downloaded, and Start says why', async () => {
  const base = ancestrySite();
  let p = null;
  p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: (msg, tab) => {
      if (msg.action === 'ancestryImage') p.worker.down = true; // gone while Calvin's record is saved
      return base(msg, tab);
    } });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.strictEqual(p.written.length, 1);
  assert.match(p.batchEl('anc-status').textContent,
    /^Stopped: the browser could not keep the batch’s progress \(the add-on’s background part did not answer: Could not establish connection\. Receiving end does not exist\.\), so nothing more was downloaded/);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.match(p.batchEl('anc-status').textContent, /^Did not start: the browser could not keep the batch’s progress/);
  // Back: the record saved but never noted is saved again (never lost), and the run goes on.
  p.worker.down = false;
  await start(p, 'anc');
  assert.deepStrictEqual(['90001:1000001', '90002:2000001'].map((k) => p.storage.ancBatchLedger.items[k].state), ['done', 'done']);
});

test('one writer: a panel closed mid-run lets the batch go at once - another window\'s Start is not refused', async () => {
  const sharedStore = JSON.parse(JSON.stringify(Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) })));
  const base = ancestrySite();
  let release;
  const gate = new Promise((r) => { release = r; });
  // Window A's run is held at Calvin's record when its panel is closed.
  const a = await openPanel({ url: HARRIET, sharedStore, respond: async (msg, tab) => {
    if (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN) await gate;
    return base(msg, tab);
  } });
  quick(a);
  const run = a.batchEl('anc-start').fire('click');
  try {
    await settle();
    assert.strictEqual(sharedStore.batchLease.site, 'ancestry');
    a.close();
    await settle();
    assert.strictEqual(sharedStore.batchLease, undefined, 'the closed panel\'s lease was kept');
    const b = await openPanel({ url: HARRIET, sharedStore, respond: base });
    quick(b);
    await start(b, 'anc');
    assert.match(b.batchEl('anc-status').textContent, /^Finished\. 2 done/);
  } finally {
    // (A closed panel runs nothing more; here its held run is let finish.)
    release();
    await a.batchEl('anc-pause').fire('click');
    await Promise.race([run, nap(3000)]);
  }
});

test('one writer: a window that is not running shows another window\'s change to its queue as it is made', async () => {
  const sharedStore = JSON.parse(JSON.stringify(ON));
  const a = await openPanel({ url: CALVIN, respond: ancestrySite(), sharedStore });
  const b = await openPanel({ url: CALVIN, respond: ancestrySite(), sharedStore });
  assert.match(b.batchEl('anc-status').textContent, /^Not running\. Nothing queued yet\./);
  await importGed(a, 'calvin.ged', gedFor('90001', '1000001', 'Calvin /Hartley/'));
  await settle();
  assert.match(b.batchEl('anc-status').textContent, /^Not running\. 0 done, 1 to go\./);
});

test('Codex 4505299727: a record saved by hand in another window while the batch was saving it stays done', async () => {
  const sharedStore = JSON.parse(JSON.stringify(Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) })));
  let release;
  const gate = new Promise((r) => { release = r; });
  const base = ancestrySite();
  // Window A's batch: Calvin's scan will not come, so it is saved in part.
  const a = await openPanel({ url: HARRIET, sharedStore, respond: async (msg, tab) => {
    if (msg.action === 'ancestryRecordInfo' && tab.url === CALVIN) await gate;
    if (msg.action === 'ancestryImage') return { ok: false, transient: true, error: 'the scan stopped coming part way' };
    return base(msg, tab);
  } });
  quick(a);
  const run = a.batchEl('anc-start').fire('click');
  try {
    await settle();
    // Window B: Calvin by hand, whole.
    const b = await openPanel({ url: CALVIN, sharedStore, respond: base });
    await b.capture();
    await settle();
    assert.strictEqual(sharedStore.ancBatchLedger.items['90001:1000001'].note, 'saved by hand');
    release();
    await run;
    await settle();
    const it = sharedStore.ancBatchLedger.items['90001:1000001'];
    assert.deepStrictEqual([it.state, it.note], ['done', 'saved by hand']);
  } finally {
    release();
    await a.batchEl('anc-pause').fire('click');
    await Promise.race([run, nap(3000)]);
  }
});

test('Codex 4505299730: a first lease renewal that fails ends the run as any run ends - the lease is let go, and the next Start works', async () => {
  const p = await openPanel({ url: HARRIET, respond: ancestrySite(), storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }) });
  quick(p);
  let leaseWrites = 0;
  // The claim is written; its first renewal is refused.
  p.setStorageFault((k) => (k === 'batchLease' && ++leaseWrites === 2 ? 'QUOTA_BYTES quota exceeded' : null));
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations, []);
  assert.match(p.batchEl('anc-status').textContent,
    /^Did not start: the browser could not save the batch’s progress \(QUOTA_BYTES quota exceeded\), so nothing was downloaded/);
  assert.strictEqual(p.storage.batchLease, undefined, 'the lease was kept');
  assert.strictEqual(p.batchEl('anc-start').disabled, false);
  p.setStorageFault(null);
  await start(p, 'anc');
  assert.match(p.batchEl('anc-status').textContent, /^Finished\. 1 done/);
});

test('PR #231 audit W1 (#224 F2 on the busy-page path): a "429" page met just after another window\'s slow-down is counted - the third in a row gets the long break', async () => {
  const L = ancLedger([CALVIN, ETHEL]);
  L.pacing = { sinceShort: 0, shortEvery: 40, rateEvents: 1, resumeReason: 'ratelimit', resumeAt: Date.now() - 1000 };
  const sharedStore = JSON.parse(JSON.stringify(Object.assign({}, ON, { ancBatchLedger: L })));
  const a = await openPanel({ url: HARRIET, sharedStore, respond: ancestrySite(),
    titleFor: (u) => (u === CALVIN ? '429 Too Many Requests' : 'Ancestry') });
  quick(a);
  const first = a.holdNextGet(a.tab.id);
  const run = a.batchEl('anc-start').fire('click');
  await settle();
  first();
  // A's tab has gone to Calvin; its "429" page is about to be read.
  const page = a.holdNextGet(a.tab.id);
  await settle();
  await nap(50);
  await settle();
  assert.deepStrictEqual(a.navigations.map((n) => n.url), [CALVIN]);
  // Window B: the second slow-down in a row.
  const b = await slowSourcesWindow('https://www.ancestry.com/family-tree/person/tree/1/person/2/facts', sharedStore, 'anc');
  await b.batchEl('anc-page').fire('click');
  await settle();
  assert.deepStrictEqual([sharedStore.ancBatchLedger.pacing.rateEvents, sharedStore.ancBatchLedger.pacing.resumeReason], [2, 'ratelimit']);
  page();
  await Promise.race([run, nap(3000)]);
  await settle();
  const p = sharedStore.ancBatchLedger.pacing;
  assert.match(a.batchEl('anc-status').textContent, /^Stopped: Ancestry answered with a busy or error page/);
  assert.deepStrictEqual([p.resumeReason, p.rateEvents], ['long', 0], 'the third slow-down in a row got ' + p.resumeReason);
  assert.ok(p.resumeAt > Date.now() + 3.5 * 3600 * 1000);
});

test('PR #231 audit W2: a record the batch saved in full stays done when a later Capture by hand of it misses its scan - the next Start never downloads it again', async () => {
  const L = ancLedger([CALVIN, ETHEL]);
  Object.assign(L.items['90001:1000001'], { state: 'done', bundle: 'calvin-1910-census-20261101', doneAt: '2026-11-01T00:00:00.000Z' });
  let image = { ok: false, transient: true, error: 'the scan stopped coming part way' };
  const base = ancestrySite();
  const p = await openPanel({ url: CALVIN, storage: Object.assign({}, ON, { ancBatchLedger: L }),
    respond: (msg, tab) => (msg.action === 'ancestryImage' && image ? image : base(msg, tab)) });
  quick(p);
  await p.capture();
  await settle();
  const it = p.storage.ancBatchLedger.items['90001:1000001'];
  assert.deepStrictEqual([it.state, it.bundle, 'imageKey' in it], ['done', 'calvin-1910-census-20261101', false]);
  image = null;
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [ETHEL]);
});

// ── a tree person's Ancestry gallery ─────────────────────────────────────────
// The owner: "batch-download a person's gallery too" - the photos, clippings
// and documents on the person's Gallery tab, each saved as Capture saves a
// shared item by hand, and never one the archive already holds.

const GALLERY = 'https://www.ancestry.com/family-tree/person/tree/90000001/person/90000002/gallery?galleryPage=1&tab=gallery';
const GAL_A = 'a1100000-1234-4abc-8def-0123456789ab';
const GAL_B = 'b2200000-1234-4abc-8def-0123456789ab';
const GAL_C = 'c3300000-1234-4abc-8def-0123456789ab';
const viewer = (guid) => 'https://www.ancestry.com/mediaui-viewer/collection/1030/tree/90000001/person/90000002/media/' + guid;
const FIXTURE_MEDIA = '7c0ffee0-1234-4abc-8def-0123456789ab'; // the photo in ancestry-media-photo.html

// Ancestry for a gallery's items, as content.js composes the lib: each item's
// viewer page is the shared-photo fixture, made that item's. `behind[guid]`:
// so many reads at Capture find Ancestry's Details still on the item shown
// before (Infinity: always). `away`: items whose address shows a page that is
// no photo at all (Ancestry sent the tab elsewhere). `bare[guid]`: so many
// reads at Capture find the picture drawn but Ancestry's Details panel not
// yet. `panel`: items shown in Ancestry's own viewer markup (its Details
// panel, #mediaViewerDetailsPanel). Records as ancestrySite.
function gallerySite({ behind = {}, away = [], bare = {}, panel = [] } = {}) {
  const records = ancestrySite();
  const PANEL = sample('ancestry-media-panel');
  const NO_PANEL = PANEL.replace(/ {4}<div class="taggingSidebarWrapper">[\s\S]*?(?=\n {2}<\/div>\n {2}<footer>)/, '');
  assert.ok(NO_PANEL.length < PANEL.length / 2 && !NO_PANEL.includes('id="mediaViewerDetailsPanel"'), 'the fixture edit took');
  const left = Object.assign({}, behind);
  const bareLeft = Object.assign({}, bare);
  return (msg, tab) => {
    const media = anc.ancParseMediaPage(tab.url);
    if (msg.action === 'ancestryPersonGallery') {
      return BS.batchAncGallery(parse(fs.readFileSync(path.join(SAMPLES, 'ancestry-person-gallery.html'), 'utf8')), tab.url);
    }
    if (!media) return records(msg, tab);
    const guid = media.mediaId;
    if (away.includes(guid)) {
      return msg.action === 'prefill'
        ? { ok: true, prefill: { url: tab.url, title: 'Ancestry', people: [], recipeHint: 'ancestry', ancestryPhoto: false,
          ancestryRecord: false } }
        : { ok: false, error: 'unexpected ' + msg.action };
    }
    // The viewer's picture of this item, its alt text another item's title,
    // under Details that still describe that other item.
    const stale = PANEL.replace('<div class="viewerStage">', '<div class="viewerStage"><img id="' + guid +
      '" alt="Another item" src="https://www.ancestry.com/api/media/retrieval/v2/image/namespaces/4242/media/' + guid +
      '?client=trees-mediaservice&amp;imageQuality=hq">');
    const html = (left[guid] || 0) > 0 ? stale
      : (bareLeft[guid] || 0) > 0 ? NO_PANEL.split(FIXTURE_MEDIA).join(guid)
        : panel.includes(guid) ? PANEL.split(FIXTURE_MEDIA).join(guid)
          : sample('ancestry-media-photo').split(FIXTURE_MEDIA).join(guid);
    const read = () => {
      const d = parse(html);
      const i = anc.ancMediaFrom(d, tab.url, { title: d.title, origin: 'https://www.ancestry.com' });
      if (i.ok) i.hints = anc.ancMediaHints(i.details);
      return i;
    };
    switch (msg.action) {
      case 'prefill': {
        const info = read();
        const ok = info.ok ? info : null;
        return { ok: true, prefill: { url: tab.url, title: ok ? ok.media.title : 'Ancestry', sourceDate: ok ? ok.hints.sourceDate || '' : null,
          people: ok ? (ok.details.linkedTo || []).slice() : [], repository: 'ancestry.com', recipeHint: 'ancestry',
          sourceType: (ok && ok.hints.sourceType) || 'photo', ancestryPhoto: true, ancestryMediaId: guid,
          ancestryPhotoShown: ok ? Object.keys(ok.details) : null,
          ancestryPhotoNotReady: !info.ok && info.transient ? info.error : null, ancestryRecord: false } };
      }
      case 'ancestryPhotoInfo': {
        const info = read();
        if ((left[guid] || 0) > 0) left[guid] -= 1;
        else if ((bareLeft[guid] || 0) > 0) bareLeft[guid] -= 1;
        return info;
      }
      case 'ancestryPhoto':
        return { ok: true, base64: Buffer.from('fictional photo ' + guid).toString('base64'), ext: 'jpg', contentType: 'image/jpeg' };
      case 'pagehtml': return { ok: true, html };
      default: return { ok: false, error: 'unexpected ' + msg.action };
    }
  };
}

// A queue holding gallery items as the gallery button leaves them.
function galleryLedger(guids, L) {
  L = L || ancLedger([]);
  for (const g of guids) {
    const key = 'med:' + g;
    L.items[key] = { key, mediaId: g, url: viewer(g), persons: ['Thomas Hartley'], title: 'item ' + g.slice(0, 4),
      state: 'queued', tries: 0 };
    L.order.push(key);
  }
  return L;
}

test('a person\'s gallery: the button queues its photos and documents beside her records, and says when there is another page', async () => {
  const p = await openPanel({ url: GALLERY, respond: gallerySite(),
    storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }) });
  await p.batchEl('anc-gallery').fire('click');
  await settle();
  const L = p.storage.ancBatchLedger;
  assert.deepStrictEqual(L.order, ['90001:1000001', 'med:' + GAL_A, 'med:' + GAL_B, 'med:' + GAL_C]);
  assert.deepStrictEqual(L.items['90001:1000001'], ancLedger([CALVIN]).items['90001:1000001']);
  assert.deepStrictEqual(L.items['med:' + GAL_A].persons, ['Thomas Hartley']);
  assert.strictEqual(L.items['med:' + GAL_A].title, 'Thomas Hartley at the Fairview farm');
  assert.strictEqual(L.items['med:' + GAL_C].url, 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + GAL_C);
  const said = p.batchEl('anc-status').textContent;
  assert.match(said, /^Thomas Hartley’s gallery, page 1: 3 found, 3 new to the queue\./);
  assert.match(said, /This gallery has another page: open it, then press “Add the photos and documents in this person’s gallery” again\.$/);
  // Nothing is followed on its own: the tab stays where she is.
  assert.deepStrictEqual(p.navigations, []);
  // On a person's Facts page, the gallery button queues nothing and says where to go.
  const facts = await openPanel({ url: 'https://www.ancestry.com/family-tree/person/tree/90000001/person/90000002/facts',
    respond: gallerySite(), storage: ON });
  await facts.batchEl('anc-gallery').fire('click');
  await settle();
  assert.ok(!facts.storage.ancBatchLedger || facts.storage.ancBatchLedger.order.length === 0);
  assert.match(facts.batchEl('anc-status').textContent, /^This is not a person’s Gallery page/);
});

test('a gallery item the archive holds is never fetched; the others are saved exactly as a Capture by hand saves them', async () => {
  const single = await openPanel({ url: viewer(GAL_B), respond: gallerySite() });
  await single.capture();
  assert.strictEqual(single.written.length, 1, single.result());
  const p = await openPanel({ url: CALVIN, respond: gallerySite(),
    seenIt: { ['med:' + GAL_A]: { state: 'filed', sid: 'S-0a1b2c3d4e' } },
    storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_A, GAL_B]) }) });
  quick(p);
  await start(p, 'anc');
  // Seen It was asked about the item by the key it knows it by; the held one was never opened.
  assert.deepStrictEqual(p.external[0].msg.keys, ['med:' + GAL_A]);
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [viewer(GAL_B)]);
  assert.strictEqual(p.written.length, 1, p.batchEl('anc-status').textContent);
  assert.deepStrictEqual(await snapshot(p.written[0]), await snapshot(single.written[0]));
  const cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.url, 'https://www.ancestry.com/mediaui-viewer/collection/1030/tree/90000001/person/90000002/media/' + GAL_B);
  assert.strictEqual(cap.assets[0].role, 'front');
  const L = p.storage.ancBatchLedger;
  assert.deepStrictEqual([L.items['med:' + GAL_A].state, L.items['med:' + GAL_A].bundle],
    ['done', '(already in the archive, source S-0a1b2c3d4e)']);
  assert.deepStrictEqual([L.items['med:' + GAL_B].state, L.items['med:' + GAL_B].bundle], ['done', p.written[0].bundleName]);
  assert.match(p.batchEl('anc-status').textContent, /^Finished\. 2 done, 0 to go\./);
});

test('a gallery item whose details have not caught up is tried again - never saved without them', async () => {
  // Behind at the first try, caught up by the second: saved once, with its details.
  const p = await openPanel({ url: CALVIN, respond: gallerySite({ behind: { [GAL_A]: 1 } }),
    storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_A]) }) });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 1, p.batchEl('anc-status').textContent);
  const cap = p.capJson(p.written[0]);
  assert.doesNotMatch(cap.notes || '', /left out/);
  assert.match(cap.notes, /Place: Fairview, Breton, Kansas, USA/);
  let L = p.storage.ancBatchLedger;
  assert.strictEqual(L.items['med:' + GAL_A].state, 'done');
  assert.ok(L.log.some((l) => /try again later med:a1100000.*have not caught up/.test(l)), L.log.join('\n'));
  // Never caught up: nothing saved, and set aside with the reason, after its tries.
  const q = await openPanel({ url: CALVIN, respond: gallerySite({ behind: { [GAL_A]: Infinity } }),
    storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_A]) }) });
  quick(q);
  await start(q, 'anc');
  assert.strictEqual(q.written.length, 0);
  assert.strictEqual(q.sent.filter((m) => m.action === 'ancestryPhoto').length, 0, 'nothing downloaded');
  L = q.storage.ancBatchLedger;
  assert.strictEqual(L.items['med:' + GAL_A].state, 'failed');
  assert.match(L.items['med:' + GAL_A].lastError, /have not caught up/);
});

// Audit D1: nobody watches a batch. A page whose picture is drawn but whose
// Details panel is not yet would file an obituary as an undated, untitled
// photo; the batch waits for the details instead.
test('a gallery item whose Details panel has not appeared is tried again - never saved as a bare photo', async () => {
  // In Ancestry's own markup, with its Details panel: saved with its details.
  const ok = await openPanel({ url: CALVIN, respond: gallerySite({ panel: [GAL_B] }),
    storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_B]) }) });
  quick(ok);
  await start(ok, 'anc');
  assert.strictEqual(ok.written.length, 1, ok.batchEl('anc-status').textContent);
  assert.strictEqual(ok.capJson(ok.written[0]).title, 'Wedding of Thomas Hartley and Margaret Ellis');
  assert.ok(ok.capJson(ok.written[0]).source_date, 'its date is filed');
  // The panel not drawn at the first try, there by the second: saved once, with its details.
  const late = await openPanel({ url: CALVIN, respond: gallerySite({ panel: [GAL_B], bare: { [GAL_B]: 1 } }),
    storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_B]) }) });
  quick(late);
  await start(late, 'anc');
  assert.strictEqual(late.written.length, 1, late.batchEl('anc-status').textContent);
  assert.ok(late.capJson(late.written[0]).source_date, 'its date is filed');
  let L = late.storage.ancBatchLedger;
  assert.ok(L.log.some((l) => /try again later med:b2200000.*details have not appeared/.test(l)), L.log.join('\n'));
  // Never drawn: nothing saved, nothing downloaded; set aside with the reason after its tries.
  const never = await openPanel({ url: CALVIN, respond: gallerySite({ bare: { [GAL_B]: Infinity } }),
    storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_B]) }) });
  quick(never);
  await start(never, 'anc');
  assert.strictEqual(never.written.length, 0);
  assert.strictEqual(never.sent.filter((m) => m.action === 'ancestryPhoto').length, 0, 'nothing downloaded');
  L = never.storage.ancBatchLedger;
  assert.deepStrictEqual([L.items['med:' + GAL_B].state, L.items['med:' + GAL_B].tries], ['failed', 2]);
  assert.match(L.items['med:' + GAL_B].lastError, /details have not appeared on the page yet/);
  // A Capture by hand of the same page is as before: saved, with what the page shows.
  const hand = await openPanel({ url: viewer(GAL_B), respond: gallerySite({ bare: { [GAL_B]: Infinity } }) });
  await hand.capture();
  assert.strictEqual(hand.written.length, 1, hand.result());
});

test('a gallery item whose address shows no photo or document is set aside with the reason, and the run goes on', async () => {
  const p = await openPanel({ url: CALVIN, respond: gallerySite({ away: [GAL_A] }),
    storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_A, GAL_B]) }) });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [viewer(GAL_A), viewer(GAL_B)]);
  assert.strictEqual(p.written.length, 1);
  const L = p.storage.ancBatchLedger;
  assert.strictEqual(L.items['med:' + GAL_A].state, 'failed');
  assert.match(L.items['med:' + GAL_A].lastError, /not a photo or document page/);
  assert.strictEqual(L.items['med:' + GAL_B].state, 'done');
});

test('a shared photo saved by hand joins the Ancestry queue as done, so a batch never downloads it again', async () => {
  const p = await openPanel({ url: viewer(GAL_A), respond: gallerySite(),
    storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_A, GAL_B]) }) });
  quick(p);
  await p.capture();
  await settle();
  assert.deepStrictEqual([p.storage.ancBatchLedger.items['med:' + GAL_A].state,
    p.storage.ancBatchLedger.items['med:' + GAL_A].note], ['done', 'saved by hand']);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [viewer(GAL_B)]);
  assert.strictEqual(p.written.length, 2);
});

// ── Newspapers.com clippings found on Ancestry ──────────────────────────────
// A gallery item that is a copy of a clipping is never saved from Ancestry:
// the archive holding the clipping makes it done, and otherwise the clipping
// goes to the Newspapers.com batch with the person it was queued for. A
// person's sources that link a clipping queue it there too. Whoever made it.

const FOUND = 'https://www.newspapers.com/clip/303/hartley-barn-raising/';
function clipGallerySite(clips) {
  const base = gallerySite();
  return (msg, tab) => {
    const r = base(msg, tab);
    const m = anc.ancParseMediaPage(tab.url);
    if (msg.action === 'prefill' && m && clips[m.mediaId]) r.prefill.ancestryNewspapersClip = clips[m.mediaId];
    return r;
  };
}

test('a gallery item that is a Newspapers.com clipping goes to the Newspapers.com batch, never saved from Ancestry', async () => {
  const p = await openPanel({ url: CALVIN, respond: clipGallerySite({ [GAL_A]: { clippingId: 303, url: FOUND } }),
    storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_A, GAL_B]) }) });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [viewer(GAL_A), viewer(GAL_B)]);
  assert.strictEqual(p.written.length, 1, 'Ancestry\'s copy of the clipping was saved');
  assert.strictEqual(p.capJson(p.written[0]).url, viewer(GAL_B));
  const L = p.storage.ancBatchLedger;
  assert.deepStrictEqual([L.items['med:' + GAL_A].state, L.items['med:' + GAL_A].bundle], ['done', '(sent to the Newspapers.com batch)']);
  const N = p.storage.npBatchLedger;
  assert.deepStrictEqual(N.order, ['303']);
  assert.deepStrictEqual([N.items['303'].url, N.items['303'].state, N.items['303'].persons], [FOUND, 'queued', ['Thomas Hartley']]);
  assert.deepStrictEqual(N.items['303'].foundFor, ['Thomas Hartley']);
});

test('a gallery item whose clipping the archive holds is done, and nothing is queued or saved', async () => {
  const p = await openPanel({ url: CALVIN, respond: clipGallerySite({ [GAL_A]: { clippingId: 303, url: FOUND } }),
    seenIt: { 'clip:303': { state: 'filed', sid: 'S-0a1b2c3d4e' } },
    storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_A]) }) });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 0);
  assert.strictEqual(p.storage.ancBatchLedger.items['med:' + GAL_A].bundle,
    '(already in the archive, source S-0a1b2c3d4e, as Newspapers.com clipping 303)');
  assert.ok(!p.storage.npBatchLedger || !p.storage.npBatchLedger.order.length);
});

test('F3: a gallery item Ancestry sent on to another item that is a clipping is not marked done, and that clipping is not queued for her person', async () => {
  const site = clipGallerySite({ [GAL_B]: { clippingId: 303, url: FOUND } });
  const p = await openPanel({ url: CALVIN, respond: (msg, tab) => {
    if (tab.url === viewer(GAL_A)) tab.url = viewer(GAL_B);
    return site(msg, tab);
  }, storage: Object.assign({}, ON, { ancBatchLedger: galleryLedger([GAL_A]) }) });
  quick(p);
  await start(p, 'anc');
  const it = p.storage.ancBatchLedger.items['med:' + GAL_A];
  assert.notStrictEqual(it.state, 'done', 'the queued item was marked done though never saved');
  assert.match(it.lastError || '', /not the one queued/);
  assert.strictEqual(p.written.length, 0);
  assert.ok(!p.storage.npBatchLedger || !p.storage.npBatchLedger.order.length, 'the other item\'s clipping was queued');
});

test('the Newspapers.com batch saves a clipping found on Ancestry, another member\'s too, with its person ticked', async () => {
  const theirs = Object.assign(npClip(303, 'Hartley barn raising', FOUND), { userId: 99, username: 'otherclipper' });
  const base = npSite([]);
  const respond = (msg, tab) => (msg.action === 'newspapersInfo' && tab.url === FOUND
    ? Object.assign(npInfo(theirs), { focusOwner: 'otherclipper' }) : base(msg, tab));
  const N = { version: 1, created: '2026-11-21T00:00:00.000Z', items: {}, order: [], log: [], listComplete: true, user: ME.username };
  require('../src/lib/capture-batch.js').addFoundClippings(N,
    [{ id: '303', url: FOUND, title: 'Hartley barn raising', persons: ['Thomas Hartley'], foundFor: ['Thomas Hartley'] }], 'gallery');
  const p = await openPanel({ url: NP_A, respond, storage: Object.assign({}, ON, { npBatchLedger: N }) });
  quick(p);
  await start(p, 'np');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [FOUND]);
  assert.strictEqual(p.written.length, 1, p.batchEl('np-status').textContent);
  assert.deepStrictEqual(p.capJson(p.written[0]).people, ['Thomas Hartley']);
  assert.strictEqual(p.storage.npBatchLedger.items['303'].state, 'done');
});

test('"Add the sources of the person in front of you" queues the clippings they link in the Newspapers.com batch', async () => {
  const FACTS = 'https://www.ancestry.com/family-tree/person/tree/90000001/person/90000002/facts';
  const html = '<html><body><h1>Thomas Hartley</h1><section id="sourcesSection">' +
    '<a href="/search/collections/90001/records/1000001">1880 United States Federal Census</a>' +
    '<a href="' + FOUND + '">Hartley barn raising</a></section></body></html>';
  const base = ancestrySite();
  const p = await openPanel({ url: FACTS, storage: ON, respond: (msg, tab) => (msg.action === 'ancestryPersonSources'
    ? BS.batchAncPersonSources(parse(html), tab.url) : base(msg, tab)) });
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.deepStrictEqual(p.storage.ancBatchLedger.order, ['90001:1000001']);
  const N = p.storage.npBatchLedger;
  assert.deepStrictEqual(N.order, ['303']);
  assert.deepStrictEqual(N.items['303'].persons, ['Thomas Hartley']);
  assert.deepStrictEqual(N.items['303'].foundFor, ['Thomas Hartley']);
  assert.match(p.batchEl('anc-status').textContent, /1 Newspapers\.com clipping found, 1 new to the Newspapers\.com queue/);
});

const today = () => {
  const d = new Date();
  return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, '0')).join('-');
};
const LEADS = 'fha-inbox/_tree-leads-' + today() + '.json';
const ONE_KEPT = '1 link the batch cannot save is kept in ' + LEADS + '.';

// ── a tree person's gravestones and records, queued from either tree ────────

const MEM_PAGE = 'https://www.findagrave.com/memorial/900000001/calvin-george-hartley';
const TREE_FACTS = 'https://www.ancestry.com/family-tree/person/tree/90000001/person/90000002/facts';
const TREE_HTML = '<html><body><h1>Calvin Hartley</h1><section id="sourcesSection">' +
  '<a href="/search/collections/90001/records/1000001">1880 United States Federal Census</a>' +
  '<a href="' + MEM_PAGE + '">Grave</a>' +
  '<a href="https://example.org/hartleys">county history</a></section></body></html>';
function ancestryTree(html) {
  const base = ancestrySite();
  return (msg, tab) => (msg.action === 'ancestryPersonSources'
    ? BS.batchAncPersonSources(parse(html), tab.url) : base(msg, tab));
}

test('"Add the sources of the person in front of you" on Ancestry queues their gravestone in the Find a Grave batch', async () => {
  const p = await openPanel({ url: TREE_FACTS, storage: ON, respond: ancestryTree(TREE_HTML) });
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.deepStrictEqual(p.storage.ancBatchLedger.order, ['90001:1000001']);
  const F = p.storage.fagBatchLedger;
  assert.deepStrictEqual(F.order, ['900000001']);
  assert.deepStrictEqual([F.items['900000001'].url, F.items['900000001'].persons, F.items['900000001'].foundFor],
    [MEM_PAGE, ['Calvin Hartley'], ['Calvin Hartley']]);
  const said = p.batchEl('anc-status').textContent;
  assert.match(said, /1 Find a Grave memorial found, 1 new to the Find a Grave queue \(press Start there to download it\)\./);
  assert.match(said, /\(also links to example\.org, not queued\)/);
  assert.doesNotMatch(said, /findagrave\.com/);
  // Pressed again: nothing is queued twice, and it says so.
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.deepStrictEqual(p.storage.fagBatchLedger.order, ['900000001']);
  assert.deepStrictEqual(p.storage.fagBatchLedger.items['900000001'].persons, ['Calvin Hartley']);
  const again = p.batchEl('anc-status').textContent;
  assert.match(again, /1 Find a Grave memorial found, already in the Find a Grave queue\./);
  assert.doesNotMatch(again, /new to the Find a Grave queue|press Start there/);
});

const memorials = (ids) => '<html><body><h1>Ethel Hartley</h1><section id="sourcesSection">' +
  ids.map((id) => '<a href="https://www.findagrave.com/memorial/' + id + '">Grave</a>').join('') + '</section></body></html>';
// A Find a Grave queue holding these, saved or still to save, all found for Calvin.
function fagQueue(states) {
  const L = { version: 1, created: '2026-11-01T00:00:00.000Z', items: {}, order: [], pacing: null, log: [] };
  for (const [id, state] of Object.entries(states)) {
    L.items[id] = { key: id, memorialId: id, url: 'https://www.findagrave.com/memorial/' + id,
      persons: ['Calvin Hartley'], foundFor: ['Calvin Hartley'], title: '', state, tries: 0 };
    L.order.push(id);
  }
  return L;
}
async function addSources(ids, states) {
  const p = await openPanel({ url: TREE_FACTS, respond: ancestryTree(memorials(ids)),
    storage: Object.assign({}, ON, { fagBatchLedger: fagQueue(states) }) });
  await p.batchEl('anc-page').fire('click');
  await settle();
  return { p, said: p.batchEl('anc-status').textContent, F: p.storage.fagBatchLedger };
}
const NONE_OF_ITS_OWN = 'Ethel Hartley has no Ancestry records to queue. ';

test('Start is offered only for what is new, counted by what is new', async () => {
  const { said } = await addSources(['900000001', '900000002', '900000003'],
    { 900000001: 'done', 900000002: 'queued' });
  assert.strictEqual(said, NONE_OF_ITS_OWN + '3 Find a Grave memorials found, 1 new to the Find a Grave queue ' +
    '(press Start there to download it). 1 record was saved before this page named a person for it, so that name is ' +
    'not ticked on it.');
});

test('gravestones already saved or already queued are said to be, never offered for Start', async () => {
  const all = await addSources(['900000001', '900000002'], { 900000001: 'done', 900000002: 'done' });
  assert.strictEqual(all.said, NONE_OF_ITS_OWN + '2 Find a Grave memorials found, all already saved. 2 records were ' +
    'saved before this page named a person for them, so those names are not ticked on them.');
  const mixed = await addSources(['900000001', '900000002', '900000003'],
    { 900000001: 'done', 900000002: 'queued', 900000003: 'failed' });
  assert.match(mixed.said, /3 Find a Grave memorials found: 1 already saved, 1 already in the Find a Grave queue, 1 set aside there\./);
  const two = await addSources(['900000001', '900000002'], { 900000001: 'queued', 900000002: 'queued' });
  assert.strictEqual(two.said, NONE_OF_ITS_OWN + '2 Find a Grave memorials found, all already in the Find a Grave queue.');
});

test('a second person on a queued gravestone keeps both names; on a saved one she is told it is not ticked', async () => {
  const queued = await addSources(['900000001'], { 900000001: 'queued' });
  assert.deepStrictEqual([queued.F.items['900000001'].persons, queued.F.items['900000001'].foundFor],
    [['Calvin Hartley', 'Ethel Hartley'], ['Calvin Hartley', 'Ethel Hartley']]);
  const done = await addSources(['900000001'], { 900000001: 'done' });
  const words = NONE_OF_ITS_OWN + '1 Find a Grave memorial found, already saved. 1 record was saved before this page ' +
    'named a person for it, so that name is not ticked on it.';
  assert.strictEqual(done.said, words);
  assert.deepStrictEqual(done.F.items['900000001'].foundFor, ['Calvin Hartley']);
  // Still true, and still said, when she presses again.
  await done.p.batchEl('anc-page').fire('click');
  await settle();
  assert.strictEqual(done.p.batchEl('anc-status').textContent, words);
});

test('an Ancestry person with a gravestone and a web link but no records: the gravestone is queued and the link still named', async () => {
  const html = TREE_HTML.replace(/<a href="\/search[^<]*<\/a>/, '');
  const p = await openPanel({ url: TREE_FACTS, storage: ON, respond: ancestryTree(html) });
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.deepStrictEqual(p.storage.fagBatchLedger.order, ['900000001']);
  assert.strictEqual(p.batchEl('anc-status').textContent,
    'Calvin Hartley has no Ancestry records to queue (links to example.org). 1 Find a Grave memorial found, 1 new to ' +
    'the Find a Grave queue (press Start there to download it). ' + ONE_KEPT);
});

// ── the links no batch can save are kept in one list ────────────────────────

async function leadsFile(p) {
  const d = p.downloads.filter((x) => x.filename === LEADS).pop();
  return d ? JSON.parse(await (await fetch(d.url)).text()) : null;
}
const linkPage = (links) => '<html><body><h1>Calvin Hartley</h1><section id="sourcesSection">' +
  links.map(([href, title]) => '<a href="' + href + '">' + title + '</a>').join('') + '</section></body></html>';

test('a link on a tree person that no batch can save is kept in the list, once, with who, what, why and the day', async () => {
  const p = await openPanel({ url: TREE_FACTS, storage: ON, respond: ancestryTree(TREE_HTML) });
  assert.strictEqual(await leadsFile(p), null);
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.ok(p.batchEl('anc-status').textContent.endsWith(' ' + ONE_KEPT), p.batchEl('anc-status').textContent);
  const want = [{ person: 'Calvin Hartley', personPage: TREE_FACTS, link: 'https://example.org/hartleys',
    title: 'county history', why: 'the batch cannot save pages from example.org', day: today() }];
  assert.deepStrictEqual((await leadsFile(p)).links, want);
  await p.batchEl('anc-page').fire('click');
  await settle();
  const file = await leadsFile(p);
  assert.deepStrictEqual([file.count, file.links], [1, want]);
  assert.strictEqual(p.downloads.filter((x) => x.filename === LEADS).pop().conflictAction, 'overwrite');
});

test('no sign-in value reaches the list, in the file or in the add-on\'s storage', async () => {
  const pass = 'eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyIjoiYWJjIn0.c2lnbmF0dXJlMTIz';
  const p = await openPanel({ url: TREE_FACTS, storage: ON, respond: ancestryTree(linkPage([
    ['https://reader:hunter2@example.org/view?page=4&amp;sessionid=AB12CD34EF56GH78IJ', 'register, page 4'],
    ['https://example.net/deed?t=' + pass, 'deed ' + pass]])) });
  await p.batchEl('anc-page').fire('click');
  await settle();
  const file = await leadsFile(p);
  assert.deepStrictEqual(file.links.map((x) => x.link), ['https://example.org/view?page=4', 'https://example.net/deed']);
  for (const kept of [JSON.stringify(file), JSON.stringify(p.storage.treeLeads)]) {
    assert.doesNotMatch(kept, /hunter2|AB12CD34|eyJ/);
  }
});

test('a link the archive already has is not kept; one the archive cannot tell apart is', async () => {
  const respond = ancestryTree(linkPage([['https://example.org/hartleys', 'county history'],
    ['https://example.org/register?page=4', 'register']]));
  const p = await openPanel({ url: TREE_FACTS, storage: ON, respond, host: { held: ['https://example.org/hartleys'] } });
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.ok(p.batchEl('anc-status').textContent.endsWith(ONE_KEPT + ' 1 link is already in your archive.'),
    p.batchEl('anc-status').textContent);
  assert.deepStrictEqual((await leadsFile(p)).links.map((x) => x.title), ['register']);
  assert.deepStrictEqual(p.listCalls.filter((c) => c.action === 'checkUrl').map((c) => c.url), ['https://example.org/hartleys']);
});

test('a record that failed joins the list when the run ends, the end line says so, and it leaves once queued again', async () => {
  const p = await openFilm(filmLedger([DEED, TAX]), [], { over: (u) => (u.includes(DEED) && /dist\.jpg$/.test(u) ? 404 : null) });
  quick(p);
  await start(p, 'fs');
  assert.match(p.batchEl('fs-status').textContent,
    /^Finished\. .* 1 record this run could not save is listed in fha-inbox\/_tree-leads-[\d-]{10}\.json\.$/);
  assert.deepStrictEqual((await leadsFile(p)).links, [{ person: 'Calvin Hartley', personPage: '', link: filmArk(DEED), title: '',
    why: 'FamilySearch has no image at this address (HTTP 404)', day: today() }]);
  await p.batchEl('fs-retry').fire('click');
  await settle();
  assert.deepStrictEqual((await leadsFile(p)).links, []);
});

// The FamilySearch button on Ethel, whose sources are these source descriptions.
async function addFsDescriptions(sourceDescriptions, host) {
  const fetch = async (url) => ({ ok: true, status: 200, text: async () => JSON.stringify(url.endsWith('/sources')
    ? { sourceDescriptions } : { persons: [{ display: { name: 'Ethel Hartley' } }] }) });
  const p = await openPanel({ url: FS_TREE_CALVIN, storage: ON, host, respond: (msg, tab) => (msg.action === 'familysearchPersonSources'
    ? BS.batchFsPersonSources(tab.url, { fetch, base: tab.url, token: TOKEN }) : { ok: false, error: 'unexpected' }) });
  const press = async () => {
    await p.batchEl('fs-page').fire('click');
    await settle();
    return p.batchEl('fs-status').textContent;
  };
  return { p, press };
}

test('a citation with no link is named and kept in the tree\'s words; other members\' trees are only counted', async () => {
  const { p, press } = await addFsDescriptions([
    { titles: [{ value: 'Hartley family Bible' }], citations: [{ value: 'In the hands of Margaret Cole,\n Fairview' }] },
    { citations: [{ value: 'Personal knowledge of Ethel Hartley' }] },
    { titles: [{ value: 'Ancestry Family Trees' }], citations: [{ value: 'Online publication' }] },
    { titles: [{ value: 'Public Member Trees' }] },
    { about: 'https://example.org/hartleys', titles: [{ value: 'county history' }] },
    {},
  ], {});
  const said = await press();
  assert.strictEqual(said, 'Ethel Hartley has no FamilySearch records to queue (links to example.org, 2 citations to check, ' +
    '2 family tree citations with nothing to capture, 1 source with no details). 1 link the batch cannot save and 2 citations ' +
    'to check are kept in ' + LEADS + '. To check: “Hartley family Bible”, “Personal knowledge of Ethel Hartley”.');
  const cited = { person: 'Ethel Hartley', personPage: FS_TREE_CALVIN, link: '', why: 'the tree gives no link for it', day: today() };
  const want = [Object.assign({}, cited, { title: 'Hartley family Bible', citation: 'In the hands of Margaret Cole, Fairview' }),
    Object.assign({}, cited, { title: '', citation: 'Personal knowledge of Ethel Hartley' })];
  assert.deepStrictEqual((await leadsFile(p)).links.filter((x) => !x.link), want);
  await press();
  assert.strictEqual((await leadsFile(p)).count, 3, 'read again, nothing is listed twice');
  await p.worker.deliver({ type: 'fha-batch-leads', remove: want[0] });
  assert.match(await press(), /and 1 citation to check are kept in .* To check: “Personal knowledge of Ethel Hartley”\.$/);
  assert.strictEqual((await leadsFile(p)).count, 2, 'one taken off stays off');
  assert.deepStrictEqual(p.listCalls.filter((c) => c.action === 'checkUrl').map((c) => c.url),
    [1, 2, 3].map(() => 'https://example.org/hartleys'), 'the archive is asked about addresses only');
});

test('only other members\' trees: counted, and no list is written', async () => {
  const { p, press } = await addFsDescriptions([1, 2, 3, 4].map(() => ({ titles: [{ value: 'Ancestry Family Trees' }] })));
  assert.strictEqual(await press(), 'Ethel Hartley has no FamilySearch records to queue (4 family tree citations with nothing to capture).');
  assert.strictEqual(await leadsFile(p), null);
});

test('a long run of citations is cut short in the message and whole in the list, with no sign-in in it', async () => {
  const { p, press } = await addFsDescriptions([1, 2, 3, 4, 5, 6, 7].map((n) => ({ titles: [{ value: 'Fairview church book ' + n }],
    citations: [{ value: 'seen at https://example.org/b?sessionid=AB12CD34EF56GH78IJ&page=' + n }] })));
  assert.ok((await press()).endsWith('“Fairview church book 5” and 2 more.'));
  const file = await leadsFile(p);
  assert.strictEqual(file.count, 7);
  assert.strictEqual(file.links[6].citation, 'seen at https://example.org/b?page=7');
  assert.doesNotMatch(JSON.stringify(p.storage.treeLeads), /AB12CD34/);
});

test('a run with nothing left over says nothing of a list and writes none', async () => {
  const p = await openFilm(filmLedger([DEED]), []);
  quick(p);
  await start(p, 'fs');
  assert.match(p.batchEl('fs-status').textContent, /^Finished\./);
  assert.doesNotMatch(p.batchEl('fs-status').textContent, /tree-leads/);
  assert.strictEqual(await leadsFile(p), null);
});

test('a kept link saved by hand with Capture leaves the list', async () => {
  const page = 'https://example.org/hartleys';
  const p = await openPanel({ url: page, storage: Object.assign({}, ON, { treeLeads: { listed: 1, links: [
    { person: 'Calvin Hartley', personPage: TREE_FACTS, link: page, title: 'county history', why: 'x', day: '2026-11-01' }] } }),
  respond: (msg) => (msg.action === 'prefill' ? { ok: true, prefill: { url: page, title: 'county history', people: [] } }
    : msg.action === 'pagehtml' ? { ok: true, html: '<html></html>' } : { ok: false, error: 'unexpected' }) });
  p.$('cb-pagecopy').checked = false;
  p.doc.radios.forEach((r) => { r.checked = r.value === 'none'; });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.deepStrictEqual([p.storage.treeLeads.links, p.storage.treeLeads.listed], [[], 0]);
  assert.deepStrictEqual((await leadsFile(p)).links, []);
});

test('the end line counts only what this run could not save, and an old list is not mentioned again', async () => {
  const L = filmLedger([DEED, TAX]);
  Object.assign(L.items['fsimg:' + TAX], { state: 'failed', lastError: 'gone' });
  const old = { person: 'Calvin Hartley', personPage: TREE_FACTS, link: 'https://example.org/hartleys', title: 'county history',
    why: 'x', day: '2026-11-01' };
  const p = await openFilm(L, [], {}, { storage: Object.assign({}, ON, { fsBatchLedger: L, treeLeads: { links: [old], listed: 1 } }) });
  quick(p);
  await start(p, 'fs');
  assert.match(p.batchEl('fs-status').textContent, /^Finished\. 1 done/);
  assert.doesNotMatch(p.batchEl('fs-status').textContent, /tree-leads/);
  assert.strictEqual((await leadsFile(p)).count, 2, 'the file itself is still kept up to date');
});

test('an archive helper that never answers holds up neither the queue nor the list', async () => {
  for (const silent of ['ping', 'checkUrl']) {
    const p = await openPanel({ url: TREE_FACTS, storage: ON, respond: ancestryTree(TREE_HTML), host: {} });
    p.window.FHA.captureBatch.PACING.archiveLookMs = 600;
    p.host.silent = silent;
    const pressed = p.batchEl('anc-page').fire('click');
    await until(() => p.storage.ancBatchLedger, 'the queue');
    await until(() => /1 new to the queue/.test(p.batchEl('anc-status').textContent), 'the queue line');
    assert.doesNotMatch(p.batchEl('anc-status').textContent, /tree-leads/, 'said before the archive was asked');
    await pressed;
    await settle();
    assert.ok(p.batchEl('anc-status').textContent.endsWith(' ' + ONE_KEPT), p.batchEl('anc-status').textContent);
    assert.strictEqual((await leadsFile(p)).count, 1);
  }
});

test('a list file the browser refuses is not said to be kept: it is said once, and written at the next change', async () => {
  const p = await openPanel({ url: TREE_FACTS, storage: ON, respond: ancestryTree(TREE_HTML) });
  const press = async () => {
    await p.batchEl('anc-page').fire('click');
    await settle();
    return p.batchEl('anc-status').textContent;
  };
  p.setDownloadFault((name) => (name === LEADS ? 'Invalid filename' : null));
  const said = await press();
  assert.match(said, /could not be written to your download folder: Invalid filename\. .*“Open the list of records still to save”/);
  assert.doesNotMatch(said, /kept in/);
  assert.strictEqual(p.storage.treeLeads.links.length, 1, 'the link itself is kept');
  assert.doesNotMatch(await press(), /could not be written|kept in/, 'said once');
  assert.strictEqual(p.storage.treeLeads.listed, -1, 'the file is owed a write, whatever the count');
  p.setDownloadFault(null);
  assert.ok((await press()).endsWith(' ' + ONE_KEPT));
  assert.deepStrictEqual([(await leadsFile(p)).count, p.storage.treeLeads.listed], [1, 1]);
});

test('the archive is not asked about an address whose end says which page it is', async () => {
  const p = await openPanel({ url: TREE_FACTS, storage: ON, host: { held: ['https://example.org/book#page/44'] },
    respond: ancestryTree(linkPage([['https://example.org/book#page/44', 'deed book, p. 44']])) });
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.deepStrictEqual(p.listCalls.filter((c) => c.action === 'checkUrl'), []);
  assert.strictEqual((await leadsFile(p)).count, 1);
});

test('a picture link and a text link to one page are one entry, with the text as its title', async () => {
  const p = await openPanel({ url: TREE_FACTS, storage: ON,
    respond: ancestryTree(linkPage([['https://example.org/hartleys', ''], ['https://example.org/hartleys', 'county history']])) });
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.deepStrictEqual((await leadsFile(p)).links.map((x) => x.title), ['county history']);
});

test('the list keeps the name it was started under, and an entry taken off does not come back', async () => {
  const lead = { person: 'Calvin Hartley', personPage: TREE_FACTS, link: 'https://example.org/hartleys', title: 'county history' };
  const p = await openPanel({ url: TREE_FACTS, respond: ancestryTree(TREE_HTML), storage: Object.assign({}, ON,
    { treeLeads: { links: [Object.assign({ why: 'x', day: '2026-11-01' }, lead)], listed: 1, file: '_tree-leads-2026-11-01.json' } }) });
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.match(p.batchEl('anc-status').textContent, /kept in fha-inbox\/_tree-leads-2026-11-01\.json\.$/);
  await p.worker.deliver({ type: 'fha-batch-leads', remove: lead });
  assert.deepStrictEqual(p.storage.treeLeads.links, []);
  await p.batchEl('anc-page').fire('click');
  await settle();
  assert.deepStrictEqual(p.storage.treeLeads.links, []);
  assert.doesNotMatch(p.batchEl('anc-status').textContent, /tree-leads/);
  const file = p.downloads.filter((x) => /_tree-leads/.test(x.filename)).pop();
  assert.strictEqual(file.filename, 'fha-inbox/_tree-leads-2026-11-01.json');
  assert.deepStrictEqual(JSON.parse(await (await fetch(file.url)).text()).links, []);
});

test('the FamilySearch button queues the gravestone, Ancestry record and clipping too, each with the person', async () => {
  const sources = { sourceDescriptions: [
    { about: 'https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN1', titles: [{ value: 'Calvin Hartley, 1880 census' }] },
    { about: MEM_PAGE, titles: [{ value: 'Grave' }] },
    { about: CALVIN, titles: [{ value: '1880 census' }] },
    { about: ETHEL, titles: [{ value: 'Death index' }] },
    { about: FOUND, titles: [{ value: 'Hartley barn raising' }] },
    { about: 'https://example.org/hartleys' },
  ] };
  const fetch = async (url) => ({ ok: true, status: 200, text: async () => JSON.stringify(url.endsWith('/sources')
    ? sources : { persons: [{ display: { name: 'Calvin Hartley' } }] }) });
  const FS_TREE = 'https://www.familysearch.org/tree/person/details/KWHR-T01';
  const p = await openPanel({ url: FS_TREE, storage: ON, respond: (msg, tab) => (msg.action === 'familysearchPersonSources'
    ? BS.batchFsPersonSources(tab.url, { fetch, base: tab.url, token: TOKEN }) : { ok: false, error: 'unexpected' }) });
  await p.batchEl('fs-page').fire('click');
  await settle();
  assert.deepStrictEqual(p.storage.fsBatchLedger.order, ['HRT1-CEN1']);
  const { fagBatchLedger: F, ancBatchLedger: A, npBatchLedger: N } = p.storage;
  assert.deepStrictEqual(F.order, ['900000001']);
  assert.deepStrictEqual(A.order, ['90001:1000001', '90002:2000001']);
  assert.deepStrictEqual(N.order, ['303']);
  for (const it of [F.items['900000001'], A.items['90001:1000001'], N.items['303']]) {
    assert.deepStrictEqual([it.persons, it.foundFor], [['Calvin Hartley'], ['Calvin Hartley']]);
  }
  const said = p.batchEl('fs-status').textContent;
  assert.match(said, /2 Ancestry records found, 2 new to the Ancestry queue \(press Start there to download them\)\./);
  assert.match(said, /1 Find a Grave memorial found, 1 new to the Find a Grave queue \(press Start there to download it\)\./);
  assert.match(said, /1 Newspapers\.com clipping found, 1 new to the Newspapers\.com queue \(press Start there to download it\)\./);
  assert.match(said, /\(also links to example\.org, not queued\)/);
  assert.doesNotMatch(said, /links to (findagrave|ancestry|newspapers)/);
});

// ── FamilySearch film images: a deed or tax list with no index entry ────────

const filmArk = (id) => 'https://www.familysearch.org/ark:/61903/3:1:' + id;
const DEED = '3QS7-L9ZZ-ZZZ1';
const TAX = '3QS7-L9ZZ-ZZZ2';
const FS_TREE_CALVIN = 'https://www.familysearch.org/tree/person/details/KWHR-T01';
const FILM_ANSWERS = {
  'image-data': { dgsNum: '008000011' },
  'film-data': { dgsNum: '008000011', images: [filmArk(DEED) + '/image.xml', filmArk(TAX) + '/image.xml'],
    catalogs: [{ path: '/search/catalog/100001', data: { title: 'Deeds, 1865-1880',
      film_note: [{ digital_film_no: '8000011', filmno: '27833', text: 'Deeds, v. 1' }] } }] },
};
for (const id of [DEED, TAX]) {
  FIX.images[id] = JSON.parse(JSON.stringify(FIX.images['HRT1-IMG1']).replace(/HRT1-IMG1/g, id));
}

// FamilySearch with film images, as content.js composes the lib on one: every
// request is recorded in `calls`. `sendsOn`: { address asked for: address shown }.
function filmSite(calls, { over, sendsOn } = {}) {
  const base = familysearchSite(calls, (url) => {
    const o = over && over(url);
    if (o) return o;
    const film = /\/search\/filmdatainfo\/(image-data|film-data)$/.exec(url);
    return film ? { ok: true, status: 200, text: async () => JSON.stringify(FILM_ANSWERS[film[1]]) } : null;
  });
  const ask = (url, init) => base.fetch(url, init);
  let cache = null; // the description content.js keeps between the check and the fetch
  return async (msg, tab) => {
    if (sendsOn && sendsOn[tab.url]) tab.url = sendsOn[tab.url];
    const page = fsr.fsParseImagePage(tab.url);
    if (!page) return base(msg, tab);
    const deps = { fetch: ask, base: tab.url, token: TOKEN,
      toBase64: async (b) => Buffer.from(await b.arrayBuffer()).toString('base64') };
    switch (msg.action) {
      case 'prefill':
        return { ok: true, prefill: { url: tab.url, title: 'Deeds, 1865-1880', people: [], recipeHint: 'familysearch',
          familysearchRecord: false, familysearchImagePage: true, familysearchImageViewer: true,
          familysearchImageId: page.imageId } };
      case 'familysearchImageCheck':
        cache = await fsr.fsImageDescription(page.imageId, deps);
        return Object.assign({ record: false, filmImage: true }, await fsr.fsImageCheck(page.imageId, deps, cache));
      case 'familysearchImageInfo': {
        const film = await fsr.fsFilmData(page.imageId, deps);
        const info = fsr.fsImageInfoFrom(page.imageId, film, {});
        return { ok: true, info, title: fsr.fsImageTitle(info), citation: fsr.fsImageCitation(info, msg.accessed),
          warning: film.error ? 'the film and image number were not saved: ' + film.error : null, slowDown: film.slowDown };
      }
      case 'familysearchImage': return fsr.fsImage(msg.imageId, deps, cache);
      default: return base(msg, tab);
    }
  };
}
function filmLedger(ids, L) {
  L = L || fsLedger([]);
  require('../src/lib/capture-batch.js').addRecords('familysearch', L, ids.map((imageId) => ({ imageId,
    persons: ['Calvin Hartley'], foundFor: ['Calvin Hartley'] })), 'page: Calvin Hartley');
  return L;
}
const openFilm = (L, calls, opts, more) => openPanel(Object.assign({ url: ark('HRT1-CEN2'), respond: filmSite(calls, opts),
  storage: Object.assign({}, ON, { fsBatchLedger: L }) }, more));

test('a queued deed image is saved as Capture by hand saves it, for its person, with the same requests and no more', async () => {
  const handCalls = [];
  const hand = await openPanel({ url: filmArk(DEED), respond: filmSite(handCalls) });
  await hand.capture();
  assert.strictEqual(hand.written.length, 1, hand.result());
  const calls = [];
  const p = await openFilm(filmLedger([DEED]), calls);
  quick(p);
  calls.length = 0;
  assert.deepStrictEqual(p.navigations, [], 'nothing is opened before Start');
  await start(p, 'fs');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [filmArk(DEED)]);
  assert.strictEqual(p.written.length, 1, p.batchEl('fs-status').textContent);
  const [want, got] = [await snapshot(hand.written[0]), await snapshot(p.written[0])];
  assert.deepStrictEqual(got.captureJson.people, ['Calvin Hartley']);
  delete got.captureJson.people;
  delete want.captureJson.people;
  assert.deepStrictEqual(got, want);
  assert.deepStrictEqual(calls, handCalls);
  assert.strictEqual(got.captureJson.title, 'Deeds, 1865-1880, image 1');
  assert.ok(p.files(p.written[0]).includes('record.jpg'));
  const it = p.storage.fsBatchLedger.items['fsimg:' + DEED];
  assert.deepStrictEqual([it.state, it.bundle], ['done', p.written[0].bundleName]);
});

test('a deed image the archive holds is marked done without opening it; the next one is still saved', async () => {
  const calls = [];
  const p = await openFilm(filmLedger([DEED, TAX]), calls, {},
    { seenIt: { ['fsimg:' + DEED]: { state: 'filed', sid: 'S-0a1b2c3d4e' } } });
  quick(p);
  calls.length = 0;
  await start(p, 'fs');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [filmArk(TAX)]);
  assert.ok(!calls.some((c) => c.url.includes(DEED)), 'the held image was asked for');
  const L = p.storage.fsBatchLedger;
  assert.strictEqual(L.items['fsimg:' + DEED].bundle, '(already in the archive, source S-0a1b2c3d4e)');
  assert.strictEqual(L.items['fsimg:' + TAX].state, 'done');
});

test('a film image is paced as a record is: the same gap after it, counted toward the same breaks', async () => {
  const gap = 60 * 1000;
  for (const [L, first] of [[fsLedger(['HRT1-CEN1', 'HRT1-DTH1']), ark('HRT1-CEN1')],
    [filmLedger([DEED, TAX]), filmArk(DEED)]]) {
    const calls = [];
    const p = await openFilm(L, calls);
    const P = quick(p);
    P.set('betweenMs', [gap, gap]);
    const t0 = Date.now();
    const run = p.batchEl('fs-start').fire('click');
    await until(() => /^Pausing before the next one/.test(p.batchEl('fs-status').textContent), 'the gap');
    const asked = calls.length;
    await settle();
    assert.deepStrictEqual(p.navigations.map((n) => n.url), [first], 'the next was opened inside the gap');
    assert.strictEqual(calls.length, asked, 'FamilySearch was asked something inside the gap');
    const pc = p.storage.fsBatchLedger.pacing;
    assert.deepStrictEqual([pc.resumeReason, pc.sinceShort], ['between', 1]);
    assert.ok(pc.resumeAt >= t0 + gap);
    await p.batchEl('fs-pause').fire('click');
    await run;
  }
});

test('a "slow down" on a film image stops the run and takes the long break; the image is tried again later', async () => {
  const calls = [];
  const p = await openFilm(filmLedger([DEED, TAX]), calls, { over: (u) => (/dist\.jpg$/.test(u) ? 429 : null) });
  quick(p);
  await start(p, 'fs');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [filmArk(DEED)]);
  const L = p.storage.fsBatchLedger;
  assert.strictEqual(L.items['fsimg:' + TAX].state, 'queued');
  assert.strictEqual(L.items['fsimg:' + DEED].state, 'queued');
  assert.strictEqual(p.written.length, 0, 'the link alone was saved');
  assert.ok(L.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
});

test('a "slow down" on a film image\'s film details: nothing more is asked, and the image stays queued', async () => {
  for (const [part, status] of [['image-data', 429], ['film-data', 429], ['film-data', 503]]) {
    const calls = [];
    const p = await openFilm(filmLedger([DEED, TAX]), calls, { over: (u) => (u.endsWith('/filmdatainfo/' + part) ? status : null) });
    quick(p);
    calls.length = 0;
    await start(p, 'fs');
    assert.match(calls[calls.length - 1].url, new RegExp('/filmdatainfo/' + part + '$'), 'FamilySearch was asked again after it said slow down');
    assert.deepStrictEqual(p.navigations.map((n) => n.url), [filmArk(DEED)]);
    assert.strictEqual(p.written.length, 0);
    const L = p.storage.fsBatchLedger;
    assert.deepStrictEqual(L.order.map((k) => L.items[k].state), ['queued', 'queued']);
    assert.ok(L.pacing.resumeAt > Date.now() + 25 * 60 * 1000);
    assert.match(p.batchEl('fs-status').textContent, /^Stopped: FamilySearch asked us to slow down/);
  }
});

const RESTRICTED_WORDS = 'restricted to a FamilySearch center; it can be saved from a computer there';
test('a film image whose picture cannot be saved is set aside with the reason, never counted as saved', async () => {
  const small = { ok: true, status: 200, blob: async () => new Blob([Buffer.alloc(1024)], { type: 'image/jpeg' }) };
  const isDeed = (u) => u.includes(DEED) && /dist\.jpg$/.test(u);
  const noLink = { ok: true, status: 200, text: async () => '{}' };
  for (const [over, why] of [
    [(u) => (isDeed(u) ? 403 : null), RESTRICTED_WORDS],
    [(u) => (u.endsWith('/ark:/61903/3:1:' + DEED) ? noLink : null), RESTRICTED_WORDS],
    [(u) => (isDeed(u) ? 404 : null), 'FamilySearch has no image at this address (HTTP 404)'],
    [(u) => (isDeed(u) ? small : null), 'the image came back too small to be the full record (1 KB)'],
  ]) {
    const p = await openFilm(filmLedger([DEED, TAX]), [], { over });
    quick(p);
    await start(p, 'fs');
    const L = p.storage.fsBatchLedger;
    assert.deepStrictEqual([L.items['fsimg:' + DEED].state, L.items['fsimg:' + DEED].lastError], ['failed', why]);
    assert.strictEqual(L.items['fsimg:' + TAX].state, 'done', 'the run goes on');
    assert.strictEqual(p.written.length, 1);
    assert.match(p.batchEl('fs-status').textContent, /1 done, 0 to go, 1 set aside/);
    const again = await addFsSources([filmArk(DEED)], JSON.parse(JSON.stringify(L)));
    assert.strictEqual(again.said, NO_FS_RECORDS + '1 FamilySearch film image found, set aside in the FamilySearch queue.');
  }
});

test('FamilySearch in trouble or out of reach at a film image\'s picture stops the run with the image still queued', async () => {
  for (const status of [500, 401]) {
    const p = await openFilm(filmLedger([DEED, TAX]), [], { over: (u) => (/dist\.jpg$/.test(u) ? status : null) });
    quick(p);
    await start(p, 'fs');
    assert.deepStrictEqual(p.navigations.map((n) => n.url), [filmArk(DEED)]);
    assert.strictEqual(p.written.length, 0);
    assert.strictEqual(p.storage.fsBatchLedger.items['fsimg:' + DEED].state, 'queued');
  }
});

test('a film image whose picture breaks off every time never holds up the queue: 3 tries, then set aside', async () => {
  const broken = { ok: true, status: 200, blob: async () => { throw new TypeError('network error'); } };
  const p = await openFilm(filmLedger([DEED, TAX]), [], { over: (u) => (u.includes(DEED) && /dist\.jpg$/.test(u) ? broken : null) });
  quick(p);
  await start(p, 'fs');
  const L = p.storage.fsBatchLedger;
  assert.strictEqual(L.items['fsimg:' + TAX].state, 'done', p.batchEl('fs-status').textContent);
  assert.strictEqual(p.navigations.filter((n) => n.url === filmArk(DEED)).length, 3);
  assert.strictEqual(p.written.length, 1);
  const it = L.items['fsimg:' + DEED];
  assert.deepStrictEqual([it.state, it.lastError], ['failed', 'the picture did not finish downloading from FamilySearch']);
});

test('a film image saved by hand without its picture, however often, is still downloaded by the next Start', async () => {
  for (const how of ['screen capture', 'the site in trouble']) {
    let trouble = how !== 'screen capture';
    const p = await openPanel({ url: filmArk(DEED), storage: Object.assign({}, ON),
      respond: filmSite([], { over: (u) => (trouble && /dist\.jpg$/.test(u) ? 500 : null) }) });
    for (let i = 0; i < 4; i++) {
      if (how === 'screen capture') {
        const shot = Object.assign(new Blob(['shot'], { type: 'image/png' }), { name: 'shot.png' });
        p.$('dropzone').listeners.drop[0]({ preventDefault() {}, dataTransfer: { files: [shot] } });
        p.$('f-provisional').checked = true;
      }
      await p.capture();
      await settle();
      const last = p.written[p.written.length - 1];
      const data = JSON.parse(await last.assets.find((f) => f.filename === 'record-data.json').blob.text());
      assert.strictEqual(data.image.imageSaved, false);
      assert.strictEqual(p.storage.fsBatchLedger.items['fsimg:' + DEED].state, 'partial', how + ', capture ' + (i + 1));
    }
    assert.strictEqual(p.written.length, 4, p.result());
    trouble = false;
    quick(p);
    await start(p, 'fs');
    assert.strictEqual(p.written.length, 5, p.batchEl('fs-status').textContent);
    assert.ok(p.files(p.written[4]).includes('record.jpg'));
    assert.strictEqual(p.storage.fsBatchLedger.items['fsimg:' + DEED].state, 'done');
  }
});

test('a film image saved without its film details says so in the queue', async () => {
  const p = await openFilm(filmLedger([DEED]), [], { over: (u) => (/film-data$/.test(u) ? 500 : null) });
  quick(p);
  await start(p, 'fs');
  const it = p.storage.fsBatchLedger.items['fsimg:' + DEED];
  assert.strictEqual(it.state, 'done');
  assert.match(it.note, /the film and image number were not saved/);
});

test('an image address FamilySearch sends on to another image or to a record saves nothing and is set aside', async () => {
  const p = await openFilm(filmLedger([DEED, TAX]), [], { sendsOn: {
    [filmArk(DEED)]: filmArk(TAX) + '?i=1',
    [filmArk(TAX)]: filmArk(TAX) + '?personArk=%2Fark%3A%2F61903%2F1%3A1%3AHRT1-CEN1',
  } });
  quick(p);
  await start(p, 'fs');
  const L = p.storage.fsBatchLedger;
  assert.strictEqual(p.written.length, 0);
  assert.deepStrictEqual(L.order.map((k) => L.items[k].state), ['failed', 'failed']);
  assert.match(L.items['fsimg:' + DEED].lastError, /not the one queued/);
  assert.match(L.items['fsimg:' + TAX].lastError, /not a film image page/);
});

// The FamilySearch button on a tree person whose sources are these.
async function addFsSources(abouts, L) {
  const fetch = async (url) => ({ ok: true, status: 200, text: async () => JSON.stringify(url.endsWith('/sources')
    ? { sourceDescriptions: abouts.map((about) => ({ about, titles: [{ value: 'Fairview deed book' }] })) }
    : { persons: [{ display: { name: 'Ethel Hartley' } }] }) });
  const p = await openPanel({ url: FS_TREE_CALVIN, storage: Object.assign({}, ON, L ? { fsBatchLedger: L } : {}),
    respond: (msg, tab) => (msg.action === 'familysearchPersonSources'
      ? BS.batchFsPersonSources(tab.url, { fetch, base: tab.url, token: TOKEN }) : { ok: false, error: 'unexpected' }) });
  await p.batchEl('fs-page').fire('click');
  await settle();
  assert.deepStrictEqual(p.navigations, [], 'nothing is opened until Start');
  return { said: p.batchEl('fs-status').textContent, L: p.storage.fsBatchLedger };
}
const NO_FS_RECORDS = 'Ethel Hartley has no FamilySearch records to queue. ';

test('the FamilySearch button queues a person\'s film images with their name, and says how many are new', async () => {
  const one = await addFsSources([filmArk(DEED)]);
  assert.strictEqual(one.said, NO_FS_RECORDS + '1 FamilySearch film image found, 1 new to the FamilySearch queue ' +
    '(press Start to download it).');
  const it = one.L.items['fsimg:' + DEED];
  assert.deepStrictEqual([it.title, it.persons, it.foundFor], ['Fairview deed book', ['Ethel Hartley'], ['Ethel Hartley']]);
  const both = await addFsSources([ark('HRT1-CEN1'), filmArk(DEED), filmArk(TAX)]);
  assert.deepStrictEqual(both.L.order.slice().sort(), ['HRT1-CEN1', 'fsimg:' + DEED, 'fsimg:' + TAX]);
  assert.strictEqual(both.said, 'Ethel Hartley: 1 found, 1 new to the queue. 0 done, 3 to go. Press Start to download ' +
    'them. 2 FamilySearch film images found, 2 new to the FamilySearch queue (press Start to download them).');
});

test('film images already saved or already queued are said to be, never offered for Start', async () => {
  const L = filmLedger([DEED, TAX]);
  const queued = await addFsSources([filmArk(DEED), filmArk(TAX)], JSON.parse(JSON.stringify(L)));
  assert.strictEqual(queued.said, NO_FS_RECORDS + '2 FamilySearch film images found, all already in the FamilySearch queue.');
  assert.deepStrictEqual(queued.L.items['fsimg:' + DEED].foundFor, ['Calvin Hartley', 'Ethel Hartley']);
  L.items['fsimg:' + DEED].state = 'done';
  const saved = await addFsSources([filmArk(DEED)], JSON.parse(JSON.stringify(L)));
  assert.strictEqual(saved.said, NO_FS_RECORDS + '1 FamilySearch film image found, already saved. 1 record was saved ' +
    'before this page named a person for it, so that name is not ticked on it.');
  const mixed = await addFsSources([filmArk(DEED), filmArk(TAX)], L);
  assert.match(mixed.said, /2 FamilySearch film images found: 1 already saved, 1 already in the FamilySearch queue\./);
});

// ── Find a Grave Index entries: the memorial is saved, not the entry ────────

const ANC_IDX = 'https://www.ancestry.com/search/collections/60525/records/4321';
const FS_IDX = 'https://www.familysearch.org/ark:/61903/1:1:ABCD-123';
const MEM_URL = 'https://www.findagrave.com/memorial/900000001/calvin-george-hartley';
function indexEntrySite() {
  const base = ancestrySite();
  return (msg, tab) => {
    if (tab.url === ANC_IDX && msg.action === 'prefill') {
      return { ok: true, prefill: { url: tab.url, title: 'Calvin Hartley', people: [], recipeHint: 'ancestry',
        ancestryRecord: true, indexedMemorial: { memorialId: '900000001', url: MEM_URL } } };
    }
    if (tab.url === FS_IDX) {
      if (msg.action === 'prefill') {
        return { ok: true, prefill: { url: tab.url, title: 'Calvin Hartley', people: [], recipeHint: 'familysearch',
          familysearchRecord: true } };
      }
      if (msg.action === 'familysearchImageCheck') {
        return { ok: true, record: true, fsId: 'ABCD-123', memorialId: '900000001', imageId: null, available: false,
          reason: 'this record has no image' };
      }
    }
    return base(msg, tab);
  };
}
const idxLedger = () => {
  const L = ancLedger([ANC_IDX]);
  L.items['60525:4321'].persons = ['Calvin Hartley'];
  return L;
};

test('an Ancestry Find a Grave Index entry sends its memorial to the Find a Grave batch; the entry is never saved', async () => {
  const p = await openPanel({ url: CALVIN, respond: indexEntrySite(),
    storage: Object.assign({}, ON, { ancBatchLedger: idxLedger() }) });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [ANC_IDX]);
  assert.strictEqual(p.written.length, 0, 'the index entry was saved');
  assert.deepStrictEqual([p.storage.ancBatchLedger.items['60525:4321'].state, p.storage.ancBatchLedger.items['60525:4321'].bundle],
    ['done', '(sent to the Find a Grave batch)']);
  const F = p.storage.fagBatchLedger;
  assert.deepStrictEqual(F.order, ['900000001']);
  assert.deepStrictEqual([F.items['900000001'].url, F.items['900000001'].persons, F.items['900000001'].from],
    [MEM_URL, ['Calvin Hartley'], 'index: Calvin Hartley']);
  assert.deepStrictEqual(F.items['900000001'].foundFor, ['Calvin Hartley']);
});

test('an index entry whose memorial the archive holds with its photos is done; one held without them still goes on', async () => {
  const full = await openPanel({ url: CALVIN, respond: indexEntrySite(),
    seenIt: { 'fag:900000001': { state: 'filed', sid: 'S-0a1b2c3d4e' } },
    storage: Object.assign({}, ON, { ancBatchLedger: idxLedger() }) });
  quick(full);
  await start(full, 'anc');
  assert.strictEqual(full.storage.ancBatchLedger.items['60525:4321'].bundle,
    '(already in the archive, source S-0a1b2c3d4e, as Find a Grave memorial 900000001)');
  assert.ok(!full.storage.fagBatchLedger || !full.storage.fagBatchLedger.order.length);
  const bare = await openPanel({ url: CALVIN, respond: indexEntrySite(),
    seenIt: { 'fagidx:900000001': { state: 'filed', sid: 'S-0a1b2c3d4e' } },
    storage: Object.assign({}, ON, { ancBatchLedger: idxLedger() }) });
  quick(bare);
  await start(bare, 'anc');
  assert.deepStrictEqual(bare.storage.fagBatchLedger.order, ['900000001']);
});

test('a FamilySearch Find a Grave Index entry sends its memorial to the Find a Grave batch', async () => {
  const L = { version: 1, created: '2026-11-01T00:00:00.000Z', items: {}, order: [], pacing: null, log: [] };
  L.items['ABCD-123'] = { key: 'ABCD-123', fsId: 'ABCD-123', url: FS_IDX, persons: ['Calvin Hartley'], title: '',
    state: 'queued', tries: 0 };
  L.order.push('ABCD-123');
  const p = await openPanel({ url: FS_IDX, respond: indexEntrySite(), storage: Object.assign({}, ON, { fsBatchLedger: L }) });
  quick(p);
  await start(p, 'fs');
  assert.strictEqual(p.written.length, 0, p.batchEl('fs-status').textContent);
  assert.strictEqual(p.storage.fsBatchLedger.items['ABCD-123'].bundle, '(sent to the Find a Grave batch)');
  assert.deepStrictEqual(p.storage.fagBatchLedger.order, ['900000001']);
});

// The site sending the tab on to another index entry (a renumbered record):
// the shortcut acts only for the entry queued, so the other entry's memorial
// is never queued for her person, and the entry is never marked done unsaved.
const HARRIET_IDX = 'https://www.ancestry.com/search/collections/60525/records/4322';
const MEM_HARRIET = 'https://www.findagrave.com/memorial/900000002/harriet-frances-hartley';
function sentOnSite(from, to, prefill) {
  const base = indexEntrySite();
  return (msg, tab) => {
    if (tab.url === from) tab.url = to;
    if (tab.url === to && prefill[msg.action]) return prefill[msg.action](tab);
    return base(msg, tab);
  };
}

test('F2: an Ancestry index entry the site sends on to another entry is not marked done, and the other memorial is not queued', async () => {
  const respond = sentOnSite(ANC_IDX, HARRIET_IDX, { prefill: (tab) => ({ ok: true, prefill: { url: tab.url,
    title: 'Harriet Hartley', people: [], recipeHint: 'ancestry', ancestryRecord: true,
    indexedMemorial: { memorialId: '900000002', url: MEM_HARRIET } } }) });
  const p = await openPanel({ url: CALVIN, respond, storage: Object.assign({}, ON, { ancBatchLedger: idxLedger() }) });
  quick(p);
  await start(p, 'anc');
  const it = p.storage.ancBatchLedger.items['60525:4321'];
  assert.notStrictEqual(it.state, 'done', 'the queued entry was marked done though never saved');
  assert.ok(!p.storage.fagBatchLedger || !p.storage.fagBatchLedger.order.length, 'the other entry\'s memorial was queued');
});

test('F2: a FamilySearch index entry the site sends on to another record is not marked done, and its memorial is not queued', async () => {
  const OTHER = 'https://www.familysearch.org/ark:/61903/1:1:WXYZ-999';
  const respond = sentOnSite(FS_IDX, OTHER, {
    prefill: (tab) => ({ ok: true, prefill: { url: tab.url, title: 'Harriet Hartley', people: [], recipeHint: 'familysearch',
      familysearchRecord: true } }),
    familysearchImageCheck: () => ({ ok: true, record: true, fsId: 'WXYZ-999', memorialId: '900000002', imageId: null,
      available: false, reason: 'this record has no image' }),
  });
  const L = { version: 1, created: '2026-11-01T00:00:00.000Z', items: {}, order: [], pacing: null, log: [] };
  L.items['ABCD-123'] = { key: 'ABCD-123', fsId: 'ABCD-123', url: FS_IDX, persons: ['Calvin Hartley'], title: '',
    state: 'queued', tries: 0 };
  L.order.push('ABCD-123');
  const p = await openPanel({ url: FS_IDX, respond, storage: Object.assign({}, ON, { fsBatchLedger: L }) });
  quick(p);
  await start(p, 'fs');
  const it = p.storage.fsBatchLedger.items['ABCD-123'];
  assert.notStrictEqual(it.state, 'done', 'the queued entry was marked done though never saved');
  assert.ok(!p.storage.fagBatchLedger || !p.storage.fagBatchLedger.order.length, 'the other record\'s memorial was queued');
});

test('F2: an index entry shown at its other Ancestry address (/discoveryui-content/view) still sends its memorial on', async () => {
  const VIEW = 'https://www.ancestry.com/discoveryui-content/view/4321:60525';
  const respond = sentOnSite(ANC_IDX, VIEW, { prefill: (tab) => ({ ok: true, prefill: { url: tab.url,
    title: 'Calvin Hartley', people: [], recipeHint: 'ancestry', ancestryRecord: true,
    indexedMemorial: { memorialId: '900000001', url: MEM_URL } } }) });
  const p = await openPanel({ url: CALVIN, respond, storage: Object.assign({}, ON, { ancBatchLedger: idxLedger() }) });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.storage.ancBatchLedger.items['60525:4321'].bundle, '(sent to the Find a Grave batch)');
  assert.deepStrictEqual(p.storage.fagBatchLedger.order, ['900000001']);
});

// F1: a memorial queued both through an index entry and by another button
// (the memorials a spouse's page links) ticks only the index entry's person,
// whichever queueing came first.
test('F1: an index entry\'s memorial that a spouse\'s page also links ticks only the entry\'s person', async () => {
  const CBL = require('../src/lib/capture-batch.js');
  const L = { version: 1, items: {}, order: [], log: [] };
  CBL.addRecords('findagrave', L, [{ memorialId: '900000001', slug: 'calvin-george-hartley', persons: ['Calvin Hartley'],
    foundFor: ['Calvin Hartley'] }], 'index: Calvin Hartley');
  CBL.addRecords('findagrave', L, [{ memorialId: '900000001', slug: 'calvin-george-hartley',
    persons: ['Ethel Mae Hartley'] }], 'page: Ethel Mae Hartley');
  const p = await openPanel({ url: FAG_CALVIN, respond: fagSite(), fetch: PHOTO_OK,
    storage: Object.assign({}, ON, { fagBatchLedger: L }) });
  quick(p);
  await start(p, 'fag');
  assert.strictEqual(p.written.length, 1, p.batchEl('fag-status').textContent);
  assert.deepStrictEqual(p.capJson(p.written[0]).people, ['Calvin George Hartley', 'Calvin Hartley']);
});

test('F1: a memorial a spouse\'s page queued first, then an index entry, ticks the entry\'s person', async () => {
  const CBL = require('../src/lib/capture-batch.js');
  const L = { version: 1, items: {}, order: [], log: [] };
  CBL.addRecords('findagrave', L, [{ memorialId: '900000001', slug: 'calvin-george-hartley',
    persons: ['Ethel Mae Hartley'] }], 'page: Ethel Mae Hartley');
  CBL.addRecords('findagrave', L, [{ memorialId: '900000001', slug: 'calvin-george-hartley', persons: ['Calvin E. Hartley'],
    foundFor: ['Calvin E. Hartley'] }], 'index: Calvin E. Hartley');
  const p = await openPanel({ url: FAG_CALVIN, respond: fagSite(), fetch: PHOTO_OK,
    storage: Object.assign({}, ON, { fagBatchLedger: L }) });
  quick(p);
  await start(p, 'fag');
  assert.strictEqual(p.written.length, 1, p.batchEl('fag-status').textContent);
  assert.deepStrictEqual(p.capJson(p.written[0]).people, ['Calvin George Hartley', 'Calvin E. Hartley']);
});

test('the Find a Grave batch ticks the person an index entry was queued for; other memorials keep their own people', async () => {
  const L = { version: 1, items: {}, order: [], log: [] };
  require('../src/lib/capture-batch.js').addRecords('findagrave', L,
    [{ memorialId: '900000001', slug: 'calvin-george-hartley', persons: ['Calvin Hartley'], foundFor: ['Calvin Hartley'] }],
    'index: Calvin Hartley');
  const p = await openPanel({ url: FAG_CALVIN, respond: fagSite(), fetch: PHOTO_OK,
    storage: Object.assign({}, ON, { fagBatchLedger: L }) });
  quick(p);
  await start(p, 'fag');
  assert.strictEqual(p.written.length, 1, p.batchEl('fag-status').textContent);
  assert.deepStrictEqual(p.capJson(p.written[0]).people, ['Calvin George Hartley', 'Calvin Hartley']);
  const M = { version: 1, items: {}, order: [], log: [] };
  require('../src/lib/capture-batch.js').addRecords('findagrave', M,
    [{ memorialId: '900000001', slug: 'calvin-george-hartley', persons: ['Calvin Hartley'] }], 'page: Calvin Hartley');
  const q = await openPanel({ url: FAG_CALVIN, respond: fagSite(), fetch: PHOTO_OK,
    storage: Object.assign({}, ON, { fagBatchLedger: M }) });
  quick(q);
  await start(q, 'fag');
  assert.deepStrictEqual(q.capJson(q.written[0]).people, ['Calvin George Hartley']);
});

// ── record lists: batch-add*.txt in the download folder ─────────────────────
// The owner (or an agent) queues many records by writing their addresses into
// a list, instead of pressing a button for every person.

const listsSay = (p) => p.batchEl('lists-status').textContent;
async function until(cond, what) {
  for (let i = 0; i < 200 && !cond(); i++) await settle();
  assert.ok(cond(), 'never: ' + what);
}

const HARTLEY_LIST = [
  '# found for the Hartleys',
  CALVIN + ' | foundFor: Calvin Hartley',
  HARRIET,
  ETHEL,
  ETHEL,
  'https://www.findagrave.com/memorial/900000001/calvin-george-hartley | foundFor: Calvin Hartley',
  'https://www.newspapers.com/article/fairview-gazette-hartley-wedding/303/',
  '',
  '# to look at again',
  'https://www.familysearch.org/search/film/008000011',
  'not an address',
].join('\n') + '\n';

test('a list in the download folder is queued as the panel opens: deduped, Seen It asked once, the file keeps only what was not understood', async () => {
  const lists = { 'batch-add-hartleys.txt': HARTLEY_LIST, 'notes.txt': 'not a list' };
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists },
    seenIt: { 'rec:90002:2000001': { state: 'filed', sid: 'S-0a1b2c3d4e' } },
    storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([HARRIET]) }) });
  await until(() => /^Added/.test(listsSay(p)), 'the list was added');
  assert.strictEqual(listsSay(p), 'Added 3 records (Ancestry 1, Find a Grave 1, Newspapers.com 1). Skipped 1 already ' +
    'in the queue, 1 already in your archive, 1 listed twice and 2 lines not understood. Press Start ' +
    'to download them. The 5 lines not imported, each with its reason, are saved in fha-inbox/not-imported.json.');
  const A = p.storage.ancBatchLedger;
  assert.deepStrictEqual(A.order, ['90001:1000002', '90001:1000001']);
  assert.strictEqual(A.items['90001:1000001'].url, CALVIN, 'the address is rebuilt from the id');
  assert.deepStrictEqual(A.items['90001:1000001'].foundFor, ['Calvin Hartley']);
  assert.deepStrictEqual(p.storage.fagBatchLedger.order, ['900000001']);
  assert.deepStrictEqual(p.storage.fagBatchLedger.items['900000001'].foundFor, ['Calvin Hartley']);
  assert.deepStrictEqual(Object.keys(p.storage.npBatchLedger.items), ['303']);
  // Seen It was asked one question for the whole list.
  const asked = p.external.filter((e) => e.msg.type === 'knownKeys');
  assert.strictEqual(asked.length, 1);
  assert.deepStrictEqual(asked[0].msg.keys.sort(), ['clip:303', 'fag:900000001', 'rec:90001:1000001', 'rec:90002:2000001']);
  // What is left of the list: the two lines to fix, each with its reason.
  const left = lists['batch-add-hartleys.txt'];
  assert.deepStrictEqual(left.split('\n').filter((l) => !l.startsWith('# not understood')), [
    '# found for the Hartleys', '', '# to look at again', 'https://www.familysearch.org/search/film/008000011',
    'not an address', '']);
  assert.strictEqual(left.split('\n').filter((l) => l.startsWith('# not understood: ')).length, 2);
  assert.strictEqual(lists['notes.txt'], 'not a list');
  assert.strictEqual(p.batchEl('lists-detail'), undefined, 'no list of lines is shown');
  // Nothing is downloaded until she presses Start.
  assert.deepStrictEqual(p.navigations, []);
  assert.deepStrictEqual(p.written, []);
  // Checked again: the list holds nothing to queue until he changes it, so
  // it is not read again, and the lines to fix are left as they are.
  await p.batchEl('lists-check').fire('click');
  await until(() => /^No lists to add/.test(listsSay(p)), 'the second check');
  assert.strictEqual(lists['batch-add-hartleys.txt'], left);
});

test('a list whose every line is queued is removed, and the panel says so; a list of notes alone is kept (audit F2)', async () => {
  const lists = { 'batch-add.txt': CALVIN + '\n# for Ethel\n' + ETHEL + '\n', 'batch-add-notes.txt': '# nothing yet\n\n',
    'batch-add-top.txt': '# Hartleys of Fairview\n' + HARRIET + '\n' };
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists }, storage: ON });
  await until(() => /^Added/.test(listsSay(p)), 'the list was added');
  // The heading at the top of a list stays when its lines are queued (re-audit B).
  assert.deepStrictEqual(lists, { 'batch-add-notes.txt': '# nothing yet\n\n', 'batch-add-top.txt': '# Hartleys of Fairview\n' });
  assert.deepStrictEqual(p.storage.ancBatchLedger.order.sort(), ['90001:1000001', '90001:1000002', '90002:2000001']);
  assert.match(listsSay(p), /batch-add\.txt was emptied and removed\./);
  assert.match(listsSay(p), /Seen It did not answer/, 'Seen It absent: said, never guessed');
});

test('a list saved as Windows text is read and said so (audit F4)', async () => {
  const lists = { 'batch-add.txt': '# Müller\n' + CALVIN + '\nnot an address\n' };
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists, encodings: { 'batch-add.txt': 'cp1252' } },
    storage: ON });
  await until(() => /^Added/.test(listsSay(p)), 'the list was added');
  assert.match(listsSay(p), /batch-add\.txt was not saved as UTF-8, so it was read as Windows text; what is left of it is saved as UTF-8\./);
});

test('Seen It installed but not in Advanced mode: the list is not checked against the archive, and it says so', async () => {
  const lists = { 'batch-add.txt': CALVIN + '\n' };
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists }, seenIt: 'off', storage: ON });
  await until(() => /^Added/.test(listsSay(p)), 'the list was added');
  assert.match(listsSay(p), /^Added 1 record \(Ancestry 1\)\..*Seen It did not answer/);
});

test('a queue that cannot be written leaves the list exactly as it was', async () => {
  const lists = { 'batch-add.txt': HARTLEY_LIST };
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists }, storage: ON, waitReady: false });
  p.setStorageFault((k) => (k === 'fagBatchLedger' ? 'QUOTA_BYTES quota exceeded' : null));
  await p.ready;
  await until(() => /^Could not finish/.test(listsSay(p)), 'the failure was said');
  assert.match(listsSay(p), /QUOTA_BYTES.*The list files are left as they were/);
  assert.strictEqual(lists['batch-add.txt'], HARTLEY_LIST);
  assert.ok(!p.listCalls.some((c) => c.action === 'batchListRewrite'));
  // The helper failing to rewrite leaves it too, and says so.
  const lists2 = { 'batch-add.txt': CALVIN + '\n' };
  const q = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists: lists2, rewriteFails: true }, storage: ON });
  await until(() => /^Added/.test(listsSay(q)), 'the list was added');
  assert.match(listsSay(q), /batch-add\.txt could not be changed \(the disk is full\)/);
  assert.strictEqual(lists2['batch-add.txt'], CALVIN + '\n');
});

test('lines an agent adds to a list while it is read are never lost: the list is left, and read again next time', async () => {
  const lists = { 'batch-add.txt': CALVIN + '\n' };
  let once = true;
  const host = { lists, beforeRewrite: (name) => {
    if (once) lists[name] += ETHEL + '\n';
    once = false;
  } };
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host, storage: ON });
  await until(() => /^Added/.test(listsSay(p)), 'the list was added');
  assert.match(listsSay(p), /batch-add\.txt changed while it was read, so it was left as it is/);
  assert.strictEqual(lists['batch-add.txt'], CALVIN + '\n' + ETHEL + '\n');
  await p.batchEl('lists-check').fire('click');
  await until(() => /^Added 1 record/.test(listsSay(p)), 'the appended line was added');
  assert.match(listsSay(p), /Skipped 1 already in the queue/);
  assert.deepStrictEqual(p.storage.ancBatchLedger.order, ['90001:1000001', '90002:2000001']);
  assert.deepStrictEqual(Object.keys(lists), []);
});

test('a long picked list shows counts only, never a list of lines', async () => {
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: ON });
  const good = [];
  for (let i = 0; i < 40; i++) good.push('https://www.ancestry.com/discoveryui-content/view/' + (3000000 + i) + ':90003');
  const bad = [];
  for (let i = 0; i < 14; i++) bad.push('not an address ' + i);
  const input = p.batchEl('lists-file');
  input.files = [{ name: 'batch-add-long.txt', text: async () => good.concat(bad).join('\n') + '\n' }];
  await input.fire('change');
  await until(() => /^Added/.test(listsSay(p)), 'the long list was added');
  assert.match(listsSay(p), /^Added 40 records \(Ancestry 40\)\./);
  assert.strictEqual(p.batchEl('lists-detail'), undefined, 'no list of lines is shown');
});

test('without the archive connection: Check says how, and a picked list file is queued and left for her to delete', async () => {
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: ON });
  await p.batchEl('lists-check').fire('click');
  await until(() => /File straight into my archive/.test(listsSay(p)), 'the check explained');
  const input = p.batchEl('lists-file');
  input.files = [{ name: 'batch-add.txt', text: async () => CALVIN + ' | foundFor: Calvin Hartley\nnot an address\n' },
    { name: 'more.json', text: async () => JSON.stringify([{ url: ETHEL }, { url: CALVIN }]) }];
  await input.fire('change');
  await until(() => /^Added/.test(listsSay(p)), 'the picked lists were added');
  assert.match(listsSay(p), /^Added 2 records \(Ancestry 2\)\. Skipped 1 listed twice and 1 line not understood/);
  // A picked file still holding a line not understood is kept (Codex PRRT_kwDOS6vm6c7AQPFT).
  assert.match(listsSay(p), /The panel cannot change the files you pick\. To have a list trimmed as its records are queued, put it in the download folder \(fha-inbox in your Downloads\) with a name starting batch-add, such as batch-add-hartleys\.txt\. Keep batch-add\.txt: fix or save its lines not understood first\. You can delete more\.json now\./);
  assert.doesNotMatch(listsSay(p), /delete batch-add\.txt|delete the file/);
  assert.strictEqual(p.batchEl('lists-detail'), undefined, 'no list of lines is shown');
  assert.deepStrictEqual(p.storage.ancBatchLedger.order, ['90001:1000001', '90002:2000001']);
  assert.deepStrictEqual(p.navigations, []);
  // The lines not queued are saved with their reasons, for a list kept elsewhere.
  const out = p.downloads.filter((d) => /not-imported\.json$/.test(d.filename));
  assert.strictEqual(out.length, 1);
  assert.match(listsSay(p), /The 2 lines not imported, each with its reason, are saved in .*not-imported\.json\./);
  // A later import that leaves nothing out replaces the file with an empty list.
  input.files = [{ name: 'batch-add-fresh.txt', text: async () => 'https://www.ancestry.com/discoveryui-content/view/7000001:90007\n' }];
  await input.fire('change');
  await until(() => /^Added 1 record/.test(listsSay(p)), 'the clean list was added');
  const outs = p.downloads.filter((d) => /not-imported\.json$/.test(d.filename));
  assert.strictEqual(outs.length, 2, 'the file is replaced by a clean import');
  assert.doesNotMatch(listsSay(p), /not imported/);
  // A picked file of notes alone is kept: it is his (second re-audit 2).
  input.files = [{ name: 'batch-add-notes.txt', text: async () => '# still to look for: Harriet\n' },
    { name: 'batch-add-done.txt', text: async () => ETHEL + '\n' }];
  await input.fire('change');
  await until(() => /batch-add-notes\.txt/.test(listsSay(p)), 'the notes file was said');
  assert.match(listsSay(p), /Keep batch-add-notes\.txt: it still holds your notes\./);
  assert.match(listsSay(p), /You can delete batch-add-done\.txt now\./);
  assert.doesNotMatch(listsSay(p), /delete batch-add-notes/);
  // A JSON file that does not parse is kept too.
  input.files = [{ name: 'broken.json', text: async () => '[{"url": ' }];
  await input.fire('change');
  await until(() => /broken\.json/.test(listsSay(p)), 'the broken file was said');
  assert.match(listsSay(p), /Keep broken\.json/);
  assert.doesNotMatch(listsSay(p), /delete/);
});

test('a capture log from another downloader takes its done records out of the queue, and only those (#880)', async () => {
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: ON });
  const input = p.batchEl('lists-file');
  input.files = [{ name: 'batch-add-two.txt', text: async () => CALVIN + '\n' + ETHEL + '\n' }];
  await input.fire('change');
  await until(() => /^Added 2 records/.test(listsSay(p)), 'the list was added');
  const log = { kind: 'capture-log', site: 'ancestry', entries: [
    { key: '90001:1000001', state: 'done', bundle: 'calvin-hartley-20261216-120000-000-abc123', image: 'saved' },
    { key: '90002:2000001', state: 'failed', bundle: null, lastError: 'the page did not load' },
    { key: '90009:9', state: 'done', bundle: 'not-in-this-queue' },
  ] };
  input.files = [{ name: '_ancestry-script-capture-log.json', text: async () => JSON.stringify(log) }];
  await input.fire('change');
  await until(() => /taken out of the queue/.test(listsSay(p)), 'the log was applied');
  assert.match(listsSay(p), /1 ancestry record taken out of the queue as saved, 1 not in this queue, 1 not saved by the script/);
  const items = p.storage.ancBatchLedger.items;
  assert.strictEqual(items['90001:1000001'].state, 'done');
  assert.strictEqual(items['90001:1000001'].bundle, 'calvin-hartley-20261216-120000-000-abc123');
  assert.strictEqual(items['90001:1000001'].note, 'saved by the script downloader');
  assert.strictEqual(items['90002:2000001'].state, 'queued', 'a failed entry is left in the queue');
  assert.strictEqual(items['90009:9'], undefined, 'a record not queued is not added');
  const events = p.storage.ancBatchLedger.log;
  assert.match(events[events.length - 1], /saved by the script downloader \(_ancestry-script-capture-log\.json\): 1 record$/, 'one log line for the lot');
  // The same log again changes nothing and says so.
  input.files = [{ name: '_ancestry-script-capture-log.json', text: async () => JSON.stringify(log) }];
  await input.fire('change');
  await until(() => /0 ancestry records taken out of the queue as saved, 1 already done/.test(listsSay(p)), 'the repeat was said');
  // A JSON list of addresses is still an ordinary list, not a log.
  input.files = [{ name: 'more.json', text: async () => JSON.stringify([{ url: ETHEL }]) }];
  await input.fire('change');
  await until(() => /^Added|Skipped|already in the queue/.test(listsSay(p)), 'the ordinary list was read');
});

test('a set-aside record a capture log says is saved leaves the list\'s file, a list read with the log or not', async () => {
  const KEY = '90001:1000001';
  const log = JSON.stringify({ kind: 'capture-log', site: 'ancestry', entries: [{ key: KEY, state: 'done', bundle: 'calvin-bundle' }] });
  for (const others of [[], [{ name: 'batch-add-notes.txt', text: async () => '# still to look for: Harriet\n' }]]) {
    const L = ancLedger([CALVIN]);
    Object.assign(L.items[KEY], { state: 'failed', lastError: 'gone', persons: ['Calvin Hartley'] });
    const p = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: Object.assign({}, ON,
      { ancBatchLedger: L, treeLeads: { links: [], listed: 1 } }) });
    const input = p.batchEl('lists-file');
    input.files = [{ name: '_ancestry-script-capture-log.json', text: async () => log }].concat(others);
    await input.fire('change');
    await until(() => /taken out of the queue/.test(listsSay(p)), 'the log was applied');
    await settle();
    assert.deepStrictEqual((await leadsFile(p)).links, []);
    assert.strictEqual(p.storage.treeLeads.listed, 0);
  }
});

test('a list the helper could not read is still named when everything it did read was a capture log (#880 audit)', async () => {
  const log = { kind: 'capture-log', site: 'Ancestry', entries: [{ key: '90009:9', state: 'done', bundle: 'b' }] };
  const lists = { 'batch-add-a-log.json': JSON.stringify(log), 'batch-add-b.txt': CALVIN + '\n' };
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists, maxFiles: 1 }, storage: ON });
  await until(() => /taken out of the queue/.test(listsSay(p)), 'the log was applied');
  assert.match(listsSay(p), /0 ancestry records taken out of the queue as saved, 1 not in this queue/, 'a site written "Ancestry" is read as ancestry');
  assert.match(listsSay(p), /batch-add-b\.txt was not read/, 'the list left unread is named');
});

test('a list that names a person for a record already queued adds the name to it; one already saved says it cannot (Codex PRRT_kwDOS6vm6c7AQPFN)', async () => {
  const L = ancLedger([CALVIN, ETHEL]);
  L.items['90002:2000001'].state = 'done';
  const lists = { 'batch-add.txt': CALVIN + ' | foundFor: Calvin Hartley\n' + ETHEL + ' | foundFor: Ethel Hartley\n' };
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists },
    storage: Object.assign({}, ON, { ancBatchLedger: L }) });
  await until(() => /^No new records/.test(listsSay(p)), 'the list was read');
  const A = p.storage.ancBatchLedger;
  assert.deepStrictEqual(A.items['90001:1000001'].foundFor, ['Calvin Hartley']);
  assert.strictEqual(A.items['90001:1000001'].state, 'queued', 'its state is not reset');
  assert.strictEqual(A.items['90002:2000001'].state, 'done');
  assert.match(listsSay(p), /Skipped 2 already in the queue\./);
  assert.match(listsSay(p), /1 record was saved before this list named a person for it, so that name is not ticked on it\./);
  assert.deepStrictEqual(Object.keys(lists), []);
  assert.deepStrictEqual(p.navigations, []);
});

test('lists kept in the folder never crowd out a new one: the next check reaches it (Codex PRRT_kwDOS6vm6c7AQg4b)', async () => {
  const lists = { 'batch-add-a.txt': '# notes a\n', 'batch-add-b.txt': 'not an address\n', 'batch-add-c.txt': CALVIN + '\n' };
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists, maxFiles: 2 }, storage: ON });
  await until(() => /batch-add-c\.txt was not read/.test(listsSay(p)), 'the first check');
  assert.strictEqual(p.storage.ancBatchLedger, undefined);
  await p.batchEl('lists-check').fire('click');
  await until(() => /^Added 1 record/.test(listsSay(p)), 'the second check reached the new list');
  assert.deepStrictEqual(p.storage.ancBatchLedger.order, ['90001:1000001']);
  assert.ok(!('batch-add-c.txt' in lists));
  assert.strictEqual(lists['batch-add-a.txt'], '# notes a\n');
});

test('a picked list saved as Windows text is read letter for letter, and said so (Codex PRRT_kwDOS6vm6c7AQg4g)', async () => {
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), storage: ON });
  // "Hans Müller" with ü as the single byte 0xFC (cp1252), and a UTF-8 line.
  const bytes = Buffer.concat([Buffer.from('# Großvater\n', 'utf8'),
    Buffer.from(CALVIN + ' | foundFor: Hans Müller\n', 'latin1')]);
  const input = p.batchEl('lists-file');
  input.files = [{ name: 'batch-add.txt', arrayBuffer: async () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length),
    text: async () => new TextDecoder().decode(bytes) }];
  await input.fire('change');
  await until(() => /^Added/.test(listsSay(p)), 'the picked list was added');
  assert.deepStrictEqual(p.storage.ancBatchLedger.items['90001:1000001'].foundFor, ['Hans Müller']);
  assert.match(listsSay(p), /batch-add\.txt was not saved as UTF-8, so it was read as Windows text\./);
});

test('switched off: no list is read or changed, even with the archive connection on', async () => {
  const lists = { 'batch-add.txt': CALVIN + '\n' };
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists } });
  await settle();
  assert.strictEqual(p.batchEl('box'), undefined);
  assert.deepStrictEqual(p.listCalls, []);
  assert.deepStrictEqual(lists, { 'batch-add.txt': CALVIN + '\n' });
  assert.strictEqual(p.storage.ancBatchLedger, undefined);
});

test('Start reads the lists first, then saves what they queued; a list never starts a batch by itself', async () => {
  const lists = {};
  const p = await openPanel({ url: CALVIN, respond: ancestrySite(), host: { lists }, storage: ON });
  quick(p);
  assert.deepStrictEqual(p.navigations, []);
  lists['batch-add.txt'] = CALVIN + '\n';
  await start(p, 'anc');
  await until(() => p.written.length === 1, 'the listed record was saved');
  assert.strictEqual(p.capJson(p.written[0]).url, CALVIN);
  assert.deepStrictEqual(Object.keys(lists), []);
});

// ── Start on a panel left on another site's tab ─────────────────────────────
// The owner pressed Start with the panel still reading a page from another
// site and was told to press Re-read page first. Start now does that Re-read
// for her when the tab in front of her is on the batch's site - never over
// what she typed, and never on a page it could not read.

const NOTES_PAGE = 'https://www.wikitree.com/wiki/Hartley-1';
const statusOf = (p, site) => p.batchEl(site + '-status').textContent;

test('Start with the panel on another site and an Ancestry tab in front: reads that tab, then the batch runs there', async () => {
  const p = await openPanel({ url: NOTES_PAGE, respond: ancestrySite(), storage: Object.assign({}, ON,
    { ancBatchLedger: ancLedger([CALVIN]) }) });
  quick(p);
  const front = p.openTab(HARRIET);
  await start(p, 'anc');
  await until(() => p.written.length === 1, 'the queued record was saved');
  // The Re-read read the tab in front, the panel moved to it, and the batch
  // moved that tab - never the panel's old one.
  const prefillTo = p.sentTo.filter((id, i) => p.sent[i].action === 'prefill');
  assert.ok(prefillTo.includes(front.id), 'the tab in front was read');
  assert.deepStrictEqual(p.navigations, [{ id: front.id, url: CALVIN }]);
  assert.strictEqual(p.tab.url, NOTES_PAGE);
  assert.strictEqual(p.capJson(p.written[0]).url, CALVIN);
  await until(() => /^Finished\. 1 done, 0 to go\./.test(statusOf(p, 'anc')), 'the batch finished');
});

test('Start never wipes what she typed: it says so, and the form and the tabs stay as they were', async () => {
  const p = await openPanel({ url: NOTES_PAGE, respond: ancestrySite(), storage: Object.assign({}, ON,
    { ancBatchLedger: ancLedger([CALVIN]) }) });
  quick(p);
  p.$('f-title').value = 'Hartley family bible, page 2';
  await p.$('f-title').fire('input');
  const front = p.openTab(HARRIET);
  const sentBefore = p.sent.length;
  await start(p, 'anc');
  await settle();
  assert.strictEqual(statusOf(p, 'anc'),
    'Start would clear what you typed in the form. Save or clear it, then press Start.');
  assert.strictEqual(p.$('f-title').value, 'Hartley family bible, page 2');
  assert.deepStrictEqual(p.navigations, []);
  assert.ok(!p.sentTo.slice(sentBefore).includes(front.id), 'the tab in front was not read');
  assert.strictEqual(p.written.length, 0);
});

test('Start after what she typed was saved by Capture, or emptied again: nothing of hers is lost, so it goes ahead', async () => {
  for (const how of ['saved', 'emptied']) {
    const p = await openPanel({ url: NOTES_PAGE, respond: ancestrySite(), storage: Object.assign({}, ON,
      { ancBatchLedger: ancLedger([CALVIN]) }) });
    quick(p);
    p.$('f-title').value = 'Hartley family bible, page 2';
    await p.$('f-title').fire('input');
    if (how === 'saved') {
      p.doc.radios.forEach((r) => { r.checked = r.value === 'none'; });
      await p.capture();
      assert.strictEqual(p.written.length, 1, p.result());
    } else {
      p.$('f-title').value = '';
      await p.$('f-title').fire('input');
    }
    const front = p.openTab(HARRIET);
    await start(p, 'anc');
    const before = how === 'saved' ? 1 : 0;
    await until(() => p.written.length === before + 1, how + ': the queued record was saved');
    assert.deepStrictEqual(p.navigations, [{ id: front.id, url: CALVIN }], how);
  }
});

test('Start with no Ancestry page in front or under the panel: one plain line, nothing read or moved', async () => {
  const p = await openPanel({ url: NOTES_PAGE, respond: ancestrySite(), storage: Object.assign({}, ON,
    { ancBatchLedger: ancLedger([CALVIN]) }) });
  quick(p);
  p.openTab('https://www.findagrave.com/memorial/1000001/calvin-hartley');
  const sentBefore = p.sent.length;
  await start(p, 'anc');
  await settle();
  assert.strictEqual(statusOf(p, 'anc'), 'Open an Ancestry page in this window, then press Start.');
  assert.deepStrictEqual(p.sent.slice(sentBefore).filter((m) => m.action === 'prefill'), []);
  assert.deepStrictEqual(p.navigations, []);
  assert.strictEqual(p.written.length, 0);
});

test('Start whose Re-read cannot read the Ancestry page in front: says so and does not start', async () => {
  const base = ancestrySite();
  const p = await openPanel({ url: NOTES_PAGE, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }),
    respond: (msg, tab) => (msg.action === 'prefill' && tab.url === HARRIET ? { ok: false, error: 'no page' }
      : base(msg, tab)) });
  quick(p);
  p.openTab(HARRIET);
  await start(p, 'anc');
  await until(() => /^Could not read the Ancestry page in front of you/.test(statusOf(p, 'anc')), 'the failure said');
  assert.match(statusOf(p, 'anc'), /so the batch did not start\. Reload that page, then press Start\.$/);
  assert.deepStrictEqual(p.navigations, []);
  assert.strictEqual(p.written.length, 0);
  assert.strictEqual(p.$('btn-capture').disabled, false);
});

test('Codex P2: notes she typed while a slow page loaded are still hers after the retry reads it: Start refuses, notes kept', async () => {
  let ready = false;
  const base = ancestrySite();
  const p = await openPanel({ url: NOTES_PAGE, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }),
    respond: (msg, tab) => (msg.action === 'prefill' && tab.url === NOTES_PAGE && !ready
      ? { ok: false, error: 'the page is still loading' } : base(msg, tab)) });
  quick(p);
  p.$('f-notes').value = 'Bible kept by Aunt Ethel; pages 2-3 water damaged';
  await p.$('f-notes').fire('input');
  // The page finishes loading: the retry reads it, keeping her notes.
  ready = true;
  await p.navigate(NOTES_PAGE);
  await settle();
  assert.strictEqual(p.$('f-title').value, base({ action: 'prefill' }, { url: NOTES_PAGE }).prefill.title,
    'the retry read the page');
  assert.strictEqual(p.$('f-notes').value, 'Bible kept by Aunt Ethel; pages 2-3 water damaged');
  const front = p.openTab(HARRIET);
  const sentBefore = p.sent.length;
  await start(p, 'anc');
  await settle();
  assert.strictEqual(statusOf(p, 'anc'),
    'Start would clear what you typed in the form. Save or clear it, then press Start.');
  assert.strictEqual(p.$('f-notes').value, 'Bible kept by Aunt Ethel; pages 2-3 water damaged');
  assert.ok(!p.sentTo.slice(sentBefore).includes(front.id), 'the tab in front was not read');
  assert.deepStrictEqual(p.navigations, []);
});

test('Codex P2: Start during a Newspapers.com slow-down break says when it ends and asks the site nothing', async () => {
  const resumeAt = Date.now() + 30 * 60 * 1000;
  const L = { version: 1, created: '2026-11-01T00:00:00.000Z', items: {}, order: [], log: [], listComplete: true,
    user: ME.username, pacing: { sinceShort: 0, shortEvery: 40, rateEvents: 1, resumeAt, resumeReason: 'ratelimit',
      rateAt: Date.now() - 60 * 1000 } };
  const np = npSite([]);
  const anc = ancestrySite();
  const p = await openPanel({ url: NOTES_PAGE, storage: Object.assign({}, ON, { npBatchLedger: L }),
    respond: (msg, tab) => (/newspapers\.com/.test(tab.url) ? np(msg, tab) : anc(msg, tab)) });
  quick(p);
  const front = p.openTab(NP_A);
  const sentBefore = p.sent.length;
  // Not awaited: a batch that went ahead would sleep out the break.
  const run = p.batchEl('np-start').fire('click');
  await until(() => /slow down/.test(statusOf(p, 'np')), 'the break said');
  const sentNow = p.sent.slice(sentBefore).map((m) => m.action);
  const said = statusOf(p, 'np');
  if (p.batchEl('np-pause').disabled === false) await p.batchEl('np-pause').fire('click');
  await run;
  await settle();
  assert.match(said, /^Newspapers\.com asked us to slow down, so the batch waits about half an hour/);
  assert.match(said, /Press Start after about /);
  assert.deepStrictEqual(sentNow, [], 'no request to any page');
  assert.ok(!p.sentTo.slice(sentBefore).includes(front.id));
  assert.deepStrictEqual(p.navigations, []);
  // The batch let its claim go, and the break is still owed in full.
  assert.strictEqual(p.storage.batchLease, undefined);
  assert.strictEqual(p.storage.npBatchLedger.pacing.resumeAt, resumeAt);
});

test('Codex P2: notes typed while a Capture downloads are not in its bundle, so Start still will not wipe them', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const base = ancestrySite();
  const p = await openPanel({ url: CALVIN, storage: Object.assign({}, ON, { fagBatchLedger: fagLedger(1) }),
    respond: async (msg, tab) => {
      if (msg.action === 'ancestryImage') await gate;
      return base(msg, tab);
    } });
  quick(p);
  const hand = p.$('btn-capture').fire('click');
  await until(() => p.sent.some((m) => m.action === 'ancestryImage'), 'the image is downloading');
  p.$('f-notes').value = 'Ask Aunt Ethel which Calvin this is';
  await p.$('f-notes').fire('input');
  release();
  await hand;
  await settle();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.doesNotMatch(JSON.stringify(p.capJson(p.written[0])), /Aunt Ethel/, 'the notes came after Capture was pressed');
  const front = p.openTab(FAG_CALVIN);
  const sentBefore = p.sent.length;
  await start(p, 'fag');
  await settle();
  assert.strictEqual(statusOf(p, 'fag'),
    'Start would clear what you typed in the form. Save or clear it, then press Start.');
  assert.strictEqual(p.$('f-notes').value, 'Ask Aunt Ethel which Calvin this is');
  assert.ok(!p.sentTo.slice(sentBefore).includes(front.id), 'the tab in front was not read');
  assert.deepStrictEqual(p.navigations, []);
});

test('Codex P2: a "slow down" met while Start reads the Newspapers.com page in front is counted, and nothing more is asked', async () => {
  const np = npSite([{ ok: true, user: ME.username, more: false, nextCursor: null, clippings: [] }]);
  const anc = ancestrySite();
  const p = await openPanel({ url: NOTES_PAGE, storage: ON,
    respond: (msg, tab) => {
      if (msg.action === 'newspapersInfo') return { ok: false, slowDown: true, error: 'Newspapers.com answered HTTP 429' };
      return /newspapers\.com/.test(tab.url) ? np(msg, tab) : anc(msg, tab);
    } });
  quick(p);
  p.openTab(NP_A);
  const sentBefore = p.sent.length;
  const run = p.batchEl('np-start').fire('click');
  await until(() => /slow down/.test(statusOf(p, 'np')), 'the break said');
  const asked = p.sent.slice(sentBefore).map((m) => m.action);
  const said = statusOf(p, 'np');
  if (p.batchEl('np-pause').disabled === false) await p.batchEl('np-pause').fire('click');
  await run;
  await settle();
  assert.ok(asked.includes('newspapersInfo'), 'the page in front was read');
  assert.ok(!asked.includes('newspapersList'), 'the clippings list was not asked for');
  assert.deepStrictEqual(p.navigations, []);
  assert.match(said, /^Newspapers\.com asked us to slow down.*Press Start after about /);
  const pacing = p.storage.npBatchLedger.pacing;
  assert.strictEqual(pacing.rateEvents, 1);
  assert.ok(pacing.resumeAt > Date.now() + 25 * 60 * 1000, 'the break was recorded');
  assert.strictEqual(p.storage.batchLease, undefined);
});

// ── a slow page: three check-ins before a record is given up on ───────────────

const ANC4 = 'https://www.ancestry.com/search/collections/90001/records/1000003';
PAGES[ANC4] = 'ancestry-record-census';

// Every line the batch's status box shows, in order.
function recordStatus(p, site) {
  const el = p.batchEl(site + '-status');
  const lines = [];
  let text = '';
  Object.defineProperty(el, 'textContent', { get: () => text, set: (v) => { text = v; lines.push(v); } });
  return lines;
}

test('a slow page that finishes during the second wait carries on, and says so in plain words', async () => {
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }),
    respond: ancestrySite(), loadFor: () => 70 });
  quick(p);
  const lines = recordStatus(p, 'anc');
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 1, lines[lines.length - 1]);
  assert.deepStrictEqual(p.reloads, [], 'no reload when the second wait was enough');
  assert.ok(lines.some((l) => /^This page is slow\. Waiting a little longer \(2 of 3\)\./.test(l)), lines.join(' | '));
  assert.match(p.batchEl('anc-status').textContent, /^Finished\. 1 done/);
});

test('a slow page whose finish was missed but is complete when checked carries on with no more waiting or reload', async () => {
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }),
    respond: ancestrySite(), loadFor: () => 'quiet' });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 1, p.batchEl('anc-status').textContent);
  assert.deepStrictEqual(p.reloads, []);
});

test('a slow page that only loads on the reload carries on after loading it once more', async () => {
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }),
    respond: ancestrySite(), loadFor: (u, n) => (n === 1 ? 'never' : 'ok') });
  quick(p);
  const lines = recordStatus(p, 'anc');
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 1, lines[lines.length - 1]);
  // The third check-in asks for the queued address again - never tabs.reload,
  // which would load whatever the tab still holds (the previous record).
  assert.deepStrictEqual(p.reloads, []);
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN, CALVIN]);
  assert.ok(lines.some((l) => /\(3 of 3\)/.test(l)), lines.join(' | '));
});

test('a page that never loads in three check-ins is skipped, the batch goes on, and the end names it', async () => {
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: ancestrySite(), loadFor: (u) => (u === CALVIN ? 'never' : 'ok') });
  quick(p);
  await start(p, 'anc');
  const L = p.storage.ancBatchLedger.items;
  assert.strictEqual(L['90001:1000001'].state, 'failed');
  assert.match(L['90001:1000001'].lastError, /the page never finished loading \(checked three times/);
  assert.strictEqual(L['90002:2000001'].state, 'done');
  assert.strictEqual(p.written.length, 1);
  assert.deepStrictEqual(p.reloads, []);
  assert.deepStrictEqual(p.navigations.map((n) => n.url).filter((u) => u === CALVIN), [CALVIN, CALVIN], 'asked for again, once');
  assert.match(p.batchEl('anc-status').textContent,
    /^Finished\. 1 done, 0 to go, 1 set aside\. Skipped because the page never finished loading \(try these again\): .*1000001/);
});

test('three pages in a row that never load stop the batch (the connection is gone), and the fourth is not asked for', async () => {
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON,
    { ancBatchLedger: ancLedger([CALVIN, ETHEL, ANC4, HARRIET]) }),
  respond: ancestrySite(), loadFor: () => 'never' });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual([...new Set(p.navigations.map((n) => n.url))], [CALVIN, ETHEL, ANC4]);
  assert.match(p.batchEl('anc-status').textContent, /^Stopped: 3 records in a row could not be saved \(the last: the page never finished loading/);
  assert.match(p.batchEl('anc-status').textContent, /Skipped because the page never finished loading/);
});

test('a security check or busy page is never waited through or reloaded: the batch stops at once', async () => {
  for (const title of ['Just a moment...', 'Service Temporarily Unavailable']) {
    const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
      respond: ancestrySite(), loadFor: () => 'stuck', titleFor: () => title });
    quick(p);
    await start(p, 'anc');
    assert.deepStrictEqual(p.reloads, [], title);
    assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN], title);
    assert.match(p.batchEl('anc-status').textContent, /^Stopped: Ancestry (showed a security check page|answered with a busy)/, title);
  }
});

test('a record that has not shown yet on a loaded page is read again, twice, before it is set aside; no new request is made', async () => {
  let reads = 0;
  const site = ancestrySite();
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN]) }),
    respond: (msg, tab) => {
      const r = site(msg, tab);
      if (msg.action === 'prefill' && tab.url === CALVIN && ++reads <= 2) r.prefill.ancestryRecord = false;
      return r;
    } });
  quick(p);
  await start(p, 'anc');
  assert.strictEqual(p.written.length, 1, p.batchEl('anc-status').textContent);
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN]);
  assert.deepStrictEqual(p.reloads, []);
});

test('the third check-in asks for the queued address again, not for the previous record the tab still holds', async () => {
  // ETHEL never starts to arrive, so the tab still shows CALVIN (as in Chrome).
  const p = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: ancestrySite(), loadFor: (u, n) => (u === ETHEL && n === 1 ? 'never' : 'ok') });
  quick(p);
  await start(p, 'anc');
  assert.deepStrictEqual(p.reloads, [], 'tabs.reload would have loaded CALVIN again');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [CALVIN, ETHEL, ETHEL]);
  assert.strictEqual(p.written.length, 2, p.batchEl('anc-status').textContent);
  // And when it never arrives, the reason is the slow page, not "shows another record".
  const q = await openPanel({ url: HARRIET, storage: Object.assign({}, ON, { ancBatchLedger: ancLedger([CALVIN, ETHEL]) }),
    respond: ancestrySite(), loadFor: (u) => (u === ETHEL ? 'never' : 'ok') });
  quick(q);
  await start(q, 'anc');
  assert.match(q.storage.ancBatchLedger.items['90002:2000001'].lastError, /the page never finished loading/);
  assert.match(q.batchEl('anc-status').textContent, /Skipped because the page never finished loading.*2000001/);
});
