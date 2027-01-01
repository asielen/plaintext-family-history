// Tests for the owner's batch downloads, the pure halves: the ledgers, the
// pacing and what a failure means (lib/capture-batch.js), the one writer of
// the ledgers (lib/batch-store.js, the service worker's), and the readers
// that fill a queue from a page (lib/batch-sources.js). Fictional Hartleys,
// invented ids.
//
// What it guards, in the owner's terms:
//   - a record done stays done, whatever is queued again, and a queue built
//     by the archive copy of the add-on (0.6.x), or by 0.8.0, carries over;
//   - no change one window asks for is lost to another's, and a change asked
//     for twice (its answer lost) is made once;
//   - only an address the batch builds from a checked id is ever visited;
//   - the first "slow down" means a long break, the third in a row a longer
//     one; a refusal stops; only "this is not the record" is set aside;
//   - a FamilySearch tree person's sources are read with the login sent only
//     to FamilySearch; Ancestry and Find a Grave pages are read without any
//     request; the Newspapers.com list is asked of Newspapers.com only.
//
//   node --test browser-companion/tests/test-capture-batch.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const CB = require('../src/lib/capture-batch.js');
const STORE = require('../src/lib/batch-store.js');
const BS = require('../src/lib/batch-sources.js');
const { parse } = require('./mini-dom.js');

const SAMPLES = path.join(__dirname, '..', '..', 'tests', 'fixtures', 'capture-samples');
const TOKEN = 'fs-session-SECRET-0000';

// ── what fills a queue ───────────────────────────────────────────────────────

test('parseGedcom: every _APID an Ancestry tree export cites, with the people it is cited for', () => {
  const ged = [
    '0 HEAD', '1 SOUR Ancestry.com Family Trees',
    '0 @I1@ INDI', '1 NAME Calvin George /Hartley/', '1 BIRT', '2 SOUR @S1@', '3 _APID 1,90001::1000001',
    '1 DEAT', '2 SOUR @S2@', '3 _APID 1,90002::2000009',
    '0 @I2@ INDI', '1 NAME Harriet /Hartley/', '1 RESI', '2 SOUR @S1@', '3 _APID 1,90001::1000001',
    '0 @F1@ FAM', '1 MARR', '2 SOUR @S3@', '3 _APID 1,90003::3000001',
    '1 NOTE _APID 1,bad::value', '0 TRLR',
  ].join('\n');
  assert.deepStrictEqual(CB.parseGedcom(ged), [
    { dbId: '90001', recordId: '1000001', persons: ['Calvin George Hartley', 'Harriet Hartley'] },
    { dbId: '90002', recordId: '2000009', persons: ['Calvin George Hartley'] },
    { dbId: '90003', recordId: '3000001', persons: [] },
  ]);
  assert.deepStrictEqual(CB.parseGedcom(''), []);
});

test('parseMemorialList: memorials named in any text, once each, never a photo page as a slug', () => {
  const text = 'See https://www.findagrave.com/memorial/900000001/calvin-george-hartley and ' +
    'findagrave.com/memorial/900000002/harriet-frances-hartley/photo, again ' +
    'https://www.findagrave.com/memorial/900000001/calvin-george-hartley#x, memorial ID: 900000003.';
  assert.deepStrictEqual(CB.parseMemorialList(text), [
    { memorialId: '900000001', slug: 'calvin-george-hartley' },
    { memorialId: '900000002', slug: 'harriet-frances-hartley' },
    { memorialId: '900000003', slug: null },
  ]);
});

// ── the ledger ───────────────────────────────────────────────────────────────

test('addRecords: a done record stays done; a malformed id never becomes an address', () => {
  const L = CB.newLedger();
  assert.strictEqual(CB.addRecords('ancestry', L, [
    { dbId: '90001', recordId: '1000001', persons: ['Calvin Hartley'] },
    { dbId: '90001/../../evil', recordId: '1' },
    { dbId: '90001', recordId: '1000001?x=1' },
    null,
  ], 'test'), 1);
  assert.strictEqual(L.items['90001:1000001'].url, 'https://www.ancestry.com/search/collections/90001/records/1000001');
  CB.markDone(L, '90001:1000001', 'calvin-bundle');
  assert.strictEqual(CB.addRecords('ancestry', L, [{ dbId: '90001', recordId: '1000001', persons: ['Harriet Hartley'] }]), 0);
  assert.strictEqual(L.items['90001:1000001'].state, 'done');
  assert.deepStrictEqual(L.items['90001:1000001'].persons, ['Calvin Hartley', 'Harriet Hartley']);
  assert.strictEqual(CB.nextPending(L), null);

  const F = CB.newLedger();
  CB.addRecords('familysearch', F, [{ fsId: 'hrt1-cen1' }, { fsId: 'HRT1/../x' }]);
  assert.deepStrictEqual(F.order, ['HRT1-CEN1']);
  assert.strictEqual(F.items['HRT1-CEN1'].url, 'https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN1');
  const G = CB.newLedger();
  CB.addRecords('findagrave', G, [{ memorialId: '900000001', slug: 'calvin-george-hartley' },
    { memorialId: '900000002', slug: '../../x?y' }, { memorialId: 'abc' }]);
  assert.deepStrictEqual(G.order.map((k) => G.items[k].url), [
    'https://www.findagrave.com/memorial/900000001/calvin-george-hartley',
    'https://www.findagrave.com/memorial/900000002',
  ]);
});

test('addClippings: only her own, only on Newspapers.com, grouped by newspaper page', () => {
  const L = CB.newLedger();
  const c = (id, page, created, url, who) => ({ clipping_id: id, page_id: page, created, url, title: 'clip ' + id,
    user_username: who || 'HartleyResearch' });
  CB.addClippings(L, [
    c(3, 20, '2025-01-03', '/article/x/3/'),
    c(1, 10, '2025-01-01', '/article/x/1/'),
    c(2, 20, '2025-01-02', '/article/x/2/'),
    c(4, 10, '2025-01-04', '/article/x/4/'),
    c(5, 10, '2025-01-05', '/article/x/5/', 'otherclipper'),
    c(6, 10, '2025-01-06', 'https://evil.example/article/x/6/'),
    c(7, 10, '2025-01-07', '/image/5550001/'),
  ], 'hartleyresearch');
  assert.deepStrictEqual(L.order, ['1', '4', '2', '3']);
  assert.strictEqual(L.items['1'].url, 'https://www.newspapers.com/article/x/1/');
  // No signed-in name, nothing queued.
  const M = CB.newLedger();
  assert.strictEqual(CB.addClippings(M, [c(1, 10, '', '/article/x/1/')], null), 0);
});

test('a queue built by the archive copy (0.6.x) carries over: "retry" is still to do, its image list is never used', () => {
  const old = {
    version: 1, created: '2026-10-12T00:00:00.000Z',
    items: {
      '90001:1000001': { key: '90001:1000001', url: 'https://www.ancestry.com/search/collections/90001/records/1000001',
        dbId: '90001', recordId: '1000001', persons: [], state: 'done', bundle: 'b1' },
      '90001:1000002': { key: '90001:1000002', url: 'https://www.ancestry.com/search/collections/90001/records/1000002',
        dbId: '90001', recordId: '1000002', persons: [], state: 'retry', tries: 1 },
      '90002:2000001': { key: '90002:2000001', url: 'https://www.ancestry.com/search/collections/90002/records/2000001',
        dbId: '90002', recordId: '2000001', persons: [], state: 'failed', tries: 2 },
    },
    order: ['90001:1000001', '90001:1000002', '90002:2000001'],
    images: { '90001:4000123_00045': 'b1' },
    pacing: { sinceShort: 3, shortEvery: 40, rateEvents: 1, resumeAt: 0, resumeReason: '' },
    log: [],
  };
  const L = CB.repair(JSON.parse(JSON.stringify(old)));
  assert.strictEqual(CB.nextPending(L).key, '90001:1000002');
  assert.deepStrictEqual(CB.counts(L), { total: 3, done: 1, queued: 1, failed: 1, partial: 0 });
  // Nothing in the library reads `images`: a page image counts as saved
  // only from a saved file (Seen It), never from a ledger's say-so.
  const src = fs.readFileSync(path.join(__dirname, '..', 'src', 'lib', 'capture-batch.js'), 'utf8') +
    fs.readFileSync(path.join(__dirname, '..', 'src', 'batch.js'), 'utf8');
  assert.ok(!/\.images\b/.test(src));
  assert.strictEqual(CB.repair(null), null);
  assert.deepStrictEqual(CB.repair({ items: { a: { state: 'queued', url: 'x' } } }).order, ['a']);
});

// ── pacing and what a failure means ──────────────────────────────────────────

test('a "slow down" means a half-hour break; the third in a row about four hours; a clean capture ends the run of them', () => {
  const L = CB.newLedger();
  const now = 1e12;
  const mid = () => 0.5;
  let plan = CB.planRateLimit(L, now, mid);
  assert.strictEqual(plan.kind, 'ratelimit');
  assert.ok(plan.until - now >= 30 * 60e3 && plan.until - now <= 35 * 60e3);
  assert.strictEqual(L.pacing.resumeAt, plan.until);
  CB.planRateLimit(L, now, mid);
  plan = CB.planRateLimit(L, now, mid);
  assert.strictEqual(plan.kind, 'long');
  assert.ok(plan.until - now >= 3.7 * 3600e3);
  assert.strictEqual(L.pacing.rateEvents, 0);
  CB.planRateLimit(L, now, mid);
  CB.planAfterCapture(L, now, mid);
  assert.strictEqual(L.pacing.rateEvents, 0);
  plan = CB.planAfterCapture(L, now, mid);
  assert.strictEqual(plan.kind, 'between');
  assert.ok(plan.until - now >= 45e3 && plan.until - now <= 90e3);
});

test('a short break every 30-60 records', () => {
  const L = CB.newLedger();
  CB.ensurePacing(L, () => 0);
  assert.strictEqual(L.pacing.shortEvery, 30);
  const kinds = [];
  for (let i = 0; i < 30; i++) kinds.push(CB.planAfterCapture(L, 0, () => 0).kind);
  assert.deepStrictEqual(kinds.slice(0, 29).every((k) => k === 'between'), true);
  assert.strictEqual(kinds[29], 'short');
});

test('classifyError: one record\'s cause sets it aside; the run\'s own cause stops it (PR #224 audit F1/F6/F13/F15)', () => {
  const table = [
    ['Newspapers.com kept asking us to slow down (HTTP 429), so the capture stopped', 'slowdown'],
    ['FamilySearch asked us to slow down (HTTP 429). Wait a few minutes', 'slowdown'],
    ['the Ancestry image service returned HTTP 503', 'slowdown'],
    // The run's own causes: stop.
    ['FamilySearch asked you to sign in (HTTP 401). Sign in to FamilySearch', 'stop'],
    ['FamilySearch asked you to sign in (HTTP 403). Sign in to FamilySearch in this tab', 'stop'],
    ['Newspapers.com showed a security check page', 'stop'],
    ['could not reach FamilySearch - check your internet connection', 'stop'],
    ['the page in the tab changed while this record was being saved', 'stop'],
    ['the download was blocked', 'stop'],
    ['a capture is already saving', 'stop'],
    ['a different member is signed in to Newspapers.com than the one this list was started for', 'stop'],
    // One record's causes: set aside, and go on.
    ['FamilySearch has no record at this address (HTTP 404) - check the page', 'skip'],
    ['Find a Grave has no memorial at this address (HTTP 404): it may have been removed or merged', 'skip'],
    ['the page shows Ancestry record 90001:1000002, not the one queued, so nothing was saved', 'skip'],
    ['the clipping shown is not the one queued (202), so nothing was saved', 'skip'],
    ['the page it opened is not a record page (it may have moved or been removed)', 'skip'],
    ['tick at least one of your clippings', 'skip'],
    ['Newspapers.com: this clipping marks no area on the newspaper page that can be cut out, so nothing is saved ' +
      'automatically.', 'skip'],
    ['FamilySearch will not show this record here (HTTP 403): it is restricted to a FamilySearch center or ' +
      'affiliate library', 'skip'],
    // A memorial page with no memorial on it may be a busy page: once more, never "removed".
    ['this page shows no memorial - it may have been removed or merged into another. Search Find a Grave', 'retry'],
    // Anything else: stop at once, and set aside if the same record is refused again.
    ['Find a Grave refused the memorial (HTTP 403). Reload the page', 'refused'],
    // A site having trouble (any 5xx) is the run's cause, never the record's (D3).
    ['FamilySearch is having trouble (HTTP 500). Try again in a little while', 'stop'],
    ['FamilySearch is having trouble (HTTP 502). Try again in a little while', 'stop'],
    ['something nobody expected', 'refused'],
    ['', 'refused'],
  ];
  for (const [m, want] of table) assert.strictEqual(CB.classifyError(m), want, m);
});

test('an archive-era Newspapers.com queue (numeric order) is never doubled when the list is read again (F3/F7)', () => {
  // The archive copy (0.6.x) stored the order as numbers.
  const old = {
    version: 1, user: 'HartleyResearch', listComplete: false, listCursor: 0,
    items: {
      5: { id: 5, url: 'https://www.newspapers.com/article/x/5/', pageId: 10, created: '2025-01-01', state: 'done' },
      7: { id: 7, url: 'https://www.newspapers.com/article/x/7/', pageId: 10, created: '2025-01-02', state: 'queued' },
    },
    order: [5, 7, 5], log: [],
  };
  const L = CB.repair(JSON.parse(JSON.stringify(old)));
  assert.deepStrictEqual(L.order, ['5', '7']);
  const c = (id) => ({ clipping_id: id, page_id: 10, created: '2025-01-0' + id, url: '/article/x/' + id + '/',
    user_username: 'HartleyResearch' });
  assert.strictEqual(CB.addClippings(L, [c(5), c(7), c(9)], 'HartleyResearch'), 1);
  assert.deepStrictEqual(L.order, ['5', '7', '9']);
  CB.addClippings(L, [c(5), c(9)], 'HartleyResearch');
  assert.deepStrictEqual(L.order, ['5', '7', '9']);
  assert.deepStrictEqual(CB.counts(L), { total: 3, done: 1, queued: 2, failed: 0, partial: 0 });
  // A queue never reloaded still never counts twice.
  const raw = JSON.parse(JSON.stringify(old));
  CB.addClippings(raw, [c(9)], 'HartleyResearch');
  assert.deepStrictEqual(raw.order, ['5', '7', '9']);
});

test('saved in part: not done; tried again at the next Start, and counted apart (F2/F8/F14)', () => {
  const L = CB.newLedger();
  CB.addRecords('findagrave', L, [{ memorialId: '900000001' }, { memorialId: '900000002' }]);
  CB.markPartial(L, '900000001', 'b1', '0 photos saved, 3 not saved');
  assert.strictEqual(L.items['900000001'].state, 'partial');
  assert.deepStrictEqual(CB.counts(L), { total: 2, done: 0, queued: 1, failed: 0, partial: 1 });
  // Not again in the same run...
  assert.strictEqual(CB.nextPending(L).key, '900000002');
  CB.markDone(L, '900000002', 'b2');
  assert.strictEqual(CB.nextPending(L), null);
  // ...but at the next Start.
  assert.strictEqual(CB.requeuePartials(L), 1);
  assert.strictEqual(CB.nextPending(L).key, '900000001');
  assert.strictEqual(CB.nextPending(L).again, true);
  // Still in part after MAX_PARTIAL tries: done, saying what is missing.
  CB.markPartial(L, '900000001', 'b3', 'still missing');
  CB.requeuePartials(L);
  CB.markPartial(L, '900000001', 'b4', 'still missing');
  assert.strictEqual(L.items['900000001'].state, 'done');
  assert.match(L.items['900000001'].note, /still incomplete after 3 tries/);
});

test('set aside is never for ever: "Try the set-aside ones again" queues them all again (F9)', () => {
  const L = CB.newLedger();
  CB.addRecords('ancestry', L, [{ dbId: '1', recordId: '2' }, { dbId: '3', recordId: '4' }]);
  CB.markSetAside(L, '1:2', 'not the one queued');
  CB.markRetry(L, '3:4', 'this page shows no memorial');
  assert.strictEqual(L.items['3:4'].state, 'retry');
  CB.markRetry(L, '3:4', 'this page shows no memorial');
  assert.strictEqual(L.items['3:4'].state, 'failed');
  assert.strictEqual(CB.nextPending(L), null);
  assert.strictEqual(CB.requeueSetAside(L), 2);
  assert.strictEqual(L.items['1:2'].state, 'queued');
  assert.strictEqual(L.items['1:2'].tries, 0);
  assert.strictEqual(L.items['1:2'].setAsideBefore, 'not the one queued');
  assert.strictEqual(CB.nextPending(L).key, '1:2');
});

test('the reading copy of a ledger carries no login and says what "done" means', () => {
  const L = CB.newLedger();
  CB.addRecords('familysearch', L, [{ fsId: 'HRT1-CEN1', title: 'Calvin Hartley' }]);
  const body = CB.ledgerFileBody('familysearch', L);
  assert.match(body.note, /^FamilySearch batch download ledger/);
  assert.strictEqual(body.entries.length, 1);
  assert.ok(!JSON.stringify(body).includes(TOKEN));
});

// ── the readers that fill a queue ────────────────────────────────────────────

const ANC_PERSON = '<html><body><h1>Calvin George Hartley<span class="nsi-pills">Seen 1×</span></h1>' +
  '<section id="sourcesSection">' +
  '<a href="/search/collections/90001/records/1000001">1880 United States Federal Census</a>' +
  '<a href="/discoveryui-content/view/2000001:90002">California, U.S., Death Index</a>' +
  '<a href="/interactive/90003/img_0042/3000001">Kansas State Census</a>' +
  '<a href="https://www.ancestry.com/search/collections/90001/records/1000001">again</a>' +
  '<a href="https://www.newspapers.com/article/x/101/">clipping</a>' +
  '<a href="https://www.findagrave.com/memorial/900000001/calvin-george-hartley">grave</a>' +
  '<a href="https://www.findagrave.com/memorial/900000002">grave 2</a>' +
  '</section></body></html>';

test('batchAncPersonSources: the Ancestry records a tree person cites, the rest counted, Seen It badges skipped', () => {
  const r = BS.batchAncPersonSources(parse(ANC_PERSON), 'https://www.ancestry.com/family-tree/person/tree/1/person/2/facts');
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.person, 'Calvin George Hartley');
  assert.deepStrictEqual(r.sources.map((s) => [s.dbId, s.recordId, s.title]), [
    ['90001', '1000001', '1880 United States Federal Census'],
    ['90002', '2000001', 'California, U.S., Death Index'],
    ['90003', '3000001', 'Kansas State Census'],
  ]);
  // The clipping is for the Newspapers.com batch, the gravestones for the
  // Find a Grave batch.
  assert.deepStrictEqual(r.clippings, [{ id: '101', url: 'https://www.newspapers.com/article/x/101/', title: 'clipping' }]);
  assert.deepStrictEqual(r.memorials, [
    { memorialId: '900000001', slug: 'calvin-george-hartley', title: 'grave' },
    { memorialId: '900000002', slug: null, title: 'grave 2' },
  ]);
  assert.deepStrictEqual([r.other, r.otherWhat, r.total], [0, '', 6]);
});

function fsService(answers) {
  const calls = [];
  return {
    calls,
    fetch: async (url, init) => {
      calls.push({ url, auth: !!(init.headers && init.headers.Authorization), credentials: init.credentials });
      const k = Object.keys(answers).find((x) => url.endsWith(x));
      const v = k ? answers[k] : 404;
      if (typeof v === 'number') return { ok: false, status: v, text: async () => '' };
      return { ok: true, status: 200, text: async () => JSON.stringify(v) };
    },
  };
}
const FS_PERSON = 'https://www.familysearch.org/tree/person/details/KWHR-T01';
const FS_SOURCES = {
  '/platform/tree/persons/KWHR-T01/sources': { sourceDescriptions: [
    { about: 'https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN1', titles: [{ value: 'Calvin Hartley, 1880 census' }] },
    { about: 'https://www.familysearch.org/ark:/61903/1:1:hrt1-dth1' },
    { about: 'https://www.findagrave.com/memorial/900000001/calvin-george-hartley', titles: [{ value: 'Grave' }] },
    { about: 'https://example.org/hartleys' },
    { titles: [{ value: 'A note' }] },
  ] },
  '/platform/tree/persons/KWHR-T01': { persons: [{ display: { name: 'Calvin George Hartley' } }] },
};

test('batchFsPersonSources: FamilySearch records among a tree person\'s sources, the login sent to FamilySearch only', async () => {
  const svc = fsService(FS_SOURCES);
  const r = await BS.batchFsPersonSources(FS_PERSON, { fetch: svc.fetch, base: FS_PERSON, token: TOKEN });
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.person, 'Calvin George Hartley');
  assert.deepStrictEqual(r.sources, [
    { fsId: 'HRT1-CEN1', title: 'Calvin Hartley, 1880 census' },
    { fsId: 'HRT1-DTH1', title: '' },
  ]);
  assert.strictEqual(r.other, 2);
  assert.deepStrictEqual(r.unsaved, [{ link: 'https://example.org/hartleys', title: '' }]);
  assert.deepStrictEqual(r.citations, [{ title: 'A note', citation: '' }]);
  assert.strictEqual(svc.calls.length, 2);
  for (const c of svc.calls) {
    assert.match(c.url, /^https:\/\/www\.familysearch\.org\/platform\/tree\/persons\/KWHR-T01/);
    assert.strictEqual(c.auth, true);
  }
  assert.ok(!JSON.stringify(r).includes(TOKEN));
  // Not a tree person: nothing is asked.
  const none = fsService({});
  const no = await BS.batchFsPersonSources('https://www.familysearch.org/search/record/results', {
    fetch: none.fetch, base: FS_PERSON, token: TOKEN });
  assert.strictEqual(no.ok, false);
  assert.strictEqual(none.calls.length, 0);
  // A page that only looks like FamilySearch is not one.
  assert.strictEqual(BS.batchFsPersonPid('https://familysearch.org.evil.example/tree/person/details/KWHR-T01'), null);
});

test('batchFsPersonSources: only a tree site\'s own tree is a family tree citation; a tree on paper is one to check', async () => {
  const read = async (title, citation) => {
    const svc = fsService({ '/platform/tree/persons/KWHR-T01/sources': { sourceDescriptions: [
      { titles: [{ value: title }], citations: [{ value: citation }] }] },
      '/platform/tree/persons/KWHR-T01': {} });
    return (await BS.batchFsPersonSources(FS_PERSON, { fetch: svc.fetch, base: FS_PERSON, token: TOKEN })).citations.length;
  };
  for (const t of ['Ancestry Family Trees', 'Ancestry Family Tree', 'Public Member Trees', 'Ancestry.com, One World Tree (sm)',
    'MyHeritage Family Trees', 'Geni World Family Tree', 'Ancestral File', 'Pedigree Resource File']) {
    assert.strictEqual(await read(t), 0, t);
    assert.strictEqual(await read('', t), 0, 'no title, ' + t);
  }
  for (const t of ['Hartley family tree, drawn by Margaret Cole', 'Family tree in the Hartley Bible', 'The Hartleys of Fairview, p. 12',
    'Private papers of Ethel Hartley', 'Private family tree', 'Obituary of Calvin Hartley, attached to an Ancestry family tree']) {
    assert.strictEqual(await read(t), 1, t);
  }
  assert.strictEqual(await read('Hartley family Bible', 'Pictures posted in Ancestry Public Member Trees'), 1,
    'a title of its own says what it is');
  assert.strictEqual(await read('', 'Obituary of Calvin Hartley, attached to an Ancestry family tree'), 1);
});

test('the kept links: a page saved by hand is known under any spelling of its address, and only its own title goes', () => {
  const TL = require('../src/lib/tree-leads.js');
  const list = (...links) => {
    const S = TL.repair(null);
    TL.add(S, links.map(([link, title]) => ({ person: 'Calvin Hartley', personPage: '', link, title })), Date.now());
    return S;
  };
  const left = (S, link, title) => {
    TL.drop(S, [{ link, title }]);
    return S.links.map((x) => x.title);
  };
  for (const a of ['https://www.example.org/hartleys/', 'http://example.org/hartleys', 'https://example.org/hartleys']) {
    assert.deepStrictEqual(left(list(['https://example.org/hartleys', 'county history']), a, 'The Hartleys'), [], a);
  }
  for (const a of ['https://example.org/hartleys?page=2', 'https://example.org/hartleys#page/2', 'https://example.net/hartleys']) {
    assert.strictEqual(left(list(['https://example.org/hartleys', 'county history']), a, 'county history').length, 1, a);
  }
  const register = [['https://example.org/register', 'page 4'], ['https://example.org/register', 'page 9']];
  assert.deepStrictEqual(left(list(...register), 'https://example.org/register', 'Page  4'), ['page 9']);
  assert.deepStrictEqual(left(list(...register), 'https://example.org/register', 'Fairview register'), ['page 4', 'page 9']);
  // The same page saved twice, or the same change sent again after a lost answer.
  const twice = list(...register);
  left(twice, 'https://example.org/register', 'page 4');
  assert.deepStrictEqual(left(twice, 'https://example.org/register', 'page 4'), ['page 9']);
  assert.deepStrictEqual(left(twice, 'https://example.org/register', 'page 9'), []);
  assert.deepStrictEqual(twice.gone.map((x) => x.title), ['page 4', 'page 9']);
});

test('batchFsPersonSources: long citations are kept whole, page number and all, so two that differ at the end are two', async () => {
  const TL = require('../src/lib/tree-leads.js');
  const long = (end) => ('Fairview church book, ' + 'baptisms and burials, '.repeat(40)).slice(0, 600) + ' ' + end;
  const value = ['page 12', 'page 44'].map(long);
  const svc = fsService({ '/platform/tree/persons/KWHR-T01/sources': { sourceDescriptions: value.concat('x'.repeat(100000)).map((v) => (
    { titles: [{ value: 'Church book' }], citations: [{ value: v }] })) }, '/platform/tree/persons/KWHR-T01': {} });
  const r = await BS.batchFsPersonSources(FS_PERSON, { fetch: svc.fetch, base: FS_PERSON, token: TOKEN });
  const S = TL.repair(null);
  TL.add(S, TL.leadsFromPage(r, FS_PERSON, (s) => s), Date.now());
  assert.deepStrictEqual(S.links.slice(0, 2).map((x) => x.citation), value);
  assert.strictEqual(S.links.length, 3);
  assert.strictEqual(S.links[2].citation.length, 5000, 'a page cannot fill the storage with one citation');
});

test('batchAncPersonSources: a gravestone linked twice is listed once; a Find a Grave page that is no memorial is counted', () => {
  const html = '<html><body><h1>Calvin Hartley</h1><section id="sourcesSection">' +
    '<a href="https://www.findagrave.com/memorial/900000001/calvin-george-hartley">grave</a>' +
    '<a href="https://www.findagrave.com/memorial/900000001">the same grave</a>' +
    '<a href="https://www.findagrave.com/cemetery/55/hartley-cemetery">cemetery</a>' +
    '<a href="https://findagrave.com.evil.example/memorial/900000009">not the site</a>' +
    '<a href="https://www.findagrave.com/memorial/0">no memorial</a>' +
    '</section></body></html>';
  const r = BS.batchAncPersonSources(parse(html), 'https://www.ancestry.com/family-tree/person/tree/1/person/2/facts');
  assert.deepStrictEqual(r.memorials.map((m) => m.memorialId), ['900000001']);
  assert.deepStrictEqual([r.other, r.otherWhat],
    [3, 'links to findagrave.com (2), links to findagrave.com.evil.example']);
  assert.deepStrictEqual(r.unsaved.map((x) => x.title), ['cemetery', 'not the site', 'no memorial']);
});

test('memorial number 0 is no memorial: no reader lists it for the Find a Grave batch', async () => {
  const url = 'https://www.findagrave.com/memorial/0';
  const f = await BS.batchFagLinks(parse('<html><a href="' + url + '">x</a></html>'),
    'https://www.findagrave.com/memorial/search', null);
  assert.deepStrictEqual(f.sources, []);
  const svc = fsService({ '/platform/tree/persons/KWHR-T01/sources': { sourceDescriptions: [{ about: url }] },
    '/platform/tree/persons/KWHR-T01': {} });
  const r = await BS.batchFsPersonSources(FS_PERSON, { fetch: svc.fetch, base: FS_PERSON, token: TOKEN });
  assert.deepStrictEqual([r.memorials, r.other], [[], 1]);
});

test('batchFsPersonSources: the gravestones, Ancestry records and clippings among a tree person\'s sources are listed for their queues', async () => {
  const about = (url, title) => (title ? { about: url, titles: [{ value: title }] } : { about: url });
  const svc = fsService({
    '/platform/tree/persons/KWHR-T01/sources': { sourceDescriptions: [
      about('https://www.findagrave.com/memorial/900000001/calvin-george-hartley', 'Grave'),
      about('https://www.findagrave.com/memorial/900000001'),
      about('https://www.ancestry.com/search/collections/90001/records/1000001', '1880 census'),
      about('https://www.ancestry.com/discoveryui-content/view/2000001:90002', 'Death index'),
      about('https://www.ancestry.com/interactive/90003/img_0042/3000001'),
      about('https://search.ancestry.com/cgi-bin/sse.dll?dbid=90004&h=4000001&indiv=try'),
      about('https://www.ancestry.com/search/collections/90001/records/1000001'),
      about('https://www.newspapers.com/article/x/101/', 'Barn raising'),
      about('https://www.newspapers.com/clip/101/x/'),
      // None of these is one a queue can open.
      about('https://www.ancestry.co.uk/search/collections/90001/records/1000009'),
      about('https://www.ancestry.com/family-tree/person/tree/1/person/2/facts'),
      about('https://www.newspapers.com/image/555/'),
      about('https://www.findagrave.com/cemetery/55/hartley-cemetery'),
      about('https://www.familysearch.org/ark:/61903/3:2:77T3-ZZZZ'),
    ] },
    '/platform/tree/persons/KWHR-T01': FS_SOURCES['/platform/tree/persons/KWHR-T01'],
  });
  const r = await BS.batchFsPersonSources(FS_PERSON, { fetch: svc.fetch, base: FS_PERSON, token: TOKEN });
  assert.deepStrictEqual(r.sources, []);
  assert.deepStrictEqual(r.memorials, [{ memorialId: '900000001', slug: 'calvin-george-hartley', title: 'Grave' }]);
  assert.deepStrictEqual(r.ancestry, [
    { dbId: '90001', recordId: '1000001', title: '1880 census' },
    { dbId: '90002', recordId: '2000001', title: 'Death index' },
    { dbId: '90003', recordId: '3000001', title: '' },
    { dbId: '90004', recordId: '4000001', title: '' },
  ]);
  assert.deepStrictEqual(r.clippings, [{ id: '101', url: 'https://www.newspapers.com/article/x/101/', title: 'Barn raising' }]);
  assert.deepStrictEqual([r.other, r.otherWhat], [5,
    'links to ancestry.co.uk, links to ancestry.com, links to newspapers.com, links to findagrave.com, ' +
    'links to familysearch.org']);
  assert.strictEqual(svc.calls.length, 2, 'no link is followed');
});

test('batchFsPersonSources: a deed or tax-list film image is listed for the queue; one opened from an indexed record is that record', async () => {
  const FS = 'https://www.familysearch.org/ark:/61903/';
  const about = (url, title) => (title ? { about: url, titles: [{ value: title }] } : { about: url });
  const svc = fsService({
    '/platform/tree/persons/KWHR-T01/sources': { sourceDescriptions: [
      about(FS + '3:1:3qs7-l9zz-zzz1?i=41&cat=123456', 'Fairview deed book, 1871'),
      about('https://familysearch.org/ark:/61903/3:1:3QS7-L9ZZ-ZZZ1'), // the same image again
      about(FS + '3:1:3QS7-L9ZZ-ZZZ2'),
      // The image viewer opened from an indexed record: that record, however its address is written.
      about(FS + '3:1:3QS7-L9ZZ-ZZZ3?view=index&personArk=%2Fark%3A%2F61903%2F1%3A1%3AHRT1-CEN1&action=view', '1880 census'),
      about(FS + '3:1:3QS7-L9ZZ-ZZZ4?personArk=/ark:/61903/1:1:HRT1-DTH1'),
      // Malformed, or not FamilySearch's: named as not queued, never guessed at.
      about(FS + '3:1:'),
      about(FS + '3:1:3QS7'),
      about(FS + '3:1:3QS7-L9ZZ-'),
      about(FS + '3:1:3QS7-L9ZZ-ZZZ5/other'),
      about('https://familysearch.org.evil.example/ark:/61903/3:1:3QS7-L9ZZ-ZZZ6'),
      about('https://example.org/?u=' + FS + '3:1:3QS7-L9ZZ-ZZZ7'),
    ] },
    '/platform/tree/persons/KWHR-T01': FS_SOURCES['/platform/tree/persons/KWHR-T01'],
  });
  const r = await BS.batchFsPersonSources(FS_PERSON, { fetch: svc.fetch, base: FS_PERSON, token: TOKEN });
  assert.strictEqual(r.person, 'Calvin George Hartley');
  assert.deepStrictEqual(r.filmImages, [
    { imageId: '3QS7-L9ZZ-ZZZ1', title: 'Fairview deed book, 1871' },
    { imageId: '3QS7-L9ZZ-ZZZ2', title: '' },
  ]);
  assert.deepStrictEqual(r.sources, [{ fsId: 'HRT1-CEN1', title: '1880 census' }, { fsId: 'HRT1-DTH1', title: '' }]);
  assert.deepStrictEqual([r.other, r.otherWhat],
    [6, 'links to familysearch.org (4), links to familysearch.org.evil.example, links to example.org']);
  assert.strictEqual(svc.calls.length, 2, 'no image is opened or asked about');
});

test('a film image and a record in the FamilySearch queue are two items, even under one id, and neither is queued twice', () => {
  const L = CB.newLedger();
  const image = { imageId: 'abcd-123', title: 'Fairview deed book', persons: ['Calvin Hartley'], foundFor: ['Calvin Hartley'] };
  assert.strictEqual(CB.addRecords('familysearch', L, [{ fsId: 'ABCD-123' }, image, { imageId: 'ABCD-123' },
    { fsId: 'abcd-123' }], 'test'), 2);
  assert.deepStrictEqual(L.order, ['ABCD-123', 'fsimg:ABCD-123']);
  const [rec, img] = L.order.map((k) => L.items[k]);
  assert.deepStrictEqual([rec.fsId, rec.imageId, rec.url],
    ['ABCD-123', undefined, 'https://www.familysearch.org/ark:/61903/1:1:ABCD-123']);
  assert.deepStrictEqual([img.fsId, img.imageId, img.url, img.persons, img.foundFor],
    [undefined, 'ABCD-123', 'https://www.familysearch.org/ark:/61903/3:1:ABCD-123', ['Calvin Hartley'], ['Calvin Hartley']]);
  const S = CB.SITES.familysearch;
  assert.deepStrictEqual([S.keyOf(rec), S.seenIt(rec), S.captureKey(rec)], ['ABCD-123', 'fsrec:ABCD-123', 'fsrec:ABCD-123']);
  assert.deepStrictEqual([S.keyOf(img), S.seenIt(img), S.captureKey(img)],
    ['fsimg:ABCD-123', 'fsimg:ABCD-123', 'fsimg:ABCD-123']);
  // A malformed image id never becomes an address.
  for (const id of ['', '3QS7', '3QS7-L9ZZ/x', '../1:1:ABCD-123', 'ABCD-123?x=1']) assert.strictEqual(S.keyOf({ imageId: id }), null, id);
  // One saved stays saved when it is found again.
  CB.markDone(L, 'fsimg:ABCD-123', 'deed-bundle');
  assert.strictEqual(CB.addRecords('familysearch', L, [image]), 0);
  assert.deepStrictEqual([L.items['fsimg:ABCD-123'].state, L.items['ABCD-123'].state], ['done', 'queued']);
});

test('a FamilySearch film image that shows no image page, or could not be read, never stops the whole batch', () => {
  assert.strictEqual(CB.classifyError('the page it opened is not a film image page (it may have moved or been removed)'), 'skip');
  assert.strictEqual(CB.classifyError('could not read the FamilySearch image'), 'retry');
});

test('batchFagLinks: the memorial first, then the ones it links to; on FamilySearch the login stays with FamilySearch', async () => {
  const page = 'https://www.findagrave.com/memorial/900000001/calvin-george-hartley';
  const r = await BS.batchFagLinks(parse(fs.readFileSync(path.join(SAMPLES, 'findagrave-memorial.html'), 'utf8')), page, null);
  assert.strictEqual(r.person, 'Calvin George Hartley');
  assert.deepStrictEqual(r.sources.map((s) => s.memorialId), ['900000001', '900000004', '900000002', '900000003']);
  // On an Ancestry person page: its web links, nothing fetched.
  const a = await BS.batchFagLinks(parse(ANC_PERSON), 'https://www.ancestry.com/family-tree/person/tree/1/person/2/facts', null);
  assert.deepStrictEqual(a.sources.map((s) => [s.memorialId, s.slug]), [['900000001', 'calvin-george-hartley'], ['900000002', null]]);
  // A FamilySearch tree person: the memorials among the sources.
  const svc = fsService(FS_SOURCES);
  const f = await BS.batchFagLinks(parse('<html><h1>Calvin</h1></html>'), FS_PERSON, { fetch: svc.fetch, base: FS_PERSON, token: TOKEN });
  assert.deepStrictEqual(f.sources.map((s) => s.memorialId), ['900000001']);
  assert.ok(svc.calls.every((c) => /^https:\/\/www\.familysearch\.org\//.test(c.url) && c.auth));
});

test('batchNpClippingsList: her own list, from Newspapers.com only; a 429 is a "slow down"', async () => {
  const calls = [];
  const fetch = async (url, init) => {
    calls.push({ url, init });
    return { ok: true, status: 200, json: async () => ({ clippings: [{ clipping_id: 1 }], next_cursor_mark: 24, more_results: true }) };
  };
  const base = 'https://www.newspapers.com/clippings/my-clippings/';
  const r = await BS.batchNpClippingsList(0, 'HartleyResearch', { fetch, base });
  assert.deepStrictEqual([r.ok, r.user, r.nextCursor, r.more, r.clippings.length], [true, 'HartleyResearch', 24, true, 1]);
  assert.strictEqual(calls[0].url, 'https://www.newspapers.com/api/clipping/list?user=HartleyResearch&visibility=all' +
    '&count=24&cursor_mark=0&product_id=1');
  assert.strictEqual(calls[0].init.credentials, 'same-origin');
  // Not on Newspapers.com, or nobody signed in: nothing is asked.
  for (const [b, u] of [['https://newspapers.com.evil.example/x', 'HartleyResearch'], ['http://www.newspapers.com/', 'HartleyResearch'],
    [base, null]]) {
    const before = calls.length;
    const no = await BS.batchNpClippingsList(0, u, { fetch, base: b });
    assert.strictEqual(no.ok, false);
    assert.strictEqual(calls.length, before);
  }
  const slow = await BS.batchNpClippingsList(0, 'HartleyResearch', { base, fetch: async () => ({ ok: false, status: 429 }) });
  assert.strictEqual(CB.classifyError(slow.error), 'slowdown');
  const refused = await BS.batchNpClippingsList(0, 'HartleyResearch', { base, fetch: async () => ({ ok: false, status: 403 }) });
  // Stops the run, and never counts against a record: her clippings list is
  // no record, and its 403 says to sign in (PR #224 X1 correction).
  assert.ok(['stop', 'refused'].includes(CB.classifyError(refused.error)));
  assert.deepStrictEqual(CB.stopRule(refused.error), { counts: false });
});

test('batchNpUsername: who is signed in, from the page\'s own data', () => {
  assert.strictEqual(BS.batchNpUsername('1:{"user":{"id":7,"username":"HartleyResearch","x":{"y":1}}}'), 'HartleyResearch');
  assert.strictEqual(BS.batchNpUsername('nothing here'), null);
});

// ── PR #224 Codex 4504294850: each page reader only in its own context ──────

test('Codex 4504294850: a record page (no sources list) is not a person\'s sources - nothing is read from it', async () => {
  const census = parse(fs.readFileSync(path.join(SAMPLES, 'ancestry-record-census.html'), 'utf8'));
  const url = 'https://www.ancestry.com/search/collections/90001/records/1000001';
  const r = BS.batchAncPersonSources(census, url);
  assert.deepStrictEqual([r.ok, r.sectionFound, r.sources.length, r.total], [true, false, 0, 0]);
  // Find a Grave links on an Ancestry page: only from the sources list too.
  const page = parse('<html><h1>Calvin Hartley</h1><div class="hints"><a href="https://www.findagrave.com/memorial/900000009">' +
    'A hint</a></div></html>');
  const f = await BS.batchFagLinks(page, url, null);
  assert.deepStrictEqual([f.sectionFound, f.sources.length], [false, 0]);
  // ...and on FamilySearch, the person's own sources only, never the page's links.
  const fsPage = parse('<html><h1>Calvin</h1><a href="https://www.findagrave.com/memorial/900000009">a hint</a></html>');
  const g = await BS.batchFagLinks(fsPage, 'https://www.familysearch.org/search/record/results', null);
  assert.deepStrictEqual([g.sectionFound, g.sources.length], [false, 0]);
  // Anywhere else, nothing.
  const h = await BS.batchFagLinks(parse(ANC_PERSON), 'https://blog.example.org/hartleys', null);
  assert.strictEqual(h.sources.length, 0);
});

test('Codex 4504294846: a FamilySearch "slow down" while sources are read is said, not lost', async () => {
  const slow = fsService({ '/platform/tree/persons/KWHR-T01/sources': 429 });
  const r = await BS.batchFsPersonSources(FS_PERSON, { fetch: slow.fetch, base: FS_PERSON, token: TOKEN });
  assert.deepStrictEqual([r.ok, r.slowDown], [false, true]);
  const busy = fsService({ '/platform/tree/persons/KWHR-T01/sources': 503 });
  const f = await BS.batchFagLinks(parse('<html><h1>Calvin</h1></html>'), FS_PERSON, { fetch: busy.fetch, base: FS_PERSON, token: TOKEN });
  assert.strictEqual(f.slowDown, true);
  const named = fsService(Object.assign({}, FS_SOURCES, { '/platform/tree/persons/KWHR-T01': 429 }));
  const n = await BS.batchFsPersonSources(FS_PERSON, { fetch: named.fetch, base: FS_PERSON, token: TOKEN });
  assert.deepStrictEqual([n.ok, n.slowDown, n.sources.length], [true, true, 2]);
});

test('Codex 4504508005: a clippings list that breaks off is said to pass; one that is not JSON is something else', async () => {
  const base = 'https://www.newspapers.com/clippings/my-clippings/';
  const cut = await BS.batchNpClippingsList(0, 'HartleyResearch', { base,
    fetch: async () => ({ ok: true, status: 200, json: async () => { throw new TypeError('network error'); } }) });
  assert.deepStrictEqual([cut.ok, cut.transient], [false, true]);
  assert.strictEqual(CB.classifyError(cut.error), 'stop');
  const odd = await BS.batchNpClippingsList(0, 'HartleyResearch', { base,
    fetch: async () => ({ ok: true, status: 200, json: async () => { throw new SyntaxError('Unexpected token <'); } }) });
  assert.deepStrictEqual([odd.ok, !!odd.transient], [false, false]);
  for (const m of ['Failed to fetch', 'NetworkError when attempting to fetch resource.', 'Load failed']) {
    assert.strictEqual(CB.classifyError(m), 'stop', m);
  }
});

test('third audit M1, X1: every stop cause is sorted on the cause - RUN causes never count, RECORD and unforeseen causes do', () => {
  const RUN = { counts: false };
  const TROUBLE = { counts: true, max: CB.MAX_TROUBLE_TRIES, trouble: true };
  const FAULT = { counts: true, max: CB.MAX_TRIES, trouble: false };
  const UNFORESEEN = { counts: true, max: CB.MAX_TROUBLE_TRIES, trouble: false };
  const SIGN_IN = { counts: false, signIn: true };
  const NP = (cause) => 'Newspapers.com: automatic saving is not available here: ' + cause +
    '. Reload the page and open the panel again, or drop in a file.';
  const table = [
    ['could not reach FamilySearch - check your internet connection, then press Capture again', RUN],
    ['the connection broke off (Failed to fetch) - press Capture again later', RUN],
    ['Failed to fetch', RUN],
    ['the download was blocked', RUN],
    ['download interrupted: NETWORK_FAILED', RUN],
    ['the page in the tab changed while this record was being saved, so nothing was saved', RUN],
    ['the batch’s tab was closed', RUN],
    ['a capture is already saving', RUN],
    ['a different member is signed in to Newspapers.com than the one this list was started for', RUN],
    ['FamilySearch asked you to sign in (HTTP 401). Sign in to FamilySearch', RUN],
    ['Ancestry asked us to slow down (HTTP 429)', RUN],
    ['FamilySearch asked you to sign in (HTTP 403). Sign in to FamilySearch in this tab, reload the page, then press Capture again', RUN],
    ['Newspapers.com asked us to slow down (HTTP 503)', RUN],
    ['Still reading your clippings on this Newspapers.com page - wait a moment, then press Capture again.', RUN],
    ['a file was dropped into the panel while the batch ran, so nothing was saved', RUN],
    [NP('could not reach Newspapers.com for your clippings list - check your internet connection'), RUN],
    // X1: the advice after a cause never decides it - "open the panel again".
    [NP('the capture add-on could not read this record (TypeError: x is undefined) - a fault in the add-on, not the site'), FAULT],
    [NP('Newspapers.com would not send your clippings list (HTTP 500)'), TROUBLE],
    [NP('the page data does not match this address'), UNFORESEEN],
    // X1 correction, fifth audit Y1: a 401/403 for HER OWN clippings list never
    // counts. One that points at signing in or subscribing - in its words or its
    // advice - counts for nothing yet: `signIn`, and the batch asks the next
    // record whose it is. A bare 403 for one record is the site refusing it.
    ['Newspapers.com refused your clippings list (HTTP 403) - sign in and reload the page', RUN],
    ['Ancestry refused (HTTP 403) - sign in on this page, or the collection may not allow downloads', SIGN_IN],
    ['Newspapers.com refused the page image (HTTP 403). Reload the page (its image pass lasts a day) and check you are signed in', SIGN_IN],
    [NP('Newspapers.com refused the list of clippings on this page (HTTP 403: you may need to sign in, or your subscription may not cover this paper)'), SIGN_IN],
    ['this paper is not in your subscription (HTTP 403)', SIGN_IN],
    [NP('Newspapers.com would not send the list of clippings on this page (HTTP 403)'), FAULT],
    ['Newspapers.com refused the page image (HTTP 403)', FAULT],
    // X1: a cause nobody foresaw counts, after MAX_TROUBLE_TRIES Starts.
    ['something nobody expected', UNFORESEEN],
    ['could not read the page (https://www.newspapers.com/article/x/1/)', UNFORESEEN],
    ['', UNFORESEEN],
    ['FamilySearch is having trouble (HTTP 500). Try again in a little while', TROUBLE],
    ['Ancestry answered with a busy or error page ("502 Bad Gateway")', TROUBLE],
    ['the page did not answer (The message port closed before a response was received.). Reload it and press Capture again', TROUBLE],
    ['the capture add-on could not read this record (TypeError: x is undefined) - a fault in the add-on, not the site', FAULT],
    ['Find a Grave refused the memorial (HTTP 403). Reload the page', FAULT],
  ];
  for (const [m, want] of table) assert.deepStrictEqual(CB.stopRule(m), want, m);
  // The cause is what is left once the advice after it is taken off.
  assert.strictEqual(CB.causeOf(NP('could not re-read this page')), 'Newspapers.com: automatic saving is not available here: could not re-read this page');
  assert.strictEqual(CB.causeOf('FamilySearch is having trouble (HTTP 502). Try again in a little while'), 'FamilySearch is having trouble (HTTP 502)');
  assert.strictEqual(CB.MAX_TRIES, 2);
  assert.strictEqual(CB.MAX_TROUBLE_TRIES, 3);
});

// ── the one writer (lib/batch-store.js) ──────────────────────────────────────

const clone = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));
// chrome.storage.local as the service worker sees it, kept as JSON. `fault`
// makes the browser refuse: fault(op, key) answers its reason, or null.
function memory(init) {
  const m = { data: clone(init || {}), fault: null, writes: 0 };
  const refuse = (op, key) => {
    const why = m.fault && m.fault(op, key);
    if (why) throw new Error(why);
  };
  m.deps = {
    captureBatch: CB,
    treeLeads: require('../src/lib/tree-leads.js'),
    get: async (k) => { refuse('get', k); return clone(m.data[k]); },
    set: async (o) => { for (const k of Object.keys(o)) refuse('set', k); m.writes++; Object.assign(m.data, clone(o)); },
    remove: async (k) => { refuse('set', k); delete m.data[k]; },
  };
  return m;
}
let ids = 0;
const intent = (site, ops, id) => ({ type: 'fha-batch', id: id || 'w.' + ++ids, site, ops });
const anc = (dbId, recordId, persons) => ({ dbId, recordId, persons: persons || [] });

test('one writer: what two windows ask for at the same moment is all kept - two imports and a record saved by hand', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  const answers = await Promise.all([
    store.handle(intent('ancestry', [['addRecords', [anc('90001', '1000001', ['Calvin Hartley'])], 'file: a.ged', 'a.ged']])),
    store.handle(intent('ancestry', [['addRecords', [anc('90002', '2000001', ['Ethel Hartley'])], 'file: b.ged', 'b.ged']])),
    store.handle(intent('ancestry', [['manual', { ok: true, site: 'ancestry', bundle: 'harriet-bundle',
      record: { dbId: '90001', recordId: '1000002', name: 'Harriet Hartley' } }]])),
  ]);
  assert.ok(answers.every((a) => a.ok));
  const L = mem.data.ancBatchLedger;
  assert.deepStrictEqual(L.order, ['90001:1000001', '90002:2000001', '90001:1000002']);
  assert.strictEqual(L.items['90001:1000002'].state, 'done');
  assert.strictEqual(L.items['90001:1000002'].note, 'saved by hand');
  // Each answer is the ledger as stored once that change was made.
  assert.deepStrictEqual(answers[2].L.order, L.order);
  assert.ok(!('applied' in answers[2].L), 'the ids of applied changes stay in the service worker');
});

test('one writer: a change asked for again - its answer lost when the service worker stopped - is made once, even after a restart', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  await store.handle(intent('ancestry', [['addRecords', [anc('90001', '1000001')], 'test']]));
  const ask = intent('ancestry', [['markRefused', '90001:1000001']], 'panel-1.7');
  const first = await store.handle(ask);
  const again = await store.handle(clone(ask));
  assert.deepStrictEqual([first.results, again.results, !!again.again], [[1], [1], true]);
  // The browser stops the service worker and starts it again: the ids are
  // kept with the ledger, written with the change they record.
  const restarted = STORE.create(mem.deps);
  const third = await restarted.handle(clone(ask));
  assert.deepStrictEqual(third.results, [1]);
  assert.strictEqual(mem.data.ancBatchLedger.items['90001:1000001'].stops, 1);
  // A new change is made.
  assert.deepStrictEqual((await restarted.handle(intent('ancestry', [['markRefused', '90001:1000001']]))).results, [2]);
  // Only the last few dozen ids are kept.
  for (let i = 0; i < STORE.APPLIED_MAX + 5; i++) await restarted.handle(intent('ancestry', [['log', 'line ' + i]]));
  assert.strictEqual(mem.data.ancBatchLedger.applied.length, STORE.APPLIED_MAX);
});

test('one writer: every change to the set-aside records that name a person says the kept list changed, and no other does', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  const KEY = '90001:1000001';
  const listed = async (ops, id) => !!(await store.handle(intent('ancestry', ops, id))).leads;
  const aside = [['markSetAside', KEY, 'the page shows no record']];
  assert.strictEqual(await listed([['addRecords', [anc('90001', '1000001')], 'test']]), false);
  assert.strictEqual(await listed(aside), false, 'set aside for nobody: not in the list');
  assert.strictEqual(await listed([['addRecords', [anc('90001', '1000001', ['Calvin Hartley'])], 'test']]), true, 'now it names a person');
  assert.strictEqual(await listed([['log', 'x']]), false);
  assert.strictEqual(await listed([['get']]), false);
  for (const leave of [['requeueSetAside'], ['clearUnsaved', [KEY]], ['markSavedElsewhere', [[KEY, 'b', null]], 'a log'],
    ['markDone', KEY, 'b', null],
    ['manual', { ok: true, site: 'ancestry', bundle: 'b', record: { dbId: '90001', recordId: '1000001' } }]]) {
    delete mem.data.ancBatchLedger;
    await listed([['addRecords', [anc('90001', '1000001', ['Calvin Hartley'])], 'test']]);
    assert.strictEqual(await listed(aside, 'aside.' + leave[0]), true);
    assert.strictEqual(await listed(aside, 'aside.' + leave[0]), true, 'asked again after a lost answer, it still says so');
    assert.strictEqual(await listed([leave]), true, leave[0]);
  }
});

test('one writer: a "slow down" break another window recorded is never shortened by a run\'s gap, nor erased when a run ends', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  const [plan] = (await store.handle(intent('familysearch', [['rateLimit']]))).results;
  assert.strictEqual(plan.kind, 'ratelimit');
  const pacing = clone(mem.data.fsBatchLedger.pacing);
  // A run's ordinary gap after a capture: the break stands, whole, and its
  // count of slow-downs in a row is not reset.
  const [gap] = (await store.handle(intent('familysearch', [['afterCapture']]))).results;
  assert.deepStrictEqual(gap, { kind: 'ratelimit', until: plan.until });
  assert.deepStrictEqual(mem.data.fsBatchLedger.pacing, pacing);
  // A run ending keeps it too.
  await store.handle(intent('familysearch', [['clearGap']]));
  assert.strictEqual(mem.data.fsBatchLedger.pacing.resumeAt, plan.until);
  // An ordinary gap is dropped when a run ends; a break already ahead is not
  // counted twice by a run stopping on it.
  const other = memory({ fsBatchLedger: { version: 1, items: {}, order: [], log: [],
    pacing: { sinceShort: 1, shortEvery: 40, rateEvents: 0, resumeAt: Date.now() + 60e3, resumeReason: 'between' } } });
  const s2 = STORE.create(other.deps);
  await s2.handle(intent('familysearch', [['clearGap']]));
  assert.strictEqual(other.data.fsBatchLedger.pacing.resumeAt, 0);
  await s2.handle(intent('familysearch', [['rateLimit']]));
  assert.deepStrictEqual((await s2.handle(intent('familysearch', [['rateLimit', { unlessAhead: true }]]))).results, [null]);
  assert.strictEqual(other.data.fsBatchLedger.pacing.rateEvents, 1);
});

test('one writer: the slow-down count - a clean capture starts it again, a slow-down after it counts, the third gets the long break', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  const P = () => mem.data.ancBatchLedger.pacing;
  await store.handle(intent('ancestry', [['start'], ['rateLimit']]));
  assert.strictEqual(P().rateEvents, 1);
  // The break passes; a clean capture starts the count again.
  mem.data.ancBatchLedger.pacing.resumeAt = Date.now() - 1;
  await store.handle(intent('ancestry', [['afterCapture']]));
  assert.strictEqual(P().rateEvents, 0);
  await store.handle(intent('ancestry', [['rateLimit']]));
  await store.handle(intent('ancestry', [['rateLimit']]));
  const [third] = (await store.handle(intent('ancestry', [['rateLimit']]))).results;
  assert.deepStrictEqual([third.kind, P().rateEvents, P().resumeAt], ['long', 0, third.until]);
});

test('one writer: "Read my clippings list again" makes a list page already on its way stale - the list is read again from its start', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  const clip = (id) => ({ clipping_id: id, page_id: 5550001, url: '/article/x/' + id + '/', user_username: 'HartleyResearch' });
  await store.handle(intent('newspapers', [['listPage', { epoch: 0, user: 'HartleyResearch', clippings: [clip(101)],
    nextCursor: 24, more: true }]]));
  assert.deepStrictEqual([mem.data.npBatchLedger.listCursor, mem.data.npBatchLedger.listComplete], [24, false]);
  // Another window: read the list again. The page asked for before it is dropped.
  await store.handle(intent('newspapers', [['relist']]));
  const [late] = (await store.handle(intent('newspapers', [['listPage', { epoch: 0, user: 'HartleyResearch',
    clippings: [clip(202)], nextCursor: null, more: false }]]))).results;
  assert.deepStrictEqual(late, { stale: true });
  const L = mem.data.npBatchLedger;
  assert.deepStrictEqual([L.listCursor, L.listComplete, L.user, L.listEpoch], [0, false, null, 1]);
  const [fresh] = (await store.handle(intent('newspapers', [['listPage', { epoch: 1, user: 'HartleyResearch',
    clippings: [clip(101), clip(202)], nextCursor: null, more: false }]]))).results;
  assert.deepStrictEqual([fresh.added, fresh.complete, mem.data.npBatchLedger.order], [1, true, ['101', '202']]);
});

test('an owner upgrading from 0.8.0 loses nothing: the ledger loads as stored, its old stamps decide nothing, and a change touches only its own entry', async () => {
  // As 0.8.0 left it: stamps on every entry, the pacing and the list.
  const T = Date.now() + 10 * 60 * 1000; // a clock that ran ahead
  const v080 = {
    version: 1, created: '2026-11-01T00:00:00.000Z',
    items: {
      101: { id: 101, url: 'https://www.newspapers.com/article/x/101/', pageId: 5550001, title: 'Obituary', state: 'done',
        bundle: 'obit-bundle', doneAt: '2026-11-02T00:00:00.000Z', tries: 0, stops: 0, stateAt: T },
      202: { id: 202, url: 'https://www.newspapers.com/article/x/202/', pageId: 5550001, title: 'Wedding', state: 'partial',
        bundle: 'wed-bundle', note: 'saved without all of its image', partialTries: 1, tries: 0, stateAt: T },
      303: { id: 303, url: 'https://www.newspapers.com/article/x/303/', pageId: 5550002, title: 'Reunion', state: 'failed',
        lastError: 'Newspapers.com would not give this clipping - your subscription may not cover this paper',
        ownRefusal: true, stops: 2, tries: 1, stateAt: T, setAsideBefore: null },
      404: { id: 404, url: 'https://www.newspapers.com/article/x/404/', pageId: 5550002, title: 'Notice', state: 'queued',
        stops: 1, tries: 0, stateAt: T },
    },
    order: ['101', '202', '303', '404'],
    pacing: { sinceShort: 7, shortEvery: 44, rateEvents: 1, rateAt: T, resumeAt: 0, resumeReason: 'between' },
    log: ['2026-11-02T00:00:00.000Z  done 101 -> obit-bundle'],
    listComplete: true, listCursor: 96, user: 'HartleyResearch', listAt: T,
  };
  const mem = memory({ npBatchLedger: v080, batchLease: { owner: 'old-window', token: 'old-window.x', site: 'ancestry',
    until: Date.now() - 1 } });
  const store = STORE.create(mem.deps);
  const got = await store.handle(intent('newspapers', [['get']]));
  assert.deepStrictEqual(got.L, v080);
  assert.strictEqual(mem.writes, 0, 'reading wrote');
  // "Try the set-aside ones again", though the old entry's stamp is later than now.
  const [n] = (await store.handle(intent('newspapers', [['requeueSetAside']]))).results;
  assert.strictEqual(n, 1);
  const L = mem.data.npBatchLedger;
  assert.strictEqual(L.items['303'].state, 'queued');
  for (const k of ['101', '202', '404']) assert.deepStrictEqual(L.items[k], v080.items[k], k + ' changed');
  assert.deepStrictEqual([L.pacing, L.listComplete, L.listCursor, L.user, L.order],
    [v080.pacing, true, 96, 'HartleyResearch', v080.order]);
  // The lease 0.8.0 left behind (run out) holds nothing up.
  assert.ok((await store.handle({ type: 'fha-batch-lease', action: 'claim', owner: 'me', site: 'newspapers' })).ok);
});

test('one writer: the run lease - one batch at a time, however many Starts are pressed together', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  const lease = (action, owner, site) => store.handle({ type: 'fha-batch-lease', action, owner, site });
  const claims = await Promise.all(['a', 'b', 'c'].map((w) => lease('claim', w, 'ancestry')));
  assert.deepStrictEqual(claims.map((c) => c.ok), [true, false, false]);
  assert.strictEqual(claims[1].lease.owner, 'a');
  assert.deepStrictEqual(await lease('renew', 'a', 'ancestry'), { ok: true });
  const lost = await lease('renew', 'b', 'ancestry');
  assert.deepStrictEqual([lost.ok, lost.lost], [false, true]);
  await lease('release', 'b');
  assert.strictEqual(mem.data.batchLease.owner, 'a', 'another window let this one\'s lease go');
  await lease('release', 'a');
  assert.strictEqual(mem.data.batchLease, undefined);
  // A lease run out (its service worker stopped, its panel gone) holds nothing up.
  mem.data.batchLease = { owner: 'gone', site: 'ancestry', until: Date.now() - 1 };
  assert.ok((await lease('claim', 'b', 'ancestry')).ok);
});

test('one writer: storage the browser refuses is said, never taken for an empty queue, and nothing half-done is kept', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  await store.handle(intent('ancestry', [['addRecords', [anc('90001', '1000001')], 'test']]));
  const before = clone(mem.data.ancBatchLedger);
  mem.fault = (op) => (op === 'get' ? 'the profile is locked' : null);
  const r = await store.handle(intent('ancestry', [['addRecords', [anc('90002', '2000001')], 'test']]));
  assert.deepStrictEqual([r.ok, r.storage, r.what, r.error], [false, true, 'read', 'the profile is locked']);
  mem.fault = (op) => (op === 'set' ? 'QUOTA_BYTES quota exceeded' : null);
  const w = await store.handle(intent('ancestry', [['markDone', '90001:1000001', 'b']]));
  assert.deepStrictEqual([w.ok, w.what, w.error], [false, 'save', 'QUOTA_BYTES quota exceeded']);
  assert.deepStrictEqual(mem.data.ancBatchLedger, before);
  // Nothing it does not know is ever applied, and nothing is written for it.
  mem.fault = null;
  assert.strictEqual((await store.handle(intent('ancestry', [['markDone', '90001:1000001', 'b'], ['deleteEverything']]))).ok, false);
  assert.strictEqual((await store.handle(intent('elsewhere', [['get']]))).ok, false);
  assert.deepStrictEqual(mem.data.ancBatchLedger, before);
});

// ── PR #231: every rule the deleted merge carried, kept by the one writer ───

test('Codex 4505299723: four slow-downs in a row - the fourth is counted, and never cuts the long break to half an hour', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  const slow = async () => (await store.handle(intent('ancestry', [['rateLimit']]))).results[0];
  const first = await slow();
  const second = await slow();
  assert.strictEqual(second.until, Math.max(first.until, second.until), 'the second shortened the first break');
  const third = await slow();
  assert.strictEqual(third.kind, 'long');
  const fourth = await slow();
  const P = mem.data.ancBatchLedger.pacing;
  assert.deepStrictEqual(fourth, { until: third.until, kind: 'long' });
  assert.deepStrictEqual([P.resumeAt, P.resumeReason, P.rateEvents], [third.until, 'long', 1]);
});

test('Codex 4505299727 / audit W2: a done record stays done - an older batch result (in part, set aside, tried again, a stop) or a later part-save by hand never undoes it', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  await store.handle(intent('ancestry', [['addRecords', [anc('90001', '1000001')], 'test']]));
  await store.handle(intent('ancestry', [['manual', { ok: true, site: 'ancestry', bundle: 'calvin-by-hand',
    record: { dbId: '90001', recordId: '1000001', name: 'Calvin Hartley' } }]]));
  const saved = clone(mem.data.ancBatchLedger.items['90001:1000001']);
  assert.strictEqual(saved.state, 'done');
  // The batch's own result for the same record, still on its way.
  const r = await store.handle(intent('ancestry', [
    ['markPartial', '90001:1000001', 'calvin-batch', 'saved without its scan', 'img:90001:4000123_00045'],
    ['markRetry', '90001:1000001', 'this page shows no record'],
    ['markSetAside', '90001:1000001', 'not the one queued'],
    ['markRefused', '90001:1000001', true],
    ['lastError', '90001:1000001', 'Ancestry would not give this record'],
    // ...and a later Capture by hand of it that missed its scan (PR #231 audit W2).
    ['manual', { ok: true, site: 'ancestry', partial: true, bundle: 'calvin-again', note: 'the scan did not come',
      imageKey: 'img:90001:4000123_00045', record: { dbId: '90001', recordId: '1000001', name: 'Calvin Hartley' } }]]));
  assert.deepStrictEqual(r.results[3], 0, 'a stop was counted against a done record');
  assert.deepStrictEqual(mem.data.ancBatchLedger.items['90001:1000001'], saved);
  assert.strictEqual(CB.nextPending(mem.data.ancBatchLedger), null);
});

test('PR #231 sweep: two windows queuing the same record join its people, fill a missing title and address, and keep the order', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  await Promise.all([
    store.handle(intent('ancestry', [['addRecords', [anc('90001', '1000001', ['Calvin Hartley'])], 'file: a.ged', 'a.ged']])),
    store.handle(intent('ancestry', [['addRecords', [Object.assign(anc('90001', '1000001', ['Harriet Hartley']),
      { title: '1880 census, Fairview' })], 'page: Harriet', 'Harriet']])),
    store.handle(intent('newspapers', [['listPage', { epoch: 0, user: 'HartleyResearch', nextCursor: null, more: false,
      clippings: [{ clipping_id: 101, page_id: 1, url: '/article/x/101/', user_username: 'HartleyResearch' }] }]])),
  ]);
  const it = mem.data.ancBatchLedger.items['90001:1000001'];
  assert.deepStrictEqual([it.persons, it.title, mem.data.ancBatchLedger.order], [['Calvin Hartley', 'Harriet Hartley'],
    '1880 census, Fairview', ['90001:1000001']]);
  // A clipping first queued without an address gets it from her list.
  await store.handle(intent('newspapers', [['manual', { ok: true, site: 'newspapers',
    results: [{ ok: true, id: 202, bundle: 'b202', title: 'Wedding' }] }]]));
  assert.strictEqual(mem.data.npBatchLedger.items['202'].url, null);
  await store.handle(intent('newspapers', [['relist'], ['listPage', { epoch: 1, user: 'HartleyResearch', nextCursor: null,
    more: false, clippings: [{ clipping_id: 202, page_id: 1, url: '/article/x/202/', user_username: 'HartleyResearch' }] }]]));
  const np = mem.data.npBatchLedger;
  assert.deepStrictEqual([np.items['202'].url, np.items['202'].state], ['https://www.newspapers.com/article/x/202/', 'done']);
  // Both windows' log lines are kept.
  assert.ok(mem.data.ancBatchLedger.log.some((l) => /a\.ged: 1 found, 1 new/.test(l)));
  assert.ok(mem.data.ancBatchLedger.log.some((l) => /Harriet: 1 found, 0 new/.test(l)));
});

test('PR #231 sweep: a stop count, a "refused on its own" mark and a part-save count belong to the record\'s state - cleared when it is saved or queued again', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  await store.handle(intent('newspapers', [['manual', { ok: true, site: 'newspapers', results: [] }]]));
  mem.data.npBatchLedger.items = {
    101: { id: 101, url: 'https://www.newspapers.com/article/x/101/', state: 'queued', tries: 0 },
    202: { id: 202, url: 'https://www.newspapers.com/article/x/202/', state: 'queued', tries: 0 },
  };
  mem.data.npBatchLedger.order = ['101', '202'];
  await store.handle(intent('newspapers', [['markRefused', '101', true], ['markRefused', '101', true],
    ['markSetAside', '101', 'refused twice'], ['markRefused', '202'], ['markPartial', '202', 'b', 'no page image']]));
  let L = mem.data.npBatchLedger;
  assert.deepStrictEqual([L.items['101'].state, L.items['101'].stops, L.items['101'].ownRefusal], ['failed', 2, true]);
  assert.deepStrictEqual([L.items['202'].state, L.items['202'].stops, L.items['202'].partialTries], ['partial', 1, 1]);
  await store.handle(intent('newspapers', [['requeueSetAside'], ['start'], ['markDone', '202', 'b2']]));
  L = mem.data.npBatchLedger;
  assert.deepStrictEqual([L.items['101'].state, L.items['101'].stops, 'ownRefusal' in L.items['101'],
    L.items['101'].setAsideBefore], ['queued', 0, false, 'refused twice']);
  assert.deepStrictEqual([L.items['202'].state, L.items['202'].stops, 'again' in L.items['202']], ['done', 0, false]);
});

// ── a tree person's Ancestry gallery: photos, clippings and documents ────────
// The owner: "batch-download a person's gallery too". Each tile on the
// person's Gallery tab is queued in the Ancestry batch beside her cited
// records, keyed as Seen It knows a shared item (med:{mediaId}), and opened
// only at its own viewer address, rebuilt from its checked parts.

const GALLERY = 'https://www.ancestry.com/family-tree/person/tree/90000001/person/90000002/gallery?galleryPage=1&tab=gallery';
const GAL_A = 'a1100000-1234-4abc-8def-0123456789ab';
const GAL_B = 'b2200000-1234-4abc-8def-0123456789ab';
const GAL_C = 'c3300000-1234-4abc-8def-0123456789ab';
const galleryPage = () => fs.readFileSync(path.join(SAMPLES, 'ancestry-person-gallery.html'), 'utf8');

test('batchAncGallery: the photos and documents in a person\'s gallery, from its tiles only, once each', () => {
  const r = BS.batchAncGallery(parse(galleryPage()), GALLERY);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.sectionFound, true);
  assert.strictEqual(r.person, 'Thomas Hartley');
  // Both viewer address shapes, each without its query, the id in small
  // letters; the item shown twice once; Seen It's badge is not in a title;
  // the tile linking off Ancestry and the link outside the tiles are not taken.
  assert.deepStrictEqual(r.sources, [
    { mediaId: GAL_A, url: 'https://www.ancestry.com/mediaui-viewer/collection/1030/tree/90000001/person/90000002/media/' + GAL_A,
      title: 'Thomas Hartley at the Fairview farm' },
    { mediaId: GAL_B, url: 'https://www.ancestry.com/mediaui-viewer/collection/1030/tree/90000001/person/90000002/media/' + GAL_B,
      title: 'Obituary of Thomas Hartley' },
    { mediaId: GAL_C, url: 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + GAL_C,
      title: 'Hartley family reunion, 1902' },
  ]);
  // The page links to its next page: said, never followed.
  assert.strictEqual(r.more, true);
  assert.strictEqual(r.page, 1);
  // The last page of the gallery has no next page.
  const last = galleryPage().replace(/<nav class="galleryPagination[\s\S]*?<\/nav>/, '');
  assert.ok(last !== galleryPage(), 'the fixture edit took');
  assert.strictEqual(BS.batchAncGallery(parse(last), GALLERY.replace('galleryPage=1', 'galleryPage=2')).more, false);
  // A person's Facts page (or any other page) is not a gallery: nothing is read from it.
  const facts = BS.batchAncGallery(parse(galleryPage()), 'https://www.ancestry.com/family-tree/person/tree/90000001/person/90000002/facts');
  assert.deepStrictEqual([facts.sectionFound, facts.sources], [false, []]);
});

test('gallery items queue beside her records, keyed as Seen It knows them; the records already queued are untouched', () => {
  const L = CB.newLedger();
  CB.addRecords('ancestry', L, [{ dbId: '90001', recordId: '1000001', persons: ['Calvin Hartley'] }], 'file: a.ged');
  const before = clone(L.items['90001:1000001']);
  const viewer = (guid, extra) => 'https://www.ancestry.com/mediaui-viewer/' + (extra || '') +
    'tree/90000001/person/90000002/media/' + guid;
  const added = CB.addRecords('ancestry', L, [
    { mediaId: GAL_A, url: viewer(GAL_A, 'collection/1030/'), title: 'Thomas Hartley at the Fairview farm',
      persons: ['Thomas Hartley'] },
    { mediaId: GAL_C.toUpperCase(), url: viewer(GAL_C.toUpperCase()), title: 'Hartley family reunion, 1902' },
    // Never queued: an address off Ancestry, one naming another item, one
    // that is not a viewer address, an id that is not one, one not https.
    { mediaId: GAL_B, url: 'https://evil.example/mediaui-viewer/tree/90000001/person/90000002/media/' + GAL_B },
    { mediaId: GAL_B, url: viewer(GAL_A) },
    { mediaId: GAL_B, url: 'https://www.ancestry.com/mediaui-viewer/x/y/media/' + GAL_B },
    { mediaId: '../../x', url: viewer('../../x') },
    { mediaId: GAL_B, url: 'http://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + GAL_B },
  ], 'gallery: Thomas Hartley');
  assert.strictEqual(added, 2);
  assert.deepStrictEqual(L.order, ['90001:1000001', 'med:' + GAL_A, 'med:' + GAL_C]);
  assert.deepStrictEqual(L.items['90001:1000001'], before);
  const a = L.items['med:' + GAL_A];
  assert.deepStrictEqual([a.mediaId, a.url, a.state, a.persons],
    [GAL_A, viewer(GAL_A, 'collection/1030/'), 'queued', ['Thomas Hartley']]);
  assert.strictEqual(L.items['med:' + GAL_C].url, viewer(GAL_C));
  const site = CB.SITES.ancestry;
  assert.strictEqual(site.seenIt(a), 'med:' + GAL_A);
  assert.strictEqual(site.captureKey(a), 'med:' + GAL_A);
  assert.strictEqual(site.urlOf(a), viewer(GAL_A, 'collection/1030/'));
  // A record's keys and address are as they always were.
  assert.strictEqual(site.seenIt(before), 'rec:90001:1000001');
  assert.strictEqual(site.urlOf(before), 'https://www.ancestry.com/search/collections/90001/records/1000001');
  // A stored address someone changed is never visited: no key, no address.
  assert.strictEqual(site.keyOf(Object.assign({}, a, { url: 'https://evil.example/' })), null);
  // Done stays done, queued again or not.
  CB.markDone(L, 'med:' + GAL_A, 'farm-bundle');
  assert.strictEqual(CB.addRecords('ancestry', L, [{ mediaId: GAL_A, url: viewer(GAL_A, 'collection/1030/') }]), 0);
  assert.strictEqual(L.items['med:' + GAL_A].state, 'done');
  assert.strictEqual(CB.nextPending(L).key, '90001:1000001');
});

const PDF_NOT_FOUND = 'the item could not be fetched from Ancestry: this item is a document (a PDF Ancestry draws ' +
  'page by page), and its file could not be found on the page, so it was not fetched. Nothing was saved. Use ' +
  'Ancestry’s Download button on the viewer to save the file, then drop it into the panel and press Capture this record';

test('#901 audit: a document whose file is not found is tried once more, then set aside saying it is a document', () => {
  const L = CB.newLedger();
  const id = 'd0c5d0c5-1234-4abc-8def-0123456789ab';
  CB.addRecords('ancestry', L, [{ mediaId: id,
    url: 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + id }]);
  const key = 'med:' + id;
  assert.ok(L.items[key], Object.keys(L.items));
  CB.markRetry(L, key, PDF_NOT_FOUND);
  assert.strictEqual(L.items[key].state, 'retry');
  CB.markRetry(L, key, PDF_NOT_FOUND);
  assert.strictEqual(L.items[key].state, 'failed');
  assert.match(L.items[key].lastError, /this item is a document/);
  assert.strictEqual(CB.nextPending(L), null);
});

test('a gallery item\'s causes: details that have not caught up are tried again, never saved; a page that is not the item is set aside', () => {
  const table = [
    // content.js ANC_MEDIA_PANEL_BEHIND, as the batch's capture refuses with it.
    ['the details on the page have not caught up with the picture yet (they still describe the item shown before), ' +
      'so nothing was saved - wait a moment, then press Capture again', 'retry'],
    ['more details on the page to check first', 'retry'],
    // Audit D1: the picture drawn, Ancestry's Details panel not yet.
    ['the item’s details have not appeared on the page yet (Ancestry had not drawn its Details panel), so nothing ' +
      'was saved', 'retry'],
    ['the photo could not be fetched from Ancestry: the photo has not appeared on the page yet - wait until it shows, ' +
      'then press Capture again. Nothing was saved. If you can download the photo yourself (right-click it, Save ' +
      'image as), drop that file into the panel and press Capture this photo', 'retry'],
    // #901: a document the viewer draws page by page, whose file the page
    // does not name: tried once more at the end of the queue (a photo still
    // loading beside a canvas gets its second chance), then set aside.
    [PDF_NOT_FOUND, 'retry'],
    // PR #919 review: the PDF lookup's own service answers sort as the
    // image fetch's do - slow down, signed out, connection.
    ['the item could not be fetched from Ancestry: Ancestry would not hand over the document (HTTP 429). Nothing ' +
      'was saved. If you can download the photo yourself (right-click it, Save image as), drop that file into the ' +
      'panel and press Capture this record', 'slowdown'],
    ['the item could not be fetched from Ancestry: Ancestry would not hand over the document (HTTP 503)', 'slowdown'],
    ['the item could not be fetched from Ancestry: Ancestry refused the document (HTTP 401) - sign in on this page ' +
      'and press Capture again', 'stop'],
    ['the item could not be fetched from Ancestry: the connection broke off (Failed to fetch) - press Capture ' +
      'again later', 'stop'],
    ['the page it opened is not a photo or document page (it may have been removed, or made private)', 'skip'],
    ['the page shows Ancestry photo ' + GAL_B + ', not the one queued, so nothing was saved', 'skip'],
  ];
  for (const [m, want] of table) assert.strictEqual(CB.classifyError(m), want, m);
});

test('one writer: an Ancestry photo saved by hand joins the queue as done, beside the records', async () => {
  const mem = memory();
  const store = STORE.create(mem.deps);
  const url = 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + GAL_A;
  await store.handle(intent('ancestry', [['addRecords', [anc('90001', '1000001')], 'file: a.ged', 'a.ged']]));
  await store.handle(intent('ancestry', [['manual', { ok: true, site: 'ancestry', bundle: 'farm-bundle',
    record: { mediaId: GAL_A, url, name: 'Thomas Hartley at the Fairview farm' } }]]));
  const L = mem.data.ancBatchLedger;
  assert.deepStrictEqual(L.order, ['90001:1000001', 'med:' + GAL_A]);
  assert.deepStrictEqual([L.items['med:' + GAL_A].state, L.items['med:' + GAL_A].note], ['done', 'saved by hand']);
  assert.strictEqual(L.items['90001:1000001'].state, 'queued');
});

test('F1: foundFor is unioned on each queueing that found the original, and never takes persons from other buttons', () => {
  const L = CB.newLedger(0);
  CB.addRecords('findagrave', L, [{ memorialId: '900000001', persons: ['Ethel Mae Hartley'] }], 'page: Ethel Mae Hartley');
  assert.strictEqual(L.items['900000001'].foundFor, undefined);
  CB.addRecords('findagrave', L, [{ memorialId: '900000001', persons: ['Calvin Hartley'], foundFor: ['Calvin Hartley'] }], 'index: Calvin Hartley');
  CB.addRecords('findagrave', L, [{ memorialId: '900000001', persons: ['Calvin E. Hartley'], foundFor: ['Calvin E. Hartley', 'Calvin Hartley'] }], 'index: Calvin E. Hartley');
  assert.deepStrictEqual(L.items['900000001'].foundFor, ['Calvin Hartley', 'Calvin E. Hartley']);
  assert.deepStrictEqual(L.items['900000001'].persons, ['Ethel Mae Hartley', 'Calvin Hartley', 'Calvin E. Hartley']);
  const N = CB.newLedger(0);
  CB.addFoundClippings(N, [{ id: 303, url: 'https://www.newspapers.com/clip/303/x/', persons: ['Thomas Hartley'], foundFor: ['Thomas Hartley'] }]);
  CB.addFoundClippings(N, [{ id: 303, url: 'https://www.newspapers.com/clip/303/x/', persons: ['Margaret Hartley'], foundFor: ['Margaret Hartley'] }]);
  assert.deepStrictEqual(N.items['303'].foundFor, ['Thomas Hartley', 'Margaret Hartley']);
});

test('addFoundClippings: any member\'s clipping found on Ancestry, only at an address naming that clipping; done stays done', () => {
  const L = CB.newLedger();
  const n = CB.addFoundClippings(L, [
    { id: 303, url: 'https://www.newspapers.com/clip/303/barn-raising/', title: 'Barn raising', persons: ['Thomas Hartley'] },
    { id: 404, url: 'https://www.newspapers.com/clip/405/another/' },
    { id: 505, url: 'https://evil.example/clip/505/' },
    { id: 606, url: 'https://www.newspapers.com/image/5550001/' },
  ], 'gallery: Thomas Hartley');
  assert.strictEqual(n, 1);
  assert.deepStrictEqual(L.order, ['303']);
  assert.deepStrictEqual([L.items['303'].url, L.items['303'].persons, L.items['303'].from],
    ['https://www.newspapers.com/clip/303/barn-raising/', ['Thomas Hartley'], 'gallery: Thomas Hartley']);
  CB.markDone(L, '303', 'b1');
  assert.strictEqual(CB.addFoundClippings(L, [{ id: 303, url: 'https://www.newspapers.com/clip/303/x/', persons: ['Margaret Hartley'] }]), 0);
  assert.strictEqual(L.items['303'].state, 'done');
  assert.deepStrictEqual(L.items['303'].persons, ['Thomas Hartley', 'Margaret Hartley']);
  // Her own list read later leaves the entry as it is.
  CB.addClippings(L, [{ clipping_id: 303, page_id: 1, url: '/article/x/303/', user_username: 'HartleyResearch' }], 'HartleyResearch');
  assert.strictEqual(L.items['303'].state, 'done');
  assert.strictEqual(CB.npClipUrl('https://www.newspapers.com/clip/303/x/'), 'https://www.newspapers.com/clip/303/x/');
});

// ── "Clear the records still to save" ───────────────────────────────────────

function mixedLedger() {
  const L = CB.newLedger(Date.parse('2026-11-01T00:00:00Z'));
  CB.addRecords('ancestry', L, [anc('90001', '1'), anc('90001', '2'), anc('90001', '3'), anc('90001', '4'),
    anc('90001', '5')], 'file: a.ged');
  CB.markDone(L, '90001:1', 'b1');
  CB.markRetry(L, '90001:2', 'the page shows no record yet');
  CB.markSetAside(L, '90001:3', 'no record at this address');
  CB.markPartial(L, '90001:4', 'b4', 'saved without its image');
  L.pacing = { sinceShort: 3, shortEvery: 40, rateEvents: 1, resumeAt: Date.now() + 30 * 60 * 1000,
    resumeReason: 'ratelimit' };
  return L;
}

test('clearing the queue removes the waiting, set-aside and saved-in-part records, and keeps the done ones, the pacing and the log', () => {
  const L = mixedLedger();
  const pacing = clone(L.pacing);
  const log = L.log.slice();
  assert.deepStrictEqual(CB.unsavedCounts(L), { waiting: 2, setAside: 1, partial: 1, total: 4 });
  const c = CB.clearUnsaved(L);
  assert.deepStrictEqual(c, { waiting: 2, setAside: 1, partial: 1, total: 4, kept: 0 });
  assert.deepStrictEqual(L.order, ['90001:1']);
  assert.deepStrictEqual(Object.keys(L.items), ['90001:1']);
  assert.strictEqual(L.items['90001:1'].state, 'done');
  assert.deepStrictEqual(L.pacing, pacing);
  assert.deepStrictEqual(L.log.slice(0, log.length), log);
  assert.match(L.log[L.log.length - 1], /cleared 4 records not yet saved \(2 waiting, 1 set aside, 1 saved in part\)$/);
  // The done record queued again stays done: never saved twice.
  CB.addRecords('ancestry', L, [anc('90001', '1')], 'file: b.ged');
  assert.strictEqual(CB.nextPending(L), null);
  // Nothing left to clear: nothing changes, nothing logged.
  const before = clone(L);
  assert.deepStrictEqual(CB.clearUnsaved(L), { waiting: 0, setAside: 0, partial: 0, total: 0, kept: 0 });
  assert.deepStrictEqual(L, before);
});

test('clearing the queue removes only the records the question counted, and never one saved since', () => {
  const L = mixedLedger();
  // Asked about 90001:2..5; then 90001:2 was saved and 90001:9 queued.
  const asked = ['90001:2', '90001:3', '90001:4', '90001:5'];
  CB.markDone(L, '90001:2', 'b2');
  CB.addRecords('ancestry', L, [anc('90001', '9')], 'file: b.ged');
  const c = CB.clearUnsaved(L, undefined, asked);
  assert.deepStrictEqual(c, { waiting: 1, setAside: 1, partial: 1, total: 3, kept: 1 });
  assert.deepStrictEqual(L.order, ['90001:1', '90001:2', '90001:9']);
  assert.strictEqual(L.items['90001:2'].state, 'done');
  assert.strictEqual(L.items['90001:9'].state, 'queued');
  // An empty list clears nothing (never "everything").
  assert.strictEqual(CB.clearUnsaved(L, undefined, []).total, 0);
  assert.deepStrictEqual(L.order, ['90001:1', '90001:2', '90001:9']);
});

const ASKED = ['90001:2', '90001:3', '90001:4', '90001:5'];

test('clearing the queue goes through the one writer, and is refused while a batch holds the run lease', async () => {
  const mem = memory({ ancBatchLedger: mixedLedger() });
  const store = STORE.create(mem.deps);
  const lease = (action, owner) => store.handle({ type: 'fha-batch-lease', action, owner, site: 'ancestry' });
  for (const owner of ['other-window', 'this-window']) {
    assert.ok((await lease('claim', owner)).ok);
    const before = clone(mem.data.ancBatchLedger);
    const writes = mem.writes;
    const r = await store.handle(intent('ancestry', [['clearUnsaved', ASKED]]));
    assert.deepStrictEqual([r.ok, r.running, r.lease.owner], [false, true, owner]);
    assert.deepStrictEqual(mem.data.ancBatchLedger, before);
    assert.strictEqual(mem.writes, writes);
    await lease('release', owner);
  }
  // With no list of records asked about, the store clears nothing.
  const none = await store.handle(intent('ancestry', [['clearUnsaved']]));
  assert.deepStrictEqual([none.ok, none.results[0].total, none.results[0].kept], [true, 0, 4]);
  const r = await store.handle(intent('ancestry', [['clearUnsaved', ASKED]]));
  assert.ok(r.ok);
  assert.strictEqual(r.results[0].total, 4);
  assert.deepStrictEqual(mem.data.ancBatchLedger.order, ['90001:1']);
});

// ── record lists (batch-add*.txt / .json) ────────────────────────────────────

const LIST = [
  '# The Hartleys of Fairview',
  'https://www.ancestry.com/search/collections/90001/records/1000001 | foundFor: Calvin Hartley',
  'https://www.ancestry.com/discoveryui-content/view/1000002:90001',
  'https://search.ancestry.com/cgi-bin/sse.dll?indiv=1&dbid=90002&h=2000001',
  'https://www.ancestry.com/mediaui-viewer/tree/111/person/222/media/0a1b2c3d-1111-2222-3333-444455556666?x=1',
  'https://www.familysearch.org/ark:/61903/1:1:hrt1-cen2 | foundFor: p-7q2x9c4m1',
  'www.findagrave.com/memorial/900000001/calvin-hartley | title: Calvin’s grave',
  'https://www.newspapers.com/article/fairview-gazette-hartley-wedding/303/',
  '',
  '# not records',
  'https://www.familysearch.org/search/film/008000011',
  'https://www.ancestry.co.uk/search/collections/90001/records/1000001',
  'https://www.newspapers.com/image/12345/',
  'just some words',
  'https://www.findagrave.com/memorial/900000002 | born: 1850',
].join('\r\n');

test('parseBatchList: every site’s record address to its checked id, with foundFor and title; the rest said why', () => {
  const { json, entries } = CB.parseBatchList(LIST, 'batch-add.txt');
  assert.strictEqual(json, false);
  const ok = entries.filter((e) => !e.error).map((e) => [e.line, e.site, e.key, e.record.foundFor, e.record.title]);
  assert.deepStrictEqual(ok, [
    [2, 'ancestry', '90001:1000001', ['Calvin Hartley'], ''],
    [3, 'ancestry', '90001:1000002', [], ''],
    [4, 'ancestry', '90002:2000001', [], ''],
    [5, 'ancestry', 'med:0a1b2c3d-1111-2222-3333-444455556666', [], ''],
    [6, 'familysearch', 'HRT1-CEN2', ['p-7q2x9c4m1'], ''],
    [7, 'findagrave', '900000001', [], 'Calvin’s grave'],
    [8, 'newspapers', '303', [], ''],
  ]);
  // Nothing is stored as given: the batch builds each address from the id.
  const fag = entries.find((e) => e.site === 'findagrave');
  assert.strictEqual(CB.SITES.findagrave.urlOf(fag.record), 'https://www.findagrave.com/memorial/900000001/calvin-hartley');
  const med = entries.find((e) => e.key.startsWith('med:'));
  assert.strictEqual(CB.SITES.ancestry.urlOf(med.record),
    'https://www.ancestry.com/mediaui-viewer/tree/111/person/222/media/0a1b2c3d-1111-2222-3333-444455556666');
  const bad = entries.filter((e) => e.error).map((e) => e.line);
  assert.deepStrictEqual(bad, [11, 12, 13, 14, 15]);
  for (const e of entries.filter((x) => x.error)) assert.ok(e.error.length > 20, e.error);
  assert.match(entries.find((e) => e.line === 11).error, /not an indexed record, a film image, a Memories item or a Collaborate page/);
  assert.match(entries.find((e) => e.line === 12).error, /ancestry\.com only/);
  assert.match(entries.find((e) => e.line === 13).error, /not a clipping/);
  assert.match(entries.find((e) => e.line === 15).error, /foundFor/);
});

test('parseBatchList: a Memories item and a Collaborate page, each rebuilt from its checked id', () => {
  const W = 'https://www.familysearch.org/';
  const { entries } = CB.parseBatchList([
    W + 'memories/memory/5550001?cid=mem_copy', W + 'en/memories/memory/5550002', W + 'en/tree/person/collaborate/kwcb-x7m',
    W + 'memories/memory/0', W + 'memories/memory/5550001x', W + 'en/tree/person/memories/KWCB-X7M',
    'https://familysearch.org.evil.example/memories/memory/5550003',
  ].join('\n'), 'links.txt');
  assert.deepStrictEqual(entries.map((e) => (e.error ? 'x' : e.key)), ['fsmem:5550001', 'fsmem:5550002', 'fscollab:KWCB-X7M', 'x', 'x', 'x', 'x']);
  const site = CB.SITES.familysearch;
  for (const [i, url] of [[0, W + 'memories/memory/5550001'], [2, W + 'en/tree/person/collaborate/KWCB-X7M']]) {
    const r = entries[i].record;
    assert.deepStrictEqual([site.urlOf(r), site.seenIt(r), site.captureKey(r)], [url, entries[i].key, entries[i].key]);
  }
  assert.match(entries[5].error, /whole Memories list; open it and press/);
});

test('a page that had nothing to save is done, and is queued again only when it is known to hold something', () => {
  const L = CB.newLedger();
  const add = (count) => CB.addRecords('familysearch', L, [{ collabPid: 'KWCB-X7M', count }], 'page');
  assert.strictEqual(add(), 1);
  CB.markNothing(L, 'fscollab:KWCB-X7M', 'none counted');
  assert.strictEqual(add(), 0);
  assert.strictEqual(L.items['fscollab:KWCB-X7M'].state, 'done');
  assert.strictEqual(add(3), 1);
  const it = L.items['fscollab:KWCB-X7M'];
  assert.deepStrictEqual([it.state, it.nothing, it.bundle, it.note], ['queued', undefined, undefined, undefined]);
  CB.markDone(L, it.key, 'bundle-1');
  assert.strictEqual(add(4), 0, 'a saved page is never saved twice');
});

test('parseBatchList: a film image address is a film image; one opened from an indexed record is that record', () => {
  const FS = 'https://www.familysearch.org/ark:/61903/';
  const { entries } = CB.parseBatchList([
    FS + '3:1:3qs7-l9zz-zzz1?i=41&cat=123456 | foundFor: Calvin Hartley | title: Fairview deed book',
    FS + '3:1:3QS7-L9ZZ-ZZZ3?personArk=%2Fark%3A%2F61903%2F1%3A1%3AHRT1-CEN1&action=view',
    FS + '3:1:3QS7-L9ZZ-ZZZ3?personArk=/ark:/61903/1:1:HRT1-DTH1',
    FS + '3:1:3QS7',
    FS + '3:1:3QS7-L9ZZ-ZZZ5/other',
    'https://familysearch.org.evil.example/ark:/61903/3:1:3QS7-L9ZZ-ZZZ6',
  ].join('\n'), 'batch-add.txt');
  assert.deepStrictEqual(entries.map((e) => (e.error ? 'x' : e.key)),
    ['fsimg:3QS7-L9ZZ-ZZZ1', 'HRT1-CEN1', 'HRT1-DTH1', 'x', 'x', 'x']);
  assert.deepStrictEqual(entries[0].record, { imageId: '3QS7-L9ZZ-ZZZ1', title: 'Fairview deed book', foundFor: ['Calvin Hartley'] });
  assert.strictEqual(CB.SITES.familysearch.urlOf(entries[0].record), FS + '3:1:3QS7-L9ZZ-ZZZ1');
});

test('parseBatchList: the JSON form, and a JSON file that is not a list', () => {
  const { json, entries } = CB.parseBatchList(JSON.stringify([
    { url: 'https://www.findagrave.com/memorial/900000001', foundFor: ['Calvin Hartley', 'p-7q2x9c4m1'] },
    { url: 'https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN2', title: 'Census' },
    { title: 'no address' },
    'https://www.findagrave.com/memorial/900000003',
  ]), 'batch-add.json');
  assert.strictEqual(json, true);
  assert.deepStrictEqual(entries.map((e) => (e.error ? 'x' : e.key)), ['900000001', 'HRT1-CEN2', 'x', '900000003']);
  assert.deepStrictEqual(entries[0].record.foundFor, ['Calvin Hartley', 'p-7q2x9c4m1']);
  const broken = CB.parseBatchList('[{"url": ', 'batch-add.json');
  assert.strictEqual(broken.entries.length, 1);
  assert.match(broken.entries[0].error, /not a JSON list/);
  // Left exactly as it is: nothing in it was understood.
  assert.strictEqual(CB.remainingListText('[{"url": ', broken), '[{"url": ');
});

test('remainingListText: only the lines not understood stay, each with its reason; comments go with their lines', () => {
  const left = CB.remainingListText(LIST, CB.parseBatchList(LIST, 'batch-add.txt'));
  const lines = left.split('\r\n');
  assert.strictEqual(lines[0], '# The Hartleys of Fairview', 'the heading at the top of the list is kept');
  assert.strictEqual(lines[2], '# not records', 'the owner’s comment above a line that stays is kept');
  assert.ok(!left.includes('records/1000001 |'), 'a queued line is taken out');
  assert.strictEqual(lines.filter((l) => l.startsWith(CB.LIST_NOT_UNDERSTOOD)).length, 5);
  assert.ok(left.includes('just some words'));
  assert.ok(left.endsWith('\r\n'), 'the file keeps its own line ending');
  // Checked again: the reason is replaced, never stacked.
  assert.strictEqual(CB.remainingListText(left, CB.parseBatchList(left, 'batch-add.txt')), left);
  // Everything understood, its note with it: nothing is left.
  const all = 'https://www.findagrave.com/memorial/8\n# a note\nhttps://www.findagrave.com/memorial/9\n';
  assert.strictEqual(CB.remainingListText(all, CB.parseBatchList(all, 'batch-add.txt')), null);
  // JSON: the items not understood, each with the reason.
  const j = JSON.stringify([{ url: 'https://www.findagrave.com/memorial/9' }, { url: 'https://example.com/x', foundFor: 'Ann' }]);
  const jl = JSON.parse(CB.remainingListText(j, CB.parseBatchList(j, 'batch-add.json')));
  assert.strictEqual(jl.length, 1);
  assert.strictEqual(jl[0].url, 'https://example.com/x');
  assert.match(jl[0].notUnderstood, /not an address the batch can save/);
});

test('remainingListText: his notes are kept, unless one sits directly on a line that went (audit F2)', () => {
  const left = (t) => CB.remainingListText(t, CB.parseBatchList(t, 'batch-add.txt'));
  // A file of notes alone, and notes below the last address, stay as written.
  const notes = '# only a note\n\n';
  assert.strictEqual(left(notes), notes);
  const below = 'https://www.findagrave.com/memorial/8\n# Calvin\nhttps://www.findagrave.com/memorial/9\n\n' +
    '# still to find: Harriet’s grave\n';
  assert.strictEqual(left(below), '# still to find: Harriet’s grave\n');
  // A note parted from the address by a blank line is his, not the address's.
  const parted = '# Hartley research, December\n\nhttps://www.findagrave.com/memorial/9\n';
  assert.strictEqual(left(parted), '# Hartley research, December\n');
  // A note directly above a queued line goes with it; the file is removed
  // only when nothing but blank space would be left.
  assert.strictEqual(left('https://www.findagrave.com/memorial/8\n# for Calvin\n# and Ann\n' +
    'https://www.findagrave.com/memorial/9\n\n\n'), null);
  // Notes between lines that went and a line not understood keep their place.
  const mixed = 'https://www.findagrave.com/memorial/8\n# A\nhttps://www.findagrave.com/memorial/9\n# keep me\n\n' +
    'not an address\n# tail\n';
  const why = CB.parseBatchList(mixed, 'batch-add.txt').entries.find((e) => e.error).error;
  assert.strictEqual(left(mixed), '# keep me\n\n' + CB.LIST_NOT_UNDERSTOOD + ' ' + why + '\nnot an address\n# tail\n');
  assert.strictEqual(left(left(mixed)), left(mixed), 'a second check changes nothing');
});

test('remainingListText: a heading at the top of a list stays, with or without a blank line under it (re-audit B)', () => {
  const left = (t) => CB.remainingListText(t, CB.parseBatchList(t, 'batch-add.txt'));
  assert.strictEqual(left('# Hartleys of Fairview\n# December\nhttps://www.findagrave.com/memorial/9\n'),
    '# Hartleys of Fairview\n# December\n');
  assert.strictEqual(left('# Hartleys of Fairview\n\nhttps://www.findagrave.com/memorial/9\n'), '# Hartleys of Fairview\n');
  // A heading left alone is kept as it is at the next check.
  assert.strictEqual(left('# Hartleys of Fairview\n'), '# Hartleys of Fairview\n');
});

test('remainingListText: a reason above a first line he then fixes goes with it (second re-audit 1)', () => {
  const left = (t) => CB.remainingListText(t, CB.parseBatchList(t, 'batch-add.txt'));
  const first = left('ww.bogus/123\nhttps://www.findagrave.com/memorial/9\n');
  assert.ok(first.startsWith(CB.LIST_NOT_UNDERSTOOD), first);
  // He fixes the first line in place; the next check queues it.
  const fixed = first.replace('ww.bogus/123', 'https://www.findagrave.com/memorial/8');
  assert.strictEqual(left(fixed), null);
  // A heading above the reason stays; the stale reason does not.
  assert.strictEqual(left('# Hartleys\n' + fixed), '# Hartleys\n');
});

test('parseBatchList: a JSON list of plain addresses is read as one of { url }', () => {
  const t = JSON.stringify(['https://www.findagrave.com/memorial/9', 'https://example.com/x']);
  const p = CB.parseBatchList(t, 'batch-add.json');
  assert.deepStrictEqual(p.entries.map((e) => (e.error ? 'x' : e.key)), ['9', 'x']);
  assert.deepStrictEqual(JSON.parse(CB.remainingListText(t, p)).map((o) => o.url), ['https://example.com/x']);
});

// ── a slow page: three check-ins, in plain words, never sooner than the gap ──

test('slow page: three check-ins, the third loads the page again, the words are plain', () => {
  const steps = CB.loadSteps();
  assert.deepStrictEqual(steps.map((s) => s.n), [1, 2, 3]);
  assert.deepStrictEqual(steps.map((s) => s.reload), [false, false, true]);
  assert.strictEqual(steps[0].say, null);
  assert.strictEqual(steps[1].say, 'This page is slow. Waiting a little longer (2 of 3).');
  assert.match(steps[2].say, /\(3 of 3\)/);
  // The numbers live in PACING, and a later check-in never waits less than the first.
  assert.deepStrictEqual(steps.map((s) => s.waitMs),
    [CB.PACING.loadTimeoutMs, CB.PACING.loadRetryMs, CB.PACING.loadReloadMs]);
  assert.ok(steps[1].waitMs >= steps[0].waitMs && steps[2].waitMs >= steps[0].waitMs);
});

test('slow page: the reload never asks the site sooner than the batch own gap between two records', () => {
  const steps = CB.loadSteps();
  const waitedBeforeReload = steps.slice(0, 2).reduce((s, x) => s + x.waitMs, 0);
  assert.ok(waitedBeforeReload >= CB.PACING.betweenMs[1], 'the reload comes after at least the longest ordinary gap');
  assert.ok(waitedBeforeReload >= CB.PACING.betweenMs[0]);
});

test('slow page: the skipped words say what happened and how to redo it; the end names the records', () => {
  assert.match(CB.slowPageWords(), /^the page never finished loading \(checked three times over about \d+ minutes\), so it was skipped/);
  assert.match(CB.slowPageWords(), /Try the set-aside ones again/);
  assert.strictEqual(CB.slowSkipsLine([]), '');
  assert.strictEqual(CB.slowSkipsLine(['A', 'B']), 'Skipped because the page never finished loading (try these again): A; B.');
  assert.match(CB.slowSkipsLine(['1', '2', '3', '4', '5', '6', '7']), /1; 2; 3; 4; 5; and 2 more\.$/);
});
