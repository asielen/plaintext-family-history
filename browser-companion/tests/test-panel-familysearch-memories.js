// One item of FamilySearch Memories: a photo or document someone shared. Read
// on a hand-made page and answers that keep the structure of saved ones
// (invented people, words and ids), alone and through the panel to the bundle.
// How a filled-in place and date are drawn is not yet checked on a real page.
//
// What it guards, in the human's terms:
//   - the item saved is the item he is looking at, or nothing is saved;
//   - its own file, words, place, date and contributor come with it;
//   - a tagged person who is living, or may be, is never offered as a name;
//   - an item the archive holds is said, and not saved twice by accident.
//
//   node --test browser-companion/tests/test-panel-familysearch-memories.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const { openPanel, settle } = require('./panel-harness.js');
const { parse } = require('./mini-dom.js');
const fsr = require('../src/lib/familysearch-record.js');
const { stripLoginValues } = require('../src/lib/login-values.js');

const HTML = fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures', 'capture-samples',
  'familysearch-memory-open.html'), 'utf8');
const LIST = 'https://www.familysearch.org/en/tree/person/memories/KWCB-X7M';
const ITEM = 'https://www.familysearch.org/memories/memory/5550001';
const API = 'https://www.familysearch.org/service/memories/manager/artifacts/';
const ORIGINAL = 'https://sg30p0.familysearch.org/service/records/storage/dascloud/patron/v2/TH-1-2-3-4/original.jpg?ctx=ArtCtxPublic';
const asked = (id, at) => ['comments', 'tags', 'albums', 'visits'].map((w, i) => ({ name: API + id + '/' + w, startTime: at + i }));
const PEOPLE = [['Calvin Hartley', 'KWCB-X7M', false], ['Ethel Cole', 'KWCB-X7N', false], ['Rose Hartley', 'KWCB-X7P', true],
  ['A cousin', null, null]];

// FamilySearch's answers, by address. `over` changes the item; `tags: false` leaves it untagged.
function site(over = {}, opts = {}) {
  const calls = [];
  const artifact = Object.assign({ id: 5550001, apid: 'TH-1-2-3-4', title: 'Calvin and Ethel at Fairview', description: 'On the porch.',
    originalFilename: 'hartley-1901.jpg', mimeType: 'image/jpeg', category: 'IMAGE', contentCategory: 'PHOTO', size: 2048,
    originalUrl: ORIGINAL }, over);
  const answer = (v) => ({ ok: true, status: 200, text: async () => JSON.stringify(v) });
  return { calls, fetch: async (url, init) => {
    calls.push({ url, init });
    if (opts.status) return { ok: false, status: opts.status };
    const at = new URL(url).pathname;
    if (/\/artifacts\/\d+\/tags$/.test(at)) {
      return answer({ photoTag: opts.tags === false ? [] : PEOPLE.map((p, i) =>
        ({ id: i, artifactId: artifact.id, title: p[0], personaId: 'PSN-' + i })), count: 4 });
    }
    if (at.includes('/personTags/personas/')) {
      return answer({ fulfilled: at.split('/').pop().split(',').map((id) => {
        const p = PEOPLE[Number(id.slice(4))];
        return { id, memoryId: artifact.id, name: p[0], memoryArtifact: artifact, treePersonInfo: p[1] ? [{ treePersonId: p[1] }] : [] };
      }), rejected: [] });
    }
    if (at.includes('/personTags/treePersons/')) {
      return answer({ fulfilled: at.split('/').pop().split(',').map((id) => ({ id, living: PEOPLE.find((p) => p[1] === id)[2] })), rejected: [] });
    }
    if (/picture-\d/.test(at)) return { ok: false, status: opts.pictureStatus || 404 };
    if (at.endsWith('/original.jpg')) {
      if (opts.fileStatus) return { ok: false, status: opts.fileStatus };
      return { ok: true, status: 200, blob: async () => new Blob([Buffer.alloc(2048)], { type: opts.type || 'image/jpeg' }) };
    }
    throw new Error('not an address the page itself uses: ' + url);
  } };
}
const deps = (s, href) => ({ fetch: s.fetch, base: href, token: 'TOKEN', toBase64: async () => 'QUJD' });
const read = (o = {}) => {
  const s = o.site || site();
  const href = o.href || LIST;
  return fsr.fsMemoryInfo(parse(o.html || HTML), href, o.entries || asked(5550001, 10), deps(s, href));
};

test('an item\'s address and a person\'s Memories list are told apart, without the tracking part', () => {
  for (const u of [ITEM, ITEM + '?cid=mem_copy', ITEM.replace('.org/', '.org/en/')]) {
    assert.deepStrictEqual(fsr.fsParseMemoryPage(u), { memoryId: '5550001', url: ITEM });
  }
  assert.strictEqual(fsr.fsParseMemoryPage(LIST), null);
  assert.strictEqual(fsr.fsParseMemoryPage(ITEM.replace('familysearch.org', 'familysearch.org.example.com')), null);
  assert.ok(fsr.fsIsMemoriesList(LIST) && !fsr.fsIsMemoriesList(LIST.replace('memories', 'details')) && !fsr.fsIsMemoriesList(ITEM));
});

const NO_TILES = HTML.replace(/<img src="[^"]*deepzoom[^"]*"[^>]*>/g, '');

test('the number is the last item the page asked about', () => {
  assert.strictEqual(fsr.fsLastMemoryAsked([...asked(7, 50), ...asked(5550001, 10)]), '7');
  assert.strictEqual(fsr.fsLastMemoryAsked([{ name: 'https://example.com/service/memories/manager/artifacts/9/tags', startTime: 1 }]), null);
});

test('the item over the list is read with its words, place, date, contributor and file', async () => {
  const s = site();
  const r = await read({ site: s });
  assert.strictEqual(r.ok, true, r.error);
  assert.deepStrictEqual(r.memory, { memoryId: '5550001', url: ITEM, title: 'Calvin and Ethel at Fairview', description: 'On the porch.',
    place: 'Fairview, Ohio', date: '4 July 1901', contributor: 'colecousin', fileName: 'hartley-1901.jpg', mimeType: 'image/jpeg', category: 'PHOTO' });
  assert.strictEqual(r.sourceDate, '1901-07-04');
  assert.deepStrictEqual(r.file, { url: ORIGINAL, size: 2048 });
  assert.deepStrictEqual(r.missing, []);
  assert.strictEqual(s.calls.length, 3);
});

test('only a tagged person FamilySearch says has died is offered as a name', async () => {
  const r = await read();
  assert.deepStrictEqual(r.people, ['Calvin Hartley', 'Ethel Cole']);
  assert.deepStrictEqual(r.tagged.map((t) => t.living), [false, false, true, null]);
});

test('a second item opened over the list is never saved as the first', async () => {
  // The browser's list of requests was full, so it still names the first item:
  // the picture drawn is another's.
  const second = HTML.replace(/TH-1-2-3-4/g, 'TH-5-6-7-8');
  assert.match((await read({ html: second })).error, /could not make sure which item is open/);
  // Half way from one picture to the next.
  assert.match((await read({ html: HTML.replace('TH-1-2-3-4', 'TH-5-6-7-8') })).error, /still changing/);
  // With no picture drawn, nothing proves it: two files may both be scan.jpg.
  const s = site({ originalFilename: 'scan.jpg', mimeType: 'application/pdf' });
  assert.match((await read({ site: s, html: NO_TILES.replace('hartley-1901.jpg', 'scan.jpg') })).error,
    /could not make sure.*Press Share on the item/);
  assert.match((await read({ site: site({}, { tags: false }) })).error, /could not make sure.*Press Share/);
  assert.match((await read({ entries: [] })).error, /does not say which item this is.*Press Share/);
});

test('with no item open over the list, he is told to open one', async () => {
  const s = site();
  const r = await read({ site: s, html: HTML.slice(0, HTML.indexOf('<div aria-label="Image titled')) });
  assert.match(r.error, /no item is open/);
  assert.strictEqual(s.calls.length, 0);
});

test('at its own address, an item is read when the picture proves it or the page has asked about no other', async () => {
  // The picture drawn is the item's.
  assert.strictEqual((await read({ href: ITEM, entries: [] })).memory.place, 'Fairview, Ohio');
  assert.match((await read({ href: ITEM, html: HTML.replace(/TH-1-2-3-4/g, 'TH-5-6-7-8') })).error, /another item than the one in its address/);
  // No picture: the address was opened afresh, and the page asked about this item only.
  const untagged = site({}, { tags: false });
  assert.strictEqual((await read({ href: ITEM, html: NO_TILES })).memory.place, 'Fairview, Ohio');
  const u = await read({ href: ITEM, site: untagged });
  assert.deepStrictEqual([u.memory.title, u.memory.contributor, u.file, u.people], ['Calvin and Ethel at Fairview', 'colecousin', null, []]);
  const bare = await read({ href: ITEM, html: '<html><body><main></main></body></html>' });
  assert.deepStrictEqual(bare.missing, ['the place, the date and who added it (the page did not show them)']);
});

test('at its own address, another item reached with Next is never saved under this one', async () => {
  const full = asked(5550001, 1).concat(Array.from({ length: 250 }, (x, i) => ({ name: 'https://www.familysearch.org/a' + i, startTime: 20 + i })));
  const lists = { 'the page asked about another since': asked(5550001, 1).concat(asked(5550002, 9)),
    'the list of requests is full, so Next left no trace': full, 'the list names no item': [] };
  for (const [why, entries] of Object.entries(lists)) {
    for (const o of [{ site: site({}, { tags: false }) }, { html: NO_TILES }]) {
      const r = await read(Object.assign({ href: ITEM, entries }, o));
      assert.strictEqual(r.ok, false, why);
      assert.match(r.error, /could not make sure which item is open.*Press Share/, why);
    }
  }
});

test('a login in an address is taken out, whatever way the address is written', () => {
  const X = 'HARTLEY-LOGIN-0001';
  const S3 = 'https://x.s3.amazonaws.com/p.jpg?X-Amz-Date=1&X-Amz-Security-Token=' + X + '%2Fa%3D&X-Amz-Credential=' + X + '&X-Amz-Signature=' + X;
  const cases = [['a?ctx=1&session=' + X + '&_v=1', 'a?ctx=1&_v=1'], ['a?session=' + X + '&amp;_v=1', 'a?_v=1'], ['"a?session=' + X + '"', '"a"'],
    ['a?ctx=1&amp;session=' + X, 'a?ctx=1'], ['a?ctx=1\\u0026session=' + X + '"', 'a?ctx=1"'], ['a%3Fctx%3D1%26session%3D' + X + '%26_v%3D1', 'a%3Fctx%3D1%26_v%3D1'],
    [S3, 'https://x.s3.amazonaws.com/p.jpg?X-Amz-Date=1'],
    // The same login written elsewhere on the page goes too.
    ['<a href="a?session=' + X + '">x</a>{"login":"' + X + '"}', '<a href="a">x</a>{"login":""}'],
    ['a session = of words, ?q=session&obsession=1', 'a session = of words, ?q=session&obsession=1']];
  for (const [from, to] of cases) assert.strictEqual(stripLoginValues(from), to);
  assert.strictEqual(stripLoginValues('{"t":"HARTLEY-TOKEN-1234"}', 'HARTLEY-TOKEN-1234'), '{"t":""}');
});

test('a "slow down" stops the capture, and the login goes to FamilySearch only', async () => {
  const s = site({}, { status: 429 });
  const r = await read({ site: s });
  assert.deepStrictEqual([r.ok, r.slowDown, s.calls.length], [false, true, 1]);
  const f = site();
  for (const url of ['https://example.com/original.jpg', 'http://www.familysearch.org/original.jpg', 'nonsense']) {
    assert.strictEqual((await fsr.fsMemoryFile({ url, size: 1 }, deps(f, LIST))).ok, false);
  }
  assert.strictEqual(f.calls.length, 0);
  assert.match((await fsr.fsMemoryFile({ url: ORIGINAL, size: 9 }, deps(f, LIST))).error, /too small/);
  assert.match((await fsr.fsMemoryFile({ url: ORIGINAL, size: 2048 }, deps(site({}, { type: 'text/html' }), LIST))).error, /other than a picture/);
});

// The whole content.js on the page, as Chrome runs it.
function contentScript(url, page) {
  const listeners = [];
  const document = { cookie: '', doctype: null, body: { innerText: '', textContent: '' },
    documentElement: { cloneNode: () => ({ querySelector: () => null, getAttributeNames: () => [], outerHTML: page.html,
      querySelectorAll: (sel) => (sel === 'img' ? page.pictures || [] : []) }) },
    baseURI: url,
    scripts: [], images: [], querySelector: () => null, querySelectorAll: () => [], getElementById: () => null,
    get title() { return parse(page.html).title; }, get childNodes() { return parse(page.html).childNodes; } };
  const box = { document, location: new URL(url), navigator: { userAgent: 'test' }, URL, Blob, TextDecoder, setTimeout,
    clearTimeout, console, getComputedStyle: () => ({ display: 'block', visibility: 'visible' }), fetch: page.site.fetch,
    performance: { getEntriesByType: () => page.entries },
    FileReader: class { readAsDataURL() { this.result = 'data:image/jpeg;base64,QUJD'; setTimeout(() => this.onload(), 0); } },
    chrome: { runtime: { getManifest: () => ({ version: '9.9.9' }), onMessage: { addListener: (f) => listeners.push(f) } } } };
  box.window = box;
  box.self = box;
  vm.createContext(box);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'src', 'content.js'), 'utf8'), box);
  return (msg) => new Promise((resolve) => listeners[0](msg, {}, (r) => resolve(JSON.parse(JSON.stringify(r)))));
}

async function open(opts = {}) {
  const page = { html: opts.html || HTML, pictures: opts.pictures, site: opts.site || site(), entries: opts.entries || asked(5550001, 10) };
  const url = opts.url || LIST;
  const ask = contentScript(url, page);
  const p = await openPanel(Object.assign({}, opts, { url, respond: async (msg) => {
    const r = await ask(msg);
    if (opts.after) opts.after(msg, page);
    return r;
  } }));
  return Object.assign(p, { page });
}

test('Capture saves one bundle for the open item, with no living person\'s name in it but the data', async () => {
  const p = await open();
  assert.match(p.$('asset-status').textContent, /you have open over the list/);
  assert.strictEqual(p.$('people-list').children.length, 0);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const b = p.written[0];
  const cap = p.capJson(b);
  assert.deepStrictEqual([cap.url, cap.title, cap.source_type, cap.source_date, cap.repository],
    [ITEM, 'Calvin and Ethel at Fairview', 'photo', '1901-07-04', 'FamilySearch']);
  assert.deepStrictEqual([...cap.people], ['Calvin Hartley', 'Ethel Cole']);
  assert.match(cap.citation, /^"Calvin and Ethel at Fairview," FamilySearch Memories, contributed by colecousin \(https:.*5550001 : accessed/);
  assert.match(cap.notes, /Place on FamilySearch: Fairview, Ohio/);
  assert.match(cap.notes, /2 tagged people are living, or FamilySearch does not say/);
  assert.ok(!/Rose/.test(JSON.stringify(cap)));
  assert.deepStrictEqual(cap.assets.map((a) => [a.file, a.role, !!a.is_primary]),
    [['page-snapshot.html', 'webpage', false], ['record.jpg', 'record', true], ['record-data.json', 'site-data', false]]);
  const text = await b.assets.find((a) => a.filename === 'record-data.json').blob.text();
  const data = JSON.parse(text);
  assert.strictEqual(data.memory.imageSaved, true);
  assert.deepStrictEqual(data.tagged[2], { name: 'Rose Hartley', pid: 'KWCB-X7P', living: true });
  assert.ok(!/TOKEN|originalUrl|ArtCtx/.test(text));
});

test('no file of the bundle holds the login the page puts in its picture addresses', async () => {
  const p = await open({ site: site({ description: 'See https://www.familysearch.org/x?session=HARTLEY-LOGIN-0001' }) });
  await p.capture();
  const b = p.written[0];
  assert.ok(HTML.includes('HARTLEY-LOGIN') && b.pageHtml.includes('image_files/9/0_0.jpg?ctx=ArtCtxPublic&amp;_v=1'));
  const files = { 'page.html': b.pageHtml, 'capture.json': JSON.stringify(p.capJson(b)) };
  for (const a of b.assets) files[a.filename] = await a.blob.text();
  assert.ok(files['page-snapshot.html'].includes('image_files/'));
  for (const [name, text] of Object.entries(files)) assert.ok(!/HARTLEY-LOGIN|session=/.test(text), name);
});

const picture = (n) => ({ getAttribute: () => 'https://sg30p0.familysearch.org/picture-' + n + '.jpg', setAttribute() {}, removeAttribute() {} });

test('a "slow down" to the file saves nothing and asks for nothing more', async () => {
  for (const status of [429, 503]) {
    const s = site({}, { fileStatus: status });
    const p = await open({ site: s, pictures: [picture(1)] });
    p.$('cb-pagecopy').checked = false;
    await p.capture();
    assert.strictEqual(p.written.length, 0, String(status));
    assert.match(p.result(), status === 429 ? /slow down/ : /having trouble/);
    assert.ok(/original\.jpg/.test(s.calls[s.calls.length - 1].url));
  }
});

test('a "slow down" to a picture of the page copy saves nothing and asks for nothing more', async () => {
  const s = site({}, { pictureStatus: 429 });
  const p = await open({ site: s, pictures: [picture(1), picture(2)] });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /slow down/);
  assert.match(s.calls[s.calls.length - 1].url, /picture-1/);
});

test('an item with no picture or PDF keeps its details and the page, and says so', async () => {
  const p = await open({ site: site({ mimeType: 'text/plain', contentCategory: 'STORY' }) });
  await p.capture();
  const cap = p.capJson(p.written[0]);
  assert.deepStrictEqual(cap.assets.map((a) => a.role), ['webpage', 'site-data']);
  assert.strictEqual(cap.source_type, 'other');
  assert.match(p.result(), /file was not saved/);
  assert.strictEqual(JSON.parse(await p.written[0].assets.find((a) => a.role === 'site-data' || a.filename === 'record-data.json').blob.text()).memory.imageSaved, false);
});

test('an item the archive holds is said, and is saved again only on a second press', async () => {
  const p = await open({ seenIt: { 'fsmem:5550001': 'filed' } });
  await settle();
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /the archive already has this item/);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
});

test('another item opened while this one is being saved stops the save', async () => {
  const p = await open({ after: (msg, page) => {
    if (msg.action === 'familysearchMemoryFile') page.html = page.html.replace(/TH-1-2-3-4/g, 'TH-5-6-7-8').replace('hartley-1901', 'other');
  } });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /another item was opened/);
});
