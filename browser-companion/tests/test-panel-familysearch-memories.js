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
const DOWNLOAD = 'https://www.familysearch.org/memories/orchestration/download/5550001';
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
    if (at.includes('/memories/orchestration/download/')) {
      if (opts.storyStatus) return { ok: false, status: opts.storyStatus };
      if (opts.download) return { ok: true, status: 200, blob: async () => new Blob([opts.download.bytes], { type: opts.download.type }) };
      const text = (opts.stories || {})[at.split('/').pop()];
      return { ok: true, status: 200, blob: async () => new Blob([text === undefined ? STORY : text], { type: opts.storyType || 'text/plain;charset=utf-8' }) };
    }
    if (/picture-\d/.test(at)) return { ok: false, status: opts.pictureStatus || 404 };
    if (at.endsWith('/original.jpg')) {
      if (opts.fileStatus) return { ok: false, status: opts.fileStatus };
      return { ok: true, status: 200, blob: async () => new Blob([Buffer.alloc(2048)], { type: opts.type || 'image/jpeg' }) };
    }
    throw new Error('not an address the page itself uses: ' + url);
  } };
}
// A story: words where a photo has its picture, and always the same file name.
const STORY = 'The Barn at Fairview\n\nCalvin raised the barn in 1874, with  "every neighbour" on the ropes.\nEthel fed them all.\n\n' +
  'It stood until the storm of 1911 took the roof, and he would not hear of another being built in its place.\n';
const TWIN = STORY.replace('1874', '1879');
const VIEWER = /<div data-testid="image-viewer-fullscreen-container">.*?<\/div>/;
const storyPage = (text = STORY) => HTML.replace(VIEWER, () => '<div><article>' +
  text.split('\n').filter(Boolean).map((l) => '<p>' + l.replace(/ {2}/g, ' ').replace(/"/g, '&quot;') + '</p>').join('') + '</article></div>')
  .replace('hartley-1901.jpg', 'story.txt');
const storyItem = { mimeType: 'text/plain', category: 'STORY', contentCategory: 'STORY', originalFilename: 'story.txt' };
const downloads = (s) => s.calls.filter((c) => c.url.includes('/orchestration/download/')).length;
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
    place: 'Fairview, Ohio', date: '4 July 1901', contributor: 'colecousin', fileName: 'hartley-1901.jpg', mimeType: 'image/jpeg', category: 'PHOTO', storageName: 'TH-1-2-3-4' });
  assert.strictEqual(r.sourceDate, '1901-07-04');
  assert.deepStrictEqual(r.file, { url: ORIGINAL, size: 2048, download: DOWNLOAD });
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
  assert.match((await read({ entries: [] })).error, /does not say which item this is.*Close the item, open it again.*press Share/);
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
});

const INFO = HTML.slice(HTML.indexOf('<div role="tabpanel">'), HTML.indexOf('</aside>'));
test('with the Info tab not showing, nothing is saved and he is told to click it', async () => {
  const tagged = HTML.replace(INFO, '<div role="tabpanel"><p><strong>Tagged</strong></p></div>');
  const closed = HTML.replace(/<aside[\s\S]*<\/aside>/, '');
  for (const html of [tagged, closed]) {
    for (const href of [LIST, ITEM]) {
      const s = site();
      const r = await read({ site: s, html, href });
      assert.strictEqual(r.ok, false);
      assert.match(r.error, /Click the Info tab.*then press Capture again/);
      assert.strictEqual(s.calls.length, 0);
    }
  }
  assert.match((await read({ href: ITEM, html: '<html><body><main></main></body></html>' })).error, /Click the Info tab/);
});

test('a field the page marks empty is empty; one it does not show is said', async () => {
  const empty = await read({ html: HTML.replace('<p>Fairview, Ohio</p>', '<p><em>No place</em></p>') });
  assert.deepStrictEqual([empty.memory.place, empty.missing], [null, []]);
  const gone = await read({ html: HTML.replace('<strong>Date</strong><br><p>4 July 1901</p>', '') });
  assert.deepStrictEqual([gone.memory.date, gone.missing], [null, ['the date (the page did not show it)']]);
  const blank = await read({ html: HTML.replace('<p>Fairview, Ohio</p>', '') });
  assert.deepStrictEqual(blank.missing, ['the place (the page did not show it)']);
});

test('the place, date and contributor of another item are never saved with this picture', async () => {
  // The picture is this item's; the panel still holds another's words.
  const other = { title: ['<p>Calvin and Ethel at Fairview</p>', '<p>The barn</p>'], file: ['hartley-1901.jpg', 'barn.jpg'] };
  for (const change of [[other.title, other.file], [other.title], [other.file]]) {
    const html = change.reduce((h, [from, to]) => h.replace(from, to), HTML);
    for (const href of [LIST, ITEM]) assert.match((await read({ html, href })).error, /could not make sure/);
  }
  // An untitled item is known by its file name.
  const untitled = await read({ site: site({ title: '' }), html: HTML.replace(other.title[0], '<p><em>No title</em></p>') });
  assert.strictEqual(untitled.ok, true, untitled.error);
});

test('at its own address, another item reached with Next is never saved under this one', async () => {
  const full = asked(5550001, 1).concat(Array.from({ length: 250 }, (x, i) => ({ name: 'https://www.familysearch.org/a' + i, startTime: 20 + i })));
  const lists = { 'the page asked about another since': asked(5550001, 1).concat(asked(5550002, 9)),
    'the list of requests is full, so Next left no trace': full, 'the list names no item': [] };
  for (const [why, entries] of Object.entries(lists)) {
    for (const o of [{ site: site({}, { tags: false }) }, { html: NO_TILES }]) {
      const r = await read(Object.assign({ href: ITEM, entries }, o));
      assert.strictEqual(r.ok, false, why);
      assert.match(r.error, /could not make sure which item is open.*Reload the page, then press Capture/, why);
      assert.ok(!/Share/.test(r.error), why);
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
  const big = { fetch: async () => ({ ok: true, status: 200, blob: async () => new Blob([Buffer.alloc(40000)], { type: 'image/jpeg' }) }) };
  const differs = await fsr.fsMemoryFile({ url: ORIGINAL, size: 90000 }, Object.assign(deps(f, LIST), big));
  assert.match(differs.sizeNote, /40,000 bytes.*90,000/);
  assert.strictEqual((await fsr.fsMemoryFile({ url: ORIGINAL, size: 40000 }, Object.assign(deps(f, LIST), big))).sizeNote, undefined);
  assert.match((await fsr.fsMemoryFile({ url: ORIGINAL, size: 2048 }, deps(site({}, { type: 'text/html' }), LIST))).error, /other than a picture/);
});

// The whole content.js on the page, as Chrome runs it.
function contentScript(url, page) {
  const listeners = [];
  const document = { cookie: '', doctype: null, body: { innerText: '', textContent: '' },
    documentElement: { cloneNode: () => ({ querySelector: () => null, getAttributeNames: () => [], outerHTML: page.html,
      querySelectorAll: (sel) => (sel === 'img' ? page.pictures || [] : /stylesheet/.test(sel) ? page.sheets || [] : []) }) },
    baseURI: url,
    scripts: [], images: [], querySelector: () => null, querySelectorAll: () => [], getElementById: () => null,
    get title() { return parse(page.html).title; }, get childNodes() { return parse(page.html).childNodes; } };
  const box = { document, location: new URL(url), navigator: { userAgent: 'test' }, URL, Blob, TextDecoder, setTimeout,
    clearTimeout, console, getComputedStyle: () => ({ display: 'block', visibility: 'visible' }), fetch: (u, init) => page.site.fetch(u, init),
    performance: { now: () => page.now || 0, getEntriesByType: () => page.entries, setResourceTimingBufferSize: (n) => { page.keeps = n; } },
    FileReader: class { readAsDataURL(blob) {
      blob.arrayBuffer().then((b) => { this.result = 'data:x/x;base64,' + Buffer.from(b).toString('base64'); this.onload(); });
    } },
    chrome: { runtime: { getManifest: () => ({ version: '9.9.9' }), onMessage: { addListener: (f) => listeners.push(f) } } } };
  box.window = box;
  box.self = box;
  vm.createContext(box);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'src', 'content.js'), 'utf8'), box);
  return (msg) => new Promise((resolve) => listeners[0](msg, {}, (r) => resolve(JSON.parse(JSON.stringify(r)))));
}

async function open(opts = {}) {
  const page = { html: opts.html || HTML, pictures: opts.pictures, site: opts.site || site(), entries: opts.entries || asked(5550001, 10) };
  if (opts.page) Object.assign(page, opts.page);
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
  assert.match(p.$('asset-status').textContent, /the photo, document or story you have open over the list/);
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
  assert.ok(!/living|tagged/.test(cap.notes + p.result()), 'nothing is said of the living');
  assert.ok(!/Rose/.test(JSON.stringify(cap)));
  assert.deepStrictEqual(cap.assets.map((a) => [a.file, a.role, !!a.is_primary]),
    [['page-snapshot.html', 'webpage', false], ['record.jpg', 'record', true], ['record-data.json', 'site-data', false]]);
  const text = await b.assets.find((a) => a.filename === 'record-data.json').blob.text();
  const data = JSON.parse(text);
  assert.strictEqual(data.memory.imageSaved, true);
  assert.strictEqual(data.memory.storageName, 'TH-1-2-3-4'); // the name its thumbnails go by, for Seen It
  assert.strictEqual(data.taggedLivingOrUnknown, 2);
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
  const p = await open({ site: site({ mimeType: 'audio/mpeg', category: 'AUDIO', contentCategory: 'AUDIO' }) });
  await p.capture();
  const cap = p.capJson(p.written[0]);
  assert.deepStrictEqual(cap.assets.map((a) => a.role), ['webpage', 'site-data']);
  assert.strictEqual(cap.source_type, 'other');
  assert.match(p.result(), /The item’s file was not saved/);
  assert.ok(!/full record image/.test(p.result()), 'said once');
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

// The next item, opened with Next over the same list: the address does not change.
const NEXT = { id: 5550002, apid: 'TH-5-6-7-8', title: 'The barn', originalFilename: 'barn.jpg', originalUrl: ORIGINAL };
function next(p) {
  p.page.html = HTML.replace(/TH-1-2-3-4/g, 'TH-5-6-7-8').replace(/Calvin and Ethel at Fairview/g, 'The barn').replace('hartley-1901', 'barn');
  p.page.entries = p.page.entries.concat(asked(5550002, 50));
  p.page.site.fetch = site(NEXT).fetch;
}
async function type(p, id, value) {
  await p.$(id).fire('focus');
  p.$(id).value = value;
  await p.$(id).fire('input');
  await settle();
}
async function drop(p, name) {
  const picker = p.doc.body.children.find((c) => c.type === 'file');
  picker.files = [Object.assign(new Blob(['mine']), { name })];
  await picker.fire('change');
  await settle();
}
const CLEARED = /What you entered for the last item was cleared/;

test('what he typed and dropped in for one item is never saved with the next', async () => {
  for (const first of [true, false]) { // the first item saved, or only typed for
    const p = await open();
    await type(p, 'f-title', 'Grandpa on the porch');
    await type(p, 'f-date', '1901');
    await type(p, 'f-notes', 'Told by Aunt Rose');
    p.$('f-add-person').value = 'Sadie Quill';
    await p.$('btn-add-person').fire('click');
    await drop(p, 'porch.png');
    if (first) {
      await p.capture();
      const own = p.capJson(p.written[0]);
      assert.deepStrictEqual([own.title, own.source_date], ['Grandpa on the porch', '1901']);
      assert.ok(p.files(p.written[0]).includes('record.png') && /Aunt Rose/.test(own.notes));
    }
    next(p);
    await p.capture();
    assert.match(p.result(), CLEARED);
    const b = p.written[p.written.length - 1];
    const cap = p.capJson(b);
    assert.match(cap.url, /5550002$/);
    assert.deepStrictEqual([cap.title, cap.source_date], ['The barn', '1901-07-04']);
    assert.ok(!/Aunt Rose|Grandpa|Sadie/.test(JSON.stringify(cap)), JSON.stringify(cap));
    assert.ok(p.files(b).includes('record.jpg') && !p.files(b).includes('record.png'));
  }
});

test('what he types after pressing Next is kept for that item, and the last item\'s words go when he starts', async () => {
  const p = await open();
  await type(p, 'f-notes', 'Told by Aunt Rose');
  await p.capture();
  next(p);
  await type(p, 'f-title', 'Our barn');
  assert.strictEqual(p.$('f-notes').value, '');
  assert.match(p.$('recipe-banner').textContent, CLEARED);
  await drop(p, 'barn.png');
  await p.capture();
  const cap = p.capJson(p.written[1]);
  assert.strictEqual(cap.title, 'Our barn');
  assert.ok(!/Rose/.test(cap.notes) && p.files(p.written[1]).includes('record.png'));
  assert.ok(!CLEARED.test(p.result()));
});

test('a file dropped in for the next item stays when the last item\'s words are cleared', async () => {
  const p = await open();
  await type(p, 'f-notes', 'Told by Aunt Rose');
  next(p);
  await drop(p, 'barn.png');
  assert.strictEqual(p.$('f-notes').value, '');
  await p.capture();
  assert.ok(p.files(p.written[0]).includes('record.png'));
});

test('saving the same item again keeps what he typed', async () => {
  const p = await open();
  await type(p, 'f-title', 'Grandpa on the porch');
  await p.capture();
  await drop(p, 'porch.png');
  await p.capture();
  assert.strictEqual(p.capJson(p.written[1]).title, 'Grandpa on the porch');
  assert.ok(p.files(p.written[1]).includes('record.png') && !CLEARED.test(p.result()));
});

test('the browser is asked to keep a longer list of requests, and a list that was full already proves nothing', async () => {
  const many = (n) => Array.from({ length: n }, (x, i) => ({ name: 'https://www.familysearch.org/a' + i, startTime: 20 + i }));
  const story = { url: ITEM, html: NO_TILES };
  const p = await open(Object.assign({}, story));
  assert.ok(p.page.keeps >= 5000);
  p.page.entries = p.page.entries.concat(many(400));
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const full = await open(Object.assign({ entries: asked(5550001, 1).concat(many(250)) }, story));
  await full.capture();
  assert.strictEqual(full.written.length, 0);
  assert.match(full.result(), /Reload the page, then press Capture/);
});

test('an untagged photo at its own address says why its file was not saved', async () => {
  const p = await open({ url: ITEM, site: site({}, { tags: false }) });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.match(p.result(), /no one is tagged in it/);
  assert.ok(!/gave no picture/.test(p.result()));
});

test('a file of another size than FamilySearch states is saved, and the notes say so', async () => {
  const s = site({ size: 90000 });
  const answer = s.fetch;
  s.fetch = async (u, init) => (/original\.jpg/.test(u)
    ? { ok: true, status: 200, blob: async () => new Blob([Buffer.alloc(40000)], { type: 'image/jpeg' }) } : answer(u, init));
  const p = await open({ site: s });
  await p.capture();
  assert.ok(p.files(p.written[0]).includes('record.jpg'));
  assert.match(p.capJson(p.written[0]).notes, /40,000 bytes/);
  assert.match(p.result(), /40,000 bytes/);
});

test('the page copy asks for at most 120 pictures, whether they come or not', async () => {
  const s = site();
  const p = await open({ site: s, pictures: Array.from({ length: 300 }, (x, i) => picture(i + 1)) });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.strictEqual(s.calls.filter((c) => /picture-\d/.test(c.url)).length, 120);
});

test('pictures that do not come leave the page copy its style sheets, at most 40 of them', async () => {
  const s = site();
  const answer = s.fetch;
  s.fetch = async (u, init) => (/sheet-\d/.test(u) ? (s.calls.push({ url: u }), { ok: false, status: 404 }) : answer(u, init));
  const sheet = (n) => ({ getAttribute: () => 'https://www.familysearch.org/sheet-' + n + '.css' });
  const p = await open({ site: s, pictures: Array.from({ length: 300 }, (x, i) => picture(i + 1)),
    page: { sheets: Array.from({ length: 60 }, (x, i) => sheet(i + 1)) } });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.strictEqual(s.calls.filter((c) => /sheet-\d/.test(c.url)).length, 40);
});

test('after he reloads the item\'s page as told, the panel reaches the new page and keeps his words', async () => {
  const p = await open({ url: ITEM });
  await type(p, 'f-notes', 'Told by Aunt Rose');
  const reached = [];
  p.chrome.scripting.executeScript = async (o) => { reached.push(o.target.tabId); };
  await p.navigate(ITEM);
  await settle();
  assert.deepStrictEqual(reached, [p.tab.id]);
  assert.strictEqual(p.$('f-notes').value, 'Told by Aunt Rose');
});

test('a story over the list is known by its own words, tagged or not', async () => {
  for (const tags of [true, false]) {
    const s = site(storyItem, { tags });
    const r = await read({ site: s, html: storyPage() });
    assert.strictEqual(r.ok, true, r.error);
    assert.deepStrictEqual([r.memory.memoryId, r.memory.title, r.memory.contributor], ['5550001', 'Calvin and Ethel at Fairview', 'colecousin']);
    assert.strictEqual(downloads(s), 1);
  }
});

test('a story is never saved as another: its title and file name alone prove nothing', async () => {
  // The number the page last named is another story's, with the same title and story.txt.
  for (const tags of [true, false]) {
    const r = await read({ site: site(storyItem, { tags, stories: { 5550001: TWIN } }), html: storyPage() });
    assert.strictEqual(r.ok, false);
    assert.match(r.error, /could not make sure which item is open: the words on the page.*Close the item, open it again.*press Share/);
  }
  // Its words match, but the panel beside it still names another item.
  const s = site(Object.assign({}, storyItem, { title: 'The mill' }));
  assert.match((await read({ site: s, html: storyPage() })).error, /could not make sure/);
  assert.strictEqual(downloads(s), 0);
  // A few words could be on any page: they count only with details that agree.
  const short = { stories: { 5550001: 'Fairview.' } };
  assert.strictEqual((await read({ site: site(storyItem, Object.assign({ tags: false }, short)), html: storyPage('Fairview.') })).ok, false);
  assert.strictEqual((await read({ site: site(storyItem, short), html: storyPage('Fairview.') })).ok, true);
  // No words at all.
  assert.strictEqual((await read({ site: site(storyItem, { stories: { 5550001: '' } }), html: storyPage() })).ok, false);
});

test('a long story of which the page shows only the start is known by that start and its title', async () => {
  const long = STORY + 'He kept the beams. '.repeat(60);
  const html = storyPage(long.slice(0, 600));
  assert.strictEqual((await read({ site: site(storyItem, { stories: { 5550001: long } }), html })).ok, true);
  assert.strictEqual((await read({ site: site(storyItem, { tags: false, stories: { 5550001: long } }), html })).ok, false);
});

test('a PDF over the list still needs its Share link, and its file is not asked for as a story', async () => {
  const s = site({ mimeType: 'application/pdf' });
  assert.match((await read({ site: s, html: NO_TILES })).error, /could not make sure.*Press Share/);
  assert.strictEqual(downloads(s), 0);
});

test('Capture saves a story\'s words exactly as FamilySearch gives them, asked for once', async () => {
  const words = 'Se\u00f1or Hartley\u2019s barn\r\n' + STORY;
  for (const [url, tags] of [[LIST, true], [LIST, false], [ITEM, true], [ITEM, false]]) {
    const s = site(storyItem, { tags, stories: { 5550001: words } });
    const p = await open({ url, site: s, html: storyPage(words.replace('\r', '')), realBytes: true,
      // He opened a photo before this story, so the page has asked about both.
      entries: url === LIST ? asked(5550009, 1).concat(asked(5550001, 10)) : undefined });
    await p.capture();
    assert.strictEqual(p.written.length, 1, p.result());
    const b = p.written[0];
    const cap = p.capJson(b);
    assert.deepStrictEqual(cap.assets.map((a) => [a.file, a.role, !!a.is_primary]),
      [['page-snapshot.html', 'webpage', false], ['record.txt', 'record', true], ['record-data.json', 'site-data', false]]);
    const got = Buffer.from(await b.assets.find((a) => a.filename === 'record.txt').blob.arrayBuffer());
    assert.ok(got.equals(Buffer.from(words, 'utf8')), 'byte for byte');
    assert.deepStrictEqual([cap.url, cap.source_type], [ITEM, 'other']);
    assert.ok(!/not saved/.test(p.result()), p.result());
    assert.strictEqual(downloads(s), 1);
    for (const a of b.assets) assert.ok(!/HARTLEY-LOGIN|TOKEN/.test(await a.blob.text()), a.filename);
  }
});

test('pressing Next while a story is being saved stops the save, even to one of the same title', async () => {
  const p = await open({ site: site(storyItem), html: storyPage(), after: (msg, page) => {
    if (msg.action === 'familysearchMemoryFile') page.html = storyPage(TWIN);
  } });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /another item was opened/);
});

test('a "slow down" to a story\'s words saves nothing, and a refusal says why', async () => {
  for (const [status, says] of [[429, /slow down/], [503, /having trouble/], [404, /HTTP 404/]]) {
    const s = site(storyItem, { storyStatus: status });
    const p = await open({ site: s, html: storyPage() });
    await p.capture();
    assert.strictEqual(p.written.length, 0);
    assert.match(p.result(), says);
    assert.strictEqual(downloads(s), 1);
  }
  const page = await read({ site: site(storyItem, { storyType: 'text/html' }), html: storyPage() });
  assert.match(page.error, /something other than the story/);
});

// FamilySearch's own description of an item can name an address with nothing at it.
const PAGE = Buffer.concat([Buffer.from([0xff, 0xd8, 0xff]), Buffer.from('a page of the Fairview book')]);
const fileCalls = (s) => s.calls.map((c) => c.url).filter((u) => /original\.jpg|orchestration\/download/.test(u));

test('when the address FamilySearch gives has no file, the one its Download button uses is asked once', async () => {
  for (const [type, ext, mimeType] of [['image/jpeg', 'jpg', 'image/jpeg'], ['image/png', 'png', 'image/jpeg'], ['application/pdf', 'pdf', 'image/jpeg']]) {
    const s = site({ mimeType, category: 'IMAGE', contentCategory: 'DOCUMENT', size: PAGE.length },
      { fileStatus: 404, download: { bytes: PAGE, type } });
    const p = await open({ site: s, realBytes: true });
    await p.capture();
    assert.strictEqual(p.written.length, 1, p.result());
    const record = p.written[0].assets.find((a) => a.filename === 'record.' + ext);
    assert.ok(record, p.files(p.written[0]).join());
    assert.ok(Buffer.from(await record.blob.arrayBuffer()).equals(PAGE), 'byte for byte');
    assert.deepStrictEqual(fileCalls(s), [ORIGINAL, DOWNLOAD]);
    assert.ok(!/not saved/.test(p.result()), p.result());
    assert.match(p.$('handoff-title').textContent, /Saved\. Nothing is lost/);
  }
});

test('an item described without an address for its file is asked for as Download asks', async () => {
  const s = site({ originalUrl: null, size: PAGE.length }, { download: { bytes: PAGE, type: 'image/jpeg' } });
  const p = await open({ site: s });
  await p.capture();
  assert.ok(p.files(p.written[0]).includes('record.jpg'), p.result());
  assert.deepStrictEqual(fileCalls(s), [DOWNLOAD]);
});

test('only "nothing here" leads to the Download address, and a "slow down" there saves nothing', async () => {
  for (const status of [401, 403, 429, 500, 503]) {
    const s = site({}, { fileStatus: status, download: { bytes: PAGE, type: 'image/jpeg' } });
    const p = await open({ site: s });
    await p.capture();
    assert.deepStrictEqual(fileCalls(s), [ORIGINAL], String(status));
  }
  const s = site({}, { fileStatus: 404, storyStatus: 429 });
  const p = await open({ site: s });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /slow down/);
  assert.deepStrictEqual(fileCalls(s), [ORIGINAL, DOWNLOAD]);
});

test('a picture from the Download address is not saved when another item was opened meanwhile', async () => {
  const p = await open({ site: site({}, { fileStatus: 404, download: { bytes: PAGE, type: 'image/jpeg' } }), after: (msg, page) => {
    if (msg.action === 'familysearchMemoryFile') page.html = page.html.replace(/TH-1-2-3-4/g, 'TH-5-6-7-8');
  } });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /another item was opened/);
});

test('when the file cannot be had, the headline says so and what to do, not that nothing is lost', async () => {
  const s = site({}, { fileStatus: 404, storyStatus: 404 });
  const p = await open({ site: s });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.deepStrictEqual(fileCalls(s), [ORIGINAL, DOWNLOAD]);
  const says = /details were saved, but its file was not: download the file on FamilySearch, drop it into the panel and press Capture again/;
  assert.match(p.$('handoff-title').textContent, says);
  assert.ok(!/Nothing is lost/.test(p.$('handoff-title').textContent));
  assert.match(p.result(), /FamilySearch has no file for this item \(HTTP 404\)/);
  assert.ok(!/check the page/.test(p.result()));
  assert.match(p.capJson(p.written[0]).notes, /file was not saved.*drop it into the panel/);
  // The next capture that has its file is headed as before.
  s.fetch = site().fetch;
  await p.capture();
  assert.match(p.$('handoff-title').textContent, /Saved\. Nothing is lost/);
});

// The number the page last named can be out of date: another story's, or this one's
// before it was added to. What is on the page must end where the saved words end.
const OPENING = STORY + 'The beams had come from the old mill on the Fairview road, and Ethel kept the date cut in one of them.\n';
test('a story that goes on otherwise than the fetched one is refused, however alike they start', async () => {
  assert.ok(OPENING.replace(/\W/g, '').length > 200);
  const shown = OPENING + 'He kept the beams for a shed, and it stands yet.\n';
  const stale = {
    'the same first 200 letters, another ending': OPENING + 'He sold the beams to a man from Millbrook.\n',
    'only the opening of the one shown': OPENING,
    'its first paragraph alone': STORY.split('\n\n').slice(0, 2).join('\n\n'),
    'its last paragraphs alone': shown.slice(shown.indexOf('It stood')),
    'a middle line': 'It stood until the storm of 1911 took the roof, and he would not hear of another being built in its place.',
    'one word of it': 'Fairview',
  };
  const asText = (tag, cls, sep) => (text) => HTML.replace(VIEWER, () => '<div class="viewer"><div class="body">' + (sep
    ? text.trim().replace(/"/g, '&quot;').replace(/\n+/g, sep)
    : text.split('\n').filter(Boolean).map((l) => '<' + tag + cls + '>' + l.replace(/"/g, '&quot;') + '</' + tag + '>').join('')) +
    '</div><div class="pictures"><p class="caption">The barn in 1880</p></div></div>').replace('hartley-1901.jpg', 'story.txt');
  const ways = { paragraphs: asText('p', ''), 'paragraphs with a class': asText('p', ' class="css-1"'), lines: asText('div', ''),
    'line breaks': asText('', '', '<br>'), 'one piece of text': asText('', '', '\n') };
  for (const [way, page] of Object.entries(ways)) {
    for (const tags of [true, false]) {
      for (const [why, text] of Object.entries(stale)) {
        const r = await read({ site: site(storyItem, { tags, stories: { 5550001: text } }), html: page(shown) });
        assert.strictEqual(r.ok, false, [way, why, tags].join(', '));
        assert.match(r.error, /the words on the page are not the ones.*Close the item, open it again/);
      }
      const right = await read({ site: site(storyItem, { tags, stories: { 5550001: shown } }), html: page(shown) });
      assert.strictEqual(right.ok, true, [way, tags, right.error].join(', '));
    }
  }
});

test('a story whose words are the title above it is not proven by that title', async () => {
  const html = storyPage(STORY).replace(/Calvin and Ethel at Fairview/g, 'Fairview');
  const s = site(Object.assign({}, storyItem, { title: 'Fairview' }), { stories: { 5550001: 'Fairview' } });
  assert.strictEqual((await read({ site: s, html })).ok, false);
});

test('a page showing only the start of a story is compared in all it shows', async () => {
  const start = OPENING + 'He kept the beams.';
  const long = (end) => start + end + ' And so on.'.repeat(40);
  const html = storyPage(start + ' For a shed');
  assert.strictEqual((await read({ site: site(storyItem, { stories: { 5550001: long(' For a shed') } }), html })).ok, true);
  assert.strictEqual((await read({ site: site(storyItem, { stories: { 5550001: long(' To sell') } }), html })).ok, false);
});

test('with the browser\'s list full before the panel opened, a story is saved only once it is opened again', async () => {
  const many = Array.from({ length: 250 }, (x, i) => ({ name: 'https://www.familysearch.org/a' + i, startTime: 20 + i }));
  const s = site(storyItem);
  const p = await open({ site: s, html: storyPage(), entries: asked(5550001, 10).concat(many), page: { now: 1000 } });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /could not make sure which item is open.*Close the item, open it again, then press Capture/);
  assert.strictEqual(downloads(s), 0);
  p.page.entries = p.page.entries.concat(asked(5550001, 2000));
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
});

test('a story at its own address is saved however full the list of requests is', async () => {
  const many = Array.from({ length: 250 }, (x, i) => ({ name: 'https://www.familysearch.org/a' + i, startTime: 20 + i }));
  const r = await read({ href: ITEM, site: site(storyItem), html: storyPage(), entries: asked(5550001, 10).concat(many) });
  assert.strictEqual(r.ok, true, r.error);
});

test('a story changed to a longer one of the same title while it is saved is not saved', async () => {
  const p = await open({ site: site(storyItem), html: storyPage(), after: (msg, page) => {
    if (msg.action === 'familysearchMemoryFile') page.html = storyPage(STORY + 'He kept the beams.\n');
  } });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /another item was opened/);
});
