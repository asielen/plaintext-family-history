// The owner's batch downloads over a FamilySearch tree person's Memories and
// Collaborate page, driven end to end: the real content.js reads hand-made
// pages with the structure of saved ones (invented people, words and numbers).
//
// What it guards, in the owner's terms:
//   - one press queues every item FamilySearch names for the person, and says
//     when that is not as many as the tab counts;
//   - a tab that reads (0) is never opened, and what the archive holds or the
//     queue has already is left out, each with its count;
//   - each item is opened at its own address and saved as Capture saves it;
//   - a refusal or a "slow down" stops the run there, with nothing asked after.
//
//   node --test browser-companion/tests/test-panel-batch-familysearch-pages.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');

const { openPanel, settle } = require('./panel-harness.js');
const { COLLABORATE, MEMORY, contentScript } = require('./familysearch-pages.js');

const WEB = 'https://www.familysearch.org/';
const DETAILS = WEB + 'en/tree/person/details/KWCB-X7M';
const COLLAB = WEB + 'en/tree/person/collaborate/KWCB-X7M';
const item = (id) => WEB + 'memories/memory/' + id;
const FARM = [{ day: '16 March 2019', author: 'colecousin', time: '2:05 PM', text: 'After it: see the deed.' }];
const counts = (html, notes, memories) => html.replace('Collaborate (4)', 'Collaborate (' + notes + ')')
  .replace('Memories (2)', 'Memories (' + memories + ')');
const EMPTY = counts(COLLABORATE.slice(0, COLLABORATE.indexOf('<div data-testid="section-card-notes"')) + '</main></body></html>', 0, 0);

// FamilySearch. `o`: { listed: the item numbers its list names, status: { part
// of an address: the HTTP status it answers }, person: the html of the person's
// page, collab: that of the Collaborate page, blank: items whose page is empty }.
function site(o = {}) {
  const calls = [];
  const fetch = async (url, init) => {
    calls.push({ url, login: !!(init && init.headers && init.headers.Authorization) });
    for (const [part, status] of Object.entries(o.status || {})) {
      if (url.includes(part)) return { ok: false, status, text: async () => '', blob: async () => new Blob([]) };
    }
    const answer = (v) => ({ ok: true, status: 200, text: async () => JSON.stringify(v) });
    const at = new URL(url).pathname;
    const art = (id) => ({ id: Number(id), apid: 'TH-' + id, title: 'Calvin and Ethel at Fairview', originalFilename: 'hartley-1901.jpg',
      mimeType: 'image/jpeg', category: 'IMAGE', contentCategory: 'PHOTO', size: 2048, originalUrl: WEB + 'storage/' + id + '/original.jpg' });
    if (at.endsWith('/personsByTreePersonId/KWCB-X7M/artifacts')) return answer({ artifact: (o.listed || []).map(art) });
    let m = /\/artifacts\/(\d+)\/tags$/.exec(at);
    if (m) return answer({ photoTag: [{ id: 1, artifactId: Number(m[1]), title: 'Calvin Hartley', personaId: 'PSN-' + m[1] }] });
    m = /\/personas\/PSN-(\d+)$/.exec(at);
    if (m) return answer({ fulfilled: [{ id: 'PSN-' + m[1], memoryArtifact: art(m[1]), treePersonInfo: [{ treePersonId: 'KWCB-X7M' }] }] });
    if (at.includes('/treePersons/')) return answer({ fulfilled: [{ id: 'KWCB-X7M', living: false }] });
    if (at.endsWith('/original.jpg')) return { ok: true, status: 200, blob: async () => new Blob([Buffer.alloc(2048)], { type: 'image/jpeg' }) };
    throw new Error('not an address the page itself uses: ' + url);
  };
  let at = null;
  let ask = null;
  const respond = (msg, tab) => {
    if (msg.action === 'singlefile') return { ok: true, html: '<html>copy of ' + tab.url + '</html>' };
    if (at !== tab.url) {
      at = tab.url;
      const id = (/memory\/(\d+)$/.exec(at) || [])[1];
      const html = id ? ((o.blank || []).includes(id) ? '<html><body></body></html>' : MEMORY.replace(/TH-1-2-3-4/g, 'TH-' + id))
        : at === COLLAB ? o.collab || COLLABORATE : o.person || COLLABORATE;
      ask = contentScript(at, { html, comments: [FARM], onPress: o.onPress, switchOn: true, fetch,
        entries: id ? [{ name: WEB + 'service/memories/manager/artifacts/' + id + '/tags', startTime: 1 }] : [] });
    }
    return ask(msg);
  };
  return { respond, calls };
}

async function open(s, opts = {}) {
  const p = await openPanel(Object.assign({ url: DETAILS, respond: s.respond, seenIt: {} }, opts,
    { storage: Object.assign({ batchDownloads: true }, opts.storage) }));
  for (const P of [p.window.FHA.captureBatch.PACING, p.worker.PACING]) {
    Object.assign(P, { betweenMs: [0, 0], settleMs: [0, 0], shortBreakMs: [0, 0], askRetryMs: 1, readRetryMs: 1 });
  }
  return p;
}
const said = (p) => p.batchEl('fs-status').textContent;
async function press(p, name) {
  await p.batchEl(name).fire('click');
  await settle();
}
const states = (p) => Object.fromEntries(Object.entries((p.storage.fsBatchLedger || { items: {} }).items).map(([k, v]) => [k, v.state]));

test('one press queues the Collaborate page and every Memories item, asking FamilySearch one question', async () => {
  const s = site({ listed: [5550001, 5550002] });
  const p = await open(s);
  await press(p, 'fs-pages');
  assert.deepStrictEqual(states(p), { 'fscollab:KWCB-X7M': 'queued', 'fsmem:5550001': 'queued', 'fsmem:5550002': 'queued' });
  assert.match(said(p), /^Calvin Hartley: a Collaborate page with 4 notes and discussions; 2 memories\. 3 new to the queue\..*Press Start/);
  assert.strictEqual(s.calls.length, 1);
  assert.ok(s.calls[0].login);
  assert.deepStrictEqual(p.navigations, [], 'nothing is opened before Start');
  await press(p, 'fs-pages');
  assert.match(said(p), /0 new to the queue; 3 already in the queue\./);
});

test('each is opened at its own address, in turn, and saved as Capture by hand saves it', async () => {
  const s = site({ listed: [5550001] });
  const p = await open(s);
  await press(p, 'fs-pages');
  await press(p, 'fs-start');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [COLLAB, item(5550001)]);
  assert.strictEqual(p.written.length, 2, said(p));
  assert.deepStrictEqual(states(p), { 'fscollab:KWCB-X7M': 'done', 'fsmem:5550001': 'done' });
  assert.match(said(p), /^Finished\. 2 done, 0 to go\./);
  const files = async (b) => Promise.all(b.assets.map(async (a) => [a.filename, await a.blob.text()]));
  for (const [i, url] of [[0, COLLAB], [1, item(5550001)]]) {
    const hand = await openPanel({ url, respond: site().respond });
    await hand.capture();
    assert.strictEqual(hand.written.length, 1, hand.result());
    assert.deepStrictEqual(p.written[i].captureJson, hand.written[0].captureJson);
    assert.deepStrictEqual(await files(p.written[i]), await files(hand.written[0]));
  }
  assert.ok((await files(p.written[0])).some(([name, text]) => name === 'collaborate.md' && /After it: see the deed/.test(text)));
});

test('fewer items than the tab counts, or more, is said; what was named is queued', async () => {
  const p = await open(site({ listed: [5550001, 5550001] }));
  await press(p, 'fs-pages');
  assert.match(said(p), /counts 2 on the Memories tab but named 1, so some may be missing/);
  assert.strictEqual(states(p)['fsmem:5550001'], 'queued');
  const q = await open(site({ listed: [5550001, 5550002, 5550003] }));
  await press(q, 'fs-pages');
  assert.match(said(q), /counts 2 on the Memories tab but named 3, so the tab may be out of date/);
});

test('tabs that read (0) are skipped without being opened or asked about', async () => {
  const s = site({ person: EMPTY });
  const p = await open(s);
  await press(p, 'fs-pages');
  assert.match(said(p), /nothing on the Collaborate page \(0\), skipped; no Memories \(0\), skipped\./);
  assert.deepStrictEqual([states(p), s.calls.length, p.navigations.length], [{}, 0, 0]);
});

test('tabs not drawn yet, or another person\'s, queue nothing', async () => {
  for (const person of [COLLABORATE.replace('Memories (2)', 'Memories'), COLLABORATE.replace(/KWCB-X7M/g, 'KWCB-X7N')]) {
    const s = site({ person });
    const p = await open(s);
    await press(p, 'fs-pages');
    assert.match(said(p), /has not finished showing how many/);
    assert.deepStrictEqual([states(p), s.calls.length], [{}, 0]);
  }
});

test('what the archive holds is left out, and counted', async () => {
  const p = await open(site({ listed: [5550001, 5550002] }), { seenIt: { 'fscollab:KWCB-X7M': 'filed', 'fsmem:5550002': 'captured' } });
  await press(p, 'fs-pages');
  assert.deepStrictEqual(states(p), { 'fsmem:5550001': 'queued' });
  assert.match(said(p), /1 new to the queue; 2 already in your archive\./);
});

test('a "slow down" or a refusal while the list is asked for: nothing is tried again', async () => {
  const s = site({ status: { '/personsByTreePersonId/': 429 } });
  const p = await open(s);
  await press(p, 'fs-pages');
  assert.match(said(p), /asked us to slow down while this page was read, so nothing was queued/);
  await press(p, 'fs-pages');
  assert.match(said(p), /Press again after about/);
  assert.deepStrictEqual([s.calls.length, states(p)], [1, {}]);
  const r = site({ status: { '/personsByTreePersonId/': 401 } });
  const q = await open(r);
  await press(q, 'fs-pages');
  assert.match(said(q), /nothing was queued: FamilySearch asked you to sign in \(HTTP 401\).*then press the button again/);
  assert.deepStrictEqual([r.calls.length, states(q)], [1, {}]);
  const f = site({ status: { '/personsByTreePersonId/': 403 } });
  const t = await open(f);
  await press(t, 'fs-pages');
  assert.match(said(t), /nothing was queued: FamilySearch refused the list of this person’s Memories \(HTTP 403\)/);
  assert.ok(!/restricted|center/.test(said(t)), said(t));
  assert.deepStrictEqual([f.calls.length, states(t)], [1, {}]);
});

test('a pasted list is queued and run; an empty Collaborate page is counted, and never opened again', async () => {
  const s = site({ collab: EMPTY });
  const p = await open(s, { seenIt: { 'fsmem:5550002': 'filed' } });
  const box = p.batchEl('lists-paste');
  box.value = [item(5550001), item(5550002), COLLAB, item(5550001), 'https://www.familysearch.org/en/tree/person/memories/KWCB-X7M'].join('\n');
  await press(p, 'lists-paste-add');
  const list = p.batchEl('lists-status').textContent;
  assert.match(list, /^Added 2 records \(FamilySearch 2\)\. Skipped 1 already in your archive, 1 listed twice and 1 line not understood\./);
  assert.ok(!/delete|cannot change the files/.test(list), list);
  assert.match(box.value, /^# not understood: a person’s whole Memories list.*\n.*memories\/KWCB-X7M\n$/);
  await press(p, 'fs-start');
  assert.match(said(p), /^Finished\. 2 done, 0 to go\. 1 page had nothing to save\./);
  assert.strictEqual(p.written.length, 1);
  await press(p, 'fs-start');
  assert.strictEqual(p.navigations.length, 2);
});

test('a refusal at an item stops the run there; the next item is not asked for', async () => {
  for (const [status, why] of [[{ '/tags': 403 }, /refused this item \(HTTP 403\)/], [{ '/original.jpg': 403 }, /refused this item \(HTTP 403\)/],
    [{ '/original.jpg': 401 }, /asked you to sign in/], [{ '/original.jpg': 429 }, /asked us to slow down/]]) {
    const s = site({ listed: [5550001, 5550002], person: counts(EMPTY, 0, 2).replace('Memories (0)', 'Memories (2)'), status });
    const p = await open(s);
    await press(p, 'fs-pages');
    await press(p, 'fs-start');
    assert.match(said(p), /^Stopped: /);
    assert.match(said(p), why);
    assert.deepStrictEqual([p.navigations.length, p.written.length], [1, 0], said(p));
    assert.strictEqual(s.calls.filter((c) => c.url.includes(Object.keys(status)[0])).length, 1);
    assert.strictEqual(states(p)['fsmem:5550001'], 'queued');
  }
});

test('a refusal while the comments of a Collaborate page open stops the run; a capture by hand saves the rest', async () => {
  for (const [status, why] of [[403, /refused.*HTTP 403/], [401, /asked you to sign in/], [429, /asked us to slow down/]]) {
    const onPress = (n, entries) => entries.push({ startTime: 200, responseStatus: status, name: WEB + 'service/discussions' });
    const person = COLLABORATE;
    const s = site({ listed: [5550001], person, collab: COLLABORATE.replace('View Comments (1)', 'View Comments (3)'), onPress });
    const p = await open(s);
    await press(p, 'fs-pages');
    await press(p, 'fs-start');
    assert.match(said(p), /^Stopped: /);
    assert.match(said(p), why);
    assert.deepStrictEqual([p.navigations.length, p.written.length], [1, 0]);
    assert.strictEqual(states(p)['fscollab:KWCB-X7M'], 'queued');
    if (status === 429) continue;
    const hand = await openPanel({ url: COLLAB, respond: site({ collab: COLLABORATE.replace('View Comments (1)', 'View Comments (3)'), onPress }).respond });
    await hand.capture();
    assert.strictEqual(hand.written.length, 1, hand.result());
    assert.match(hand.result(), /2 comments under the discussions are/);
  }
});

test('an item whose file does not come for a passing cause is saved in part, and tried at the next Start', async () => {
  const s = site({ listed: [5550001], person: EMPTY.replace('Memories (0)', 'Memories (1)'), status: { '/original.jpg': 500 } });
  const p = await open(s);
  await press(p, 'fs-pages');
  await press(p, 'fs-start');
  assert.strictEqual(states(p)['fsmem:5550001'], 'partial');
  assert.match(p.storage.fsBatchLedger.items['fsmem:5550001'].note, /file was not saved.*HTTP 500/);
});

test('a page that never shows its item is tried once more at the end, then set aside; the others are saved', async () => {
  const s = site({ listed: [5550001, 5550002], person: EMPTY.replace('Memories (0)', 'Memories (2)'), blank: ['5550001'] });
  const p = await open(s);
  await press(p, 'fs-pages');
  await press(p, 'fs-start');
  assert.deepStrictEqual(p.navigations.map((n) => n.url), [item(5550001), item(5550002), item(5550001)]);
  assert.deepStrictEqual(states(p), { 'fsmem:5550001': 'failed', 'fsmem:5550002': 'done' });
});

test('an item saved by hand joins the queue as done; with the switch off nothing is noted', async () => {
  for (const on of [true, false]) {
    const p = await openPanel({ url: item(5550001), respond: site().respond, storage: { batchDownloads: on } });
    await p.capture();
    await settle();
    assert.strictEqual(p.written.length, 1, p.result());
    assert.deepStrictEqual(states(p), on ? { 'fsmem:5550001': 'done' } : {});
  }
});

const style = (p) => p.batchEl('fs-status').className;
const ONE = EMPTY.replace('Memories (0)', 'Memories (1)');

test('an item saved without its file is said at the end, and one press queues it again', async () => {
  const status = { '/original.jpg': 404, '/orchestration/download/': 404 };
  const s = site({ listed: [5550001], person: ONE, status });
  const p = await open(s);
  await press(p, 'fs-pages');
  await press(p, 'fs-start');
  assert.match(said(p), /^Finished\. 1 done, 0 to go\. Not everything was saved: 1 was saved without its file \(Calvin and Ethel at Fairview\)\./);
  assert.match(said(p), /Try the ones saved without a file again/);
  assert.match(style(p), /warn/);
  delete status['/original.jpg'];
  await press(p, 'fs-files');
  assert.match(said(p), /^1 record saved without its file is queued again/);
  assert.deepStrictEqual(states(p), { 'fsmem:5550001': 'queued' });
  await press(p, 'fs-start');
  assert.match(said(p), /^Finished\. 1 done, 0 to go\.$/);
  assert.ok(!/warn/.test(style(p)));
  assert.ok(p.written[1].assets.some((a) => a.filename === 'record.jpg'));
  await press(p, 'fs-files');
  assert.match(said(p), /^Nothing was saved without its file\./);
});

test('comments that could not be read are said at the end, with whose page it is', async () => {
  const p = await open(site({ person: counts(EMPTY, 4, 0).replace('Collaborate (0)', 'Collaborate (4)'),
    collab: COLLABORATE.replace('View Comments (1)', 'View Comments (3)') }));
  await press(p, 'fs-pages');
  await press(p, 'fs-start');
  assert.match(said(p), /^Finished\. 1 done.*Not everything was saved: 2 comments were not saved \(Calvin Hartley: notes and discussions\)\./);
  assert.match(style(p), /warn/);
});

test('a run stopped or paused after such an item says it too', async () => {
  const two = EMPTY.replace('Memories (0)', 'Memories (2)');
  const s = site({ listed: [5550001, 5550002], person: two, status: { '/orchestration/download/': 404, '/5550001/original.jpg': 404, '/5550002/original.jpg': 403 } });
  const p = await open(s);
  await press(p, 'fs-pages');
  await press(p, 'fs-start');
  assert.match(said(p), /^Stopped: .*1 was saved without its file/);
  const q = await open(site({ listed: [5550001, 5550002], person: two, status: { '/orchestration/download/': 404, '/5550001/original.jpg': 404 } }));
  await press(q, 'fs-pages');
  for (const P of [q.window.FHA.captureBatch.PACING, q.worker.PACING]) P.betweenMs = [60000, 60000];
  const run = q.batchEl('fs-start').fire('click');
  for (let i = 0; i < 400 && !(q.written.length && /Pausing before/.test(said(q))); i++) await new Promise((r) => setTimeout(r, 10));
  await q.batchEl('fs-pause').fire('click');
  await run;
  for (let i = 0; i < 400 && !/^Paused/.test(said(q)); i++) await new Promise((r) => setTimeout(r, 10));
  assert.match(said(q), /^Paused\. .*1 was saved without its file/);
  assert.match(style(q), /warn/);
});

test('a Collaborate page once found empty is queued again when a list names it', async () => {
  const o = { collab: EMPTY };
  const p = await open(site(o));
  const box = p.batchEl('lists-paste');
  const paste = async () => {
    box.value = COLLAB;
    await press(p, 'lists-paste-add');
  };
  await paste();
  await press(p, 'fs-start');
  assert.match(said(p), /1 page had nothing to save/);
  await paste();
  assert.match(p.batchEl('lists-status').textContent, /^Added 1 record \(FamilySearch 1\)\./);
  assert.deepStrictEqual(states(p), { 'fscollab:KWCB-X7M': 'queued' });
});
