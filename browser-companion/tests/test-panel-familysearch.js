// The capture panel driven end to end on FamilySearch pages, without a browser
// (tests/panel-harness.js). The content script is played by the real
// lib/familysearch-record.js over a scripted FamilySearch that answers from
// the fixture (tests/fixtures/capture-samples/familysearch-gedcomx.json:
// fictional Hartleys, invented ARKs), so what the panel stages is what the
// companion would stage from those answers.
//
// What it guards, in the human's terms:
//   - Capture on a record saves FamilySearch's own data and citation with the
//     image, titled and filed from the record's own data (a census as a
//     census, a death index by the death, not the index's first year);
//   - a restricted (center-only) image is said up front - the line turns
//     amber, "data only" - and the record still saves, with a note saying why;
//   - what she typed wins, and is what was in the form when she pressed
//     Capture; a new record starts fresh;
//   - the second person on the same image does not download it again;
//   - her FamilySearch login is in nothing the panel saves.
//
//   node --test browser-companion/tests/test-panel-familysearch.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const { openPanel, settle, tick, holdFirst, PORT_CLOSED } = require('./panel-harness.js');
const fsr = require('../src/lib/familysearch-record.js');

const FIX = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures',
  'capture-samples', 'familysearch-gedcomx.json'), 'utf8'));
const TOKEN = 'fs-session-SECRET-0000';

const ark = (id) => 'https://www.familysearch.org/ark:/61903/1:1:' + id;
const CALVIN = ark('HRT1-CEN1');
const HARRIET = ark('HRT1-CEN2');
const ETHEL = ark('HRT1-DTH1');
const RESTRICTED = ark('HRT1-RST1'); // Calvin's record, pointing at a restricted image
const VIEWER = 'https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG1';
const FROM_RECORD = VIEWER + '?view=index&personArk=%2Fark%3A%2F61903%2F1%3A1%3AHRT1-CEN1&action=view';

// A bare film image (no record behind it), recorded live: its description,
// and the film viewer's two answers (film, DGS, catalog entry, image list).
const LIVE = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures',
  'capture-samples', 'familysearch-film-images.json'), 'utf8'));
Object.assign(FIX.images, LIVE.images);
const LIVE_ID = '3Q9M-CSVG-HDJG';
const FILM_IMAGE = 'https://www.familysearch.org/ark:/61903/3:1:' + LIVE_ID + '?lang=en&i=10';
const FILM_TITLE = 'Deeds, 1785-1851; ark:/61903/3:1:' + LIVE_ID; // the live page's own title
function filmData(dgs) {
  const fd = JSON.parse(JSON.stringify(LIVE.filmData[dgs]));
  fd.images = Array.from({ length: fd.imageCount },
    (_, i) => fd.imagesKept[i] || 'https://familysearch.org/ark:/61903/3:1:TRIMMED-' + i + '/image.xml');
  delete fd.imageCount;
  delete fd.imagesKept;
  return fd;
}

// A record whose image is restricted: the census record, re-pointed at IMG2.
FIX.records['HRT1-RST1'] = JSON.parse(JSON.stringify(FIX.records['HRT1-CEN1'])
  .replace(/1:1:HRT1-CEN1/g, '1:1:HRT1-RST1').replace(/3:1:HRT1-IMG1/g, '3:1:HRT1-IMG2'));

// FamilySearch, scripted. `over`: answers to replace, by part of the address
// (a status number, or a function returning a promise to hold one back).
function familysearch(over = {}) {
  const calls = [];
  const fetch = async (url, init) => {
    const h = (init && init.headers) || {};
    calls.push({ url, auth: !!h.Authorization, range: !!h.Range });
    const k = Object.keys(over).find((x) => url.indexOf(x) >= 0);
    if (k) {
      const v = typeof over[k] === 'function' ? await over[k]() : over[k];
      if (typeof v === 'number') return { ok: false, status: v, text: async () => '' };
      if (v) return v;
    }
    const j = (x) => ({ ok: true, status: 200, text: async () => JSON.stringify(x) });
    if (/\/search\/filmdatainfo\/image-data$/.test(url)) {
      const a = JSON.parse(init.body).args;
      const id = (/3:1:([A-Z0-9-]+)$/.exec(a.imageURL) || [])[1];
      return LIVE.imageData[id] ? j(LIVE.imageData[id]) : { ok: false, status: 404, text: async () => '' };
    }
    if (/\/search\/filmdatainfo\/film-data$/.test(url)) {
      const a = JSON.parse(init.body).args;
      return LIVE.filmData[a.dgsNum] ? j(filmData(a.dgsNum)) : { ok: false, status: 404, text: async () => '' };
    }
    let m = /\/ark:\/61903\/1:1:([A-Z0-9-]+)$/.exec(url);
    if (m && FIX.records[m[1]]) return j(FIX.records[m[1]]);
    m = /\/ark:\/61903\/3:1:([A-Z0-9-]+)$/.exec(url);
    if (m && FIX.images[m[1]]) return j(FIX.images[m[1]]);
    if (/dist\.jpg$/.test(url)) {
      return { ok: true, status: 200, blob: async () => new Blob([Buffer.alloc(40 * 1024)], { type: 'image/jpeg' }) };
    }
    return { ok: false, status: 404, text: async () => '' };
  };
  return { calls, fetch };
}

// Hold back the FIRST answer for an address until release(); later ones answer
// normally (a capture asks again, and must not wait forever).
function holdOnce() {
  const h = { release: null, used: false };
  h.answer = () => {
    if (h.used) return null;
    h.used = true;
    return new Promise((r) => { h.release = () => r(null); });
  };
  return h;
}

// What the page's Full-Text panel shows in the test now (null: the page has none).
const FULLTEXT = { text: null };

// The content script on these pages, as content.js composes the lib.
function site(service) {
  let cache = null; // the description content.js keeps between the check and the fetch
  return async (msg, tab) => {
    const deps = { fetch: service.fetch, base: tab.url, token: TOKEN,
      toBase64: async (b) => Buffer.from(await b.arrayBuffer()).toString('base64') };
    const rec = fsr.fsParseRecordPage(tab.url);
    switch (msg.action) {
      case 'prefill':
        return {
          ok: true,
          prefill: {
            url: tab.url, title: 'Calvin Hartley • United States Census, 1880 • FamilySearch', people: [],
            recipeHint: 'familysearch', familysearchRecord: !!rec,
            familysearchImagePage: !!fsr.fsParseImagePage(tab.url),
            familysearchImageViewer: !rec && !!fsr.fsImageIdFromHref(tab.url),
            familysearchImageId: rec ? null : fsr.fsImageIdFromHref(tab.url),
          },
        };
      case 'familysearchImageCheck': {
        if (rec) {
          const info = await fsr.fsRecordInfo(tab.url, deps);
          if (!info.ok) return { ok: false, error: info.error };
          const check = await fsr.fsImageCheck(info.record.imageId, deps);
          return Object.assign({}, check, { record: true, fsId: info.record.fsId,
            title: [info.record.name, info.record.collection].filter(Boolean).join(' - ') || null });
        }
        if (fsr.fsParseImagePage(tab.url)) {
          const id = fsr.fsParseImagePage(tab.url).imageId;
          const desc = await fsr.fsImageDescription(id, deps);
          cache = { id, desc };
          const info = fsr.fsImageInfoFrom(id, null, { title: FILM_TITLE });
          return Object.assign({ record: false, filmImage: true, title: info.catalogTitle ? fsr.fsImageTitle(info) : null },
            await fsr.fsImageCheck(id, deps, desc));
        }
        return Object.assign({ record: false }, await fsr.fsImageCheck(fsr.fsImageIdFromHref(tab.url), deps));
      }
      case 'familysearchImageInfo': {
        const id = fsr.fsParseImagePage(tab.url).imageId;
        const film = await fsr.fsFilmData(id, deps);
        const info = fsr.fsImageInfoFrom(id, film, { title: FILM_TITLE });
        return { ok: true, info, title: fsr.fsImageTitle(info), citation: fsr.fsImageCitation(info, msg.accessed),
          warning: film.error ? 'the film and image number were not saved: ' + film.error : null, slowDown: film.slowDown };
      }
      case 'familysearchRecordInfo': {
        const info = await fsr.fsRecordInfo(tab.url, deps);
        if (info.ok) info.bundleTitle = fsr.fsTitle(info.record, msg.formTitle, '');
        return info;
      }
      case 'familysearchImage': {
        const id = msg.imageId || fsr.fsImageIdFromHref(tab.url);
        const r = await fsr.fsImage(id, deps, cache && cache.id === id ? cache.desc : undefined);
        cache = null;
        return r;
      }
      case 'familysearchFullText': {
        // The page's Full-Text panel, when the test opened one (FULLTEXT.text).
        const doc = { querySelector: () => (FULLTEXT.text == null ? null : { textContent: FULLTEXT.text }) };
        return fsr.fsFullTextFrom(doc, tab.url, msg.imageId);
      }
      case 'pagehtml': return { ok: true, html: '<html>FamilySearch page ' + tab.url + '</html>' };
      case 'singlefile': return { ok: true, html: '<html>copy of ' + tab.url + '</html>' };
      default: return { ok: false, error: 'unexpected ' + msg.action };
    }
  };
}

async function open(url, opts = {}) {
  const service = opts.service || familysearch(opts.over);
  const respond = opts.wrap ? opts.wrap(site(service)) : site(service);
  const p = await openPanel({ url, respond, seenIt: opts.seenIt, storage: opts.storage });
  p.service = service;
  return p;
}
const asset = (spec, name) => spec.assets.find((a) => a.filename === name);
const recordData = async (spec) => JSON.parse(await asset(spec, 'record-data.json').blob.text());
// The full image downloads (not the 1 KB "can it be saved?" checks).
const fullImageFetches = (p) => p.service.calls.filter((c) => /dist\.jpg/.test(c.url) && !c.range).length;
async function everything(spec) {
  const parts = [JSON.stringify(spec.captureJson), spec.pageHtml];
  for (const a of spec.assets) parts.push(await a.blob.text());
  return parts.join('\n');
}

// ── one record ───────────────────────────────────────────────────────────────

test('a census record saves FamilySearch\'s data, citation and image, titled and filed from its own data', async () => {
  const p = await open(CALVIN);
  assert.strictEqual(p.$('f-title').value, 'Calvin Hartley - United States, Census, 1880', 'FamilySearch\'s own name');
  assert.match(p.$('asset-status').textContent, /its image HRT1-IMG1 \(FamilySearch, auto\)/);
  assert.match(p.$('asset-status').className, /ok/);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const b = p.written[0];
  assert.deepStrictEqual(b.captureJson.assets.map((a) => [a.file, a.role, a.mode]), [
    ['page-snapshot.html', 'webpage', 'singlefile'],
    ['record.jpg', 'record', 'familysearch-api'],
    ['record-data.json', 'site-data', 'familysearch-record-data'],
  ]);
  const cap = b.captureJson;
  assert.strictEqual(cap.url, CALVIN);
  assert.strictEqual(cap.title, 'Calvin Hartley - United States, Census, 1880');
  assert.strictEqual(cap.source_type, 'census');
  assert.strictEqual(cap.source_date, '1880');
  assert.strictEqual(cap.repository, 'FamilySearch');
  assert.strictEqual(cap.recipe_hint, 'familysearch');
  assert.match(cap.notes, /FamilySearch citation: "United States, Census, 1880," database with images/);
  // ...and is the source's citation itself, not only a line in the notes (PR #427 sweep).
  assert.match(cap.citation, /^"United States, Census, 1880," database with images/);
  const data = await recordData(b);
  assert.deepStrictEqual(Object.keys(data), ['note', 'record', 'citation', 'title', 'gedcomx']);
  assert.strictEqual(data.record.imageId, 'HRT1-IMG1');
  assert.strictEqual(data.record.imageSaved, true);
  assert.ok(Array.isArray(data.gedcomx.persons));
});

test('her FamilySearch login is in nothing the capture saves', async () => {
  const p = await open(CALVIN);
  await p.capture();
  assert.ok(!(await everything(p.written[0])).includes(TOKEN));
  // ...and it went only to FamilySearch.
  assert.ok(p.service.calls.every((c) => !c.auth || /^https:\/\/www\.familysearch\.org\//.test(c.url)));
});

test('TI-066: a death-index entry files as a vital record, undated (not by the death), marked derivative', async () => {
  const p = await open(ETHEL);
  assert.match(p.$('asset-status').textContent, /no image: there is no image for it on FamilySearch/);
  await p.capture();
  const cap = p.written[0].captureJson;
  assert.strictEqual(cap.title, 'Ethel Hartley - California Death Index, 1940-1997');
  assert.strictEqual(cap.source_type, 'vital-record');
  assert.strictEqual(cap.source_date, undefined); // not the death, not 1940
  assert.strictEqual(cap.source_class, 'derivative');
  assert.strictEqual((await recordData(p.written[0])).record.imageSaved, false);
});

test('a record with no image keeps the page copy even when it was unticked', async () => {
  const p = await open(ETHEL);
  p.$('cb-pagecopy').checked = false;
  await p.capture();
  assert.deepStrictEqual(p.written[0].captureJson.assets.map((a) => [a.file, a.role]),
    [['page-snapshot.html', 'webpage'], ['record-data.json', 'site-data']]);
  assert.match(p.result(), /A copy of the web page was kept too/);
});

// ── a restricted image ───────────────────────────────────────────────────────

test('a restricted image is said up front - amber, "data only" - and the record still saves, with a note', async () => {
  const p = await open(RESTRICTED);
  const status = p.$('asset-status');
  assert.match(status.textContent, /the record’s data only \(FamilySearch\)\. Its image HRT1-IMG2 can’t be saved from here - it is restricted: FamilySearch shows it only at a FamilySearch center or affiliate library/);
  assert.match(status.className, /warn/);
  await p.capture();
  assert.strictEqual(p.written.length, 1);
  const b = p.written[0];
  assert.deepStrictEqual(b.captureJson.assets.map((a) => a.role), ['webpage', 'site-data']);
  // The reason is the one the check before Capture gave, already in her Notes
  // box (U5), and it is said once - not again by the failed download.
  assert.match(b.captureJson.notes,
    /Image not saved: FamilySearch image HRT1-IMG2 \(https:\/\/www\.familysearch\.org\/ark:\/61903\/3:1:HRT1-IMG2\) could not be downloaded - it is restricted: FamilySearch shows it only at a FamilySearch center or affiliate library\. Checked \d{4}-\d{2}-\d{2}\./);
  assert.strictEqual(b.captureJson.notes.split('Image not saved:').length, 2, 'the reason is said once');
  assert.strictEqual((await recordData(b)).record.imageSaved, false);
  assert.match(p.result(), /The full record image was not saved: FamilySearch offers no download/);
});

test('signed in but refused the image (HTTP 403): restricted, not "sign in"', async () => {
  const p = await open(CALVIN, { over: { 'dist.jpg': 403 } });
  assert.match(p.$('asset-status').textContent, /HTTP 403\): it is restricted to a FamilySearch center/);
  await p.capture();
  assert.match(p.result(), /restricted to a FamilySearch center or affiliate library/);
  assert.deepStrictEqual(p.written[0].captureJson.assets.map((a) => a.role), ['webpage', 'site-data']);
});

test('refused the record itself: the true cause and what to do, and nothing half-saved', async () => {
  for (const [status, want] of [[401, /asked you to sign in \(HTTP 401\)/], [429, /slow down \(HTTP 429\)/]]) {
    const p = await open(CALVIN, { over: { '1:1:': status } });
    await p.capture();
    assert.strictEqual(p.written.length, 0);
    assert.match(p.result(), want);
    assert.match(p.result(), /^Could not capture: /);
  }
});

// ── the form ─────────────────────────────────────────────────────────────────

test('what she typed wins over FamilySearch\'s data, even typed before the data arrived', async () => {
  const hold = holdOnce();
  const p = await open(CALVIN, { over: { '3:1:HRT1-IMG1': hold.answer } });
  // The image check is still out: she types a title meanwhile.
  p.$('f-title').value = 'Calvin in 1880';
  await p.$('f-title').fire('input');
  hold.release();
  await settle();
  assert.strictEqual(p.$('f-title').value, 'Calvin in 1880', 'the late answer did not overwrite her title');
  p.$('f-date').value = '1880-06';
  p.$('f-type').value = 'other';
  p.$('f-repo').value = 'FamilySearch (library)';
  await p.$('f-repo').fire('input');
  await p.capture();
  const cap = p.written[0].captureJson;
  assert.strictEqual(cap.title, 'Calvin in 1880');
  assert.strictEqual(cap.source_date, '1880-06');
  assert.strictEqual(cap.source_type, 'other');
  assert.strictEqual(cap.repository, 'FamilySearch (library)');
});

test('what is saved is the form as it stood when Capture was pressed', async () => {
  const p = await open(CALVIN);
  // Hold the record's data back during the capture and change the form meanwhile.
  const hold = holdOnce();
  const held = familysearch({ '1:1:HRT1-CEN1': hold.answer });
  p.service.fetch = held.fetch;
  const pending = p.$('btn-capture').fire('click');
  await settle();
  p.$('f-title').value = 'typed after Capture';
  await p.$('f-title').fire('input');
  p.$('f-notes').value = 'a note typed after Capture';
  hold.release();
  await pending;
  await settle();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.strictEqual(p.written[0].captureJson.title, 'Calvin Hartley - United States, Census, 1880');
  assert.doesNotMatch(p.written[0].captureJson.notes, /typed after Capture/);
});

test('a new record starts fresh: its own FamilySearch title, her old correction gone', async () => {
  const p = await open(CALVIN);
  p.$('f-title').value = 'Calvin in 1880';
  await p.$('f-title').fire('input');
  await p.navigate(ETHEL);
  await settle();
  assert.strictEqual(p.$('f-title').value, 'Ethel Hartley - California Death Index, 1940-1997');
});

test('a late answer for the record the tab has left is dropped', async () => {
  const hold = holdOnce();
  const service = familysearch({ '1:1:HRT1-CEN1': hold.answer });
  const p = await open(CALVIN, { service });
  await p.navigate(ETHEL);
  await settle();
  hold.release(); // Calvin's answer arrives after Ethel's page was read
  await settle();
  assert.strictEqual(p.$('f-title').value, 'Ethel Hartley - California Death Index, 1940-1997');
  assert.match(p.$('asset-status').textContent, /no image/);
});

// ── one image, a whole household ─────────────────────────────────────────────

test('the next person on the same image does not download it again; the bundle points at the record holding it', async () => {
  const p = await open(CALVIN);
  await p.capture();
  await p.navigate(HARRIET);
  await settle();
  await p.capture();
  assert.strictEqual(p.written.length, 2);
  assert.strictEqual(fullImageFetches(p), 1, 'the image is downloaded once');
  assert.strictEqual(p.written.filter((b) => b.assets.some((a) => a.filename === 'record.jpg')).length, 1);
  const data = await recordData(p.written[1]);
  assert.deepStrictEqual(data.record.same_image_as, { record: 'fsrec:HRT1-CEN1', url: CALVIN, name: 'Calvin Hartley' });
  assert.strictEqual(data.record.imageSaved, false);
  assert.match(p.written[1].captureJson.notes, /Same image \(HRT1-IMG1\) as the capture of Calvin Hartley/);
  assert.deepStrictEqual(p.written[1].captureJson.assets.map((a) => a.role), ['webpage', 'site-data']);
});

test('an image the archive holds (Seen It knows it, with its source) is not downloaded', async () => {
  const p = await open(CALVIN, { seenIt: { 'fsimg:HRT1-IMG1': { state: 'filed', sid: 'S-a1b2c3d4e5' } } });
  await p.capture();
  assert.ok(!p.files(p.written[0]).includes('record.jpg'));
  assert.deepStrictEqual((await recordData(p.written[0])).record.same_image_as, { where: 'archive', source: 'S-a1b2c3d4e5' });
  assert.deepStrictEqual(p.external.map((e) => e.msg), [{ type: 'knownKeys', keys: ['fsimg:HRT1-IMG1'] }]);
  assert.match(p.result(), /already saved in the archive, source S-a1b2c3d4e5\. When you file this entry, it normally joins the source that has the page\./);
});

test('a screen capture dropped in is flagged, and never stands in for the image for the next person', async () => {
  const p = await open(RESTRICTED);
  const file = Object.assign(new Blob(['shot'], { type: 'image/png' }), { name: 'screenshot.png' });
  p.$('dropzone').listeners.drop[0]({ preventDefault() {}, dataTransfer: { files: [file] } });
  p.$('f-provisional').checked = true;
  await p.capture();
  const cap = p.written[0].captureJson;
  assert.deepStrictEqual(cap.assets.find((a) => a.role === 'record'),
    { file: 'record.png', role: 'record', mode: 'manual', provisional: true });
  assert.strictEqual((await recordData(p.written[0])).record.imageSaved, false);
});

// ── the image viewer ─────────────────────────────────────────────────────────

test('the image viewer opened from a record is captured as that record', async () => {
  const p = await open(FROM_RECORD);
  await p.capture();
  const b = p.written[0];
  assert.strictEqual(b.captureJson.url, CALVIN);
  assert.strictEqual(b.captureJson.source_type, 'census');
  assert.ok(p.files(b).includes('record-data.json'));
  assert.ok(p.files(b).includes('record.jpg'));
});

test('a bare image viewer saves the full image from FamilySearch\'s API, not the tile on screen', async () => {
  const p = await open(VIEWER);
  assert.match(p.$('asset-status').textContent, /Record file: full image HRT1-IMG1 \(FamilySearch, auto\)/);
  await p.capture();
  const b = p.written[0];
  assert.deepStrictEqual(b.captureJson.assets.map((a) => [a.file, a.role, a.mode]),
    [['page-snapshot.html', 'webpage', 'singlefile'], ['record.jpg', 'record', 'familysearch-api'],
      ['record-data.json', 'site-data', 'familysearch-image-data']]);
  assert.ok(p.service.calls.some((c) => c.url === 'https://www.familysearch.org/das/v2/HRT1-IMG1/dist.jpg' && c.auth));
});

test('a restricted bare image says so up front, and Capture keeps the page copy with the reason', async () => {
  const p = await open('https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG2');
  assert.match(p.$('asset-status').textContent, /This image can’t be saved from here - it is restricted/);
  assert.match(p.$('asset-status').className, /warn/);
  await p.capture();
  assert.deepStrictEqual(p.files(p.written[0]), ['page-snapshot.html', 'record-data.json']);
  assert.match(p.result(), /restricted to a FamilySearch center or affiliate library/);
});

// ── PR #214 review: the tab moves mid-capture; a recapture ──────────────────

async function untilHeld(h) {
  for (let i = 0; i < 200 && !h.held; i++) await tick();
  assert.ok(h.held, 'the held request was never made');
}

test('moving to the next record while the image downloads: the bundle is all the record captured (Codex 4500422485)', async () => {
  let hold = null;
  const p = await open(CALVIN, { wrap: (r) => { hold = holdFirst(r, 'familysearchImage'); return hold.respond; } });
  const pending = p.capture();
  await untilHeld(hold);
  await p.navigate(ETHEL);              // she clicks on while the image comes down
  hold.release();
  await pending;
  await settle();
  assert.strictEqual(p.written.length, 1, p.result());
  const b = p.written[0];
  assert.strictEqual(b.captureJson.url, CALVIN);
  assert.match(await asset(b, 'page-snapshot.html').blob.text(), /HRT1-CEN1/);
  assert.doesNotMatch(await asset(b, 'page-snapshot.html').blob.text(), /HRT1-DTH1/);
  assert.match(b.pageHtml, /HRT1-CEN1/);
  assert.strictEqual((await recordData(b)).record.fsId, 'HRT1-CEN1');
  assert.ok(p.files(b).includes('record.jpg'));
});

test('moving to another record while it is being read: nothing is saved, and the panel reads the new one', async () => {
  let hold = null;
  const p = await open(CALVIN, { wrap: (r) => { hold = holdFirst(r, 'familysearchRecordInfo'); return hold.respond; } });
  const pending = p.capture();
  await untilHeld(hold);
  await p.navigate(ETHEL);
  hold.release();
  await pending;
  await settle();
  assert.strictEqual(p.written.length, 0, 'never Calvin\'s form with Ethel\'s record');
  assert.match(p.result(), /^Could not capture: the page in the tab changed while this record was being saved, so nothing was saved/);
  assert.strictEqual(p.$('f-title').value, 'Ethel Hartley - California Death Index, 1940-1997', 'the form now describes the new page');
});

test('a recapture of the same record keeps her corrections (Codex 4500422488)', async () => {
  // The panel's own advice after a refused image: drop it in, press Capture again.
  const p = await open(RESTRICTED);
  p.$('f-title').value = 'Calvin Hartley, 1880, Fairview';
  await p.$('f-title').fire('input');
  p.$('f-date').value = '1880-06';
  await p.$('f-date').fire('input');
  await p.capture();
  assert.strictEqual(p.written[0].captureJson.title, 'Calvin Hartley, 1880, Fairview');
  const file = Object.assign(new Blob(['scan'], { type: 'image/jpeg' }), { name: 'calvin-1880.jpg' });
  p.$('dropzone').listeners.drop[0]({ preventDefault() {}, dataTransfer: { files: [file] } });
  await p.capture();
  assert.strictEqual(p.written.length, 2);
  assert.strictEqual(p.written[1].captureJson.title, 'Calvin Hartley, 1880, Fairview');
  assert.strictEqual(p.written[1].captureJson.source_date, '1880-06');
  assert.ok(p.files(p.written[1]).includes('record.jpg'));
  // A different record starts fresh.
  await p.navigate(ETHEL);
  await settle();
  assert.strictEqual(p.$('f-title').value, 'Ethel Hartley - California Death Index, 1940-1997');
});

// ── PR #214, second Codex round ──────────────────────────────────────────────

// The content script, with one action answering "could not" (a page copy
// that cannot be made: the page is too large, say).
const failing = (action, error) => (respond) => (msg, tab) =>
  (msg.action === action ? { ok: false, error } : respond(msg, tab));

test('a title she typed is filed as typed, even one that looks like a tab title (Codex 4500491552)', async () => {
  for (const typed of ['My death-index copy from FamilySearch', 'Ethel Hartley - death index • copy']) {
    const p = await open(ETHEL);
    p.$('f-title').value = typed;
    await p.$('f-title').fire('input');
    await p.capture();
    assert.strictEqual(p.written[0].captureJson.title, typed);
  }
  // Untouched, the tab's title still gives way to FamilySearch's own name.
  const p = await open(ETHEL);
  await p.capture();
  assert.strictEqual(p.written[0].captureJson.title, 'Ethel Hartley - California Death Index, 1940-1997');
});

test('page copy unticked and it cannot be made, but the image is there: the record is still saved (Codex 4500491557)', async () => {
  const p = await open(CALVIN, { wrap: failing('singlefile', 'the page is too large to copy') });
  p.$('cb-pagecopy').checked = false;
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.deepStrictEqual(p.written[0].captureJson.assets.map((a) => a.role), ['record', 'site-data']);
  assert.ok(!p.sent.some((m) => m.action === 'singlefile'), 'an unrequested copy is not even built when the image is there');
});

test('an index entry needs its page copy: if it cannot be made, nothing half-filed is saved', async () => {
  const p = await open(ETHEL, { wrap: failing('singlefile', 'the page is too large to copy') });
  p.$('cb-pagecopy').checked = false;
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /^Could not capture: the copy of the web page could not be made \(the page is too large to copy\)/);
});

test('an image refused with the page copy unticked: the copy is made then, from the same record', async () => {
  const p = await open(RESTRICTED);
  p.$('cb-pagecopy').checked = false;
  await p.capture();
  assert.strictEqual(p.written.length, 1);
  assert.deepStrictEqual(p.written[0].captureJson.assets.map((a) => a.role), ['webpage', 'site-data']);
  assert.match(await asset(p.written[0], 'page-snapshot.html').blob.text(), /HRT1-RST1/);
});

// ── the reason an image is not saved, in her Notes box before Capture (U5) ──

const NOTE_RE = /^Image not saved: FamilySearch image HRT1-IMG2 \(https:\/\/www\.familysearch\.org\/ark:\/61903\/3:1:HRT1-IMG2\) could not be downloaded - it is restricted: FamilySearch shows it only at a FamilySearch center or affiliate library\. Checked \d{4}-\d{2}-\d{2}\.$/;

test('a restricted image is said in the Notes box as soon as the page is read, where she can see and change it', async () => {
  const p = await open(RESTRICTED);
  assert.match(p.$('f-notes').value, NOTE_RE);
  // A record whose image can be saved gets no such line.
  const q = await open(CALVIN);
  assert.strictEqual(q.$('f-notes').value, '');
});

test('her own notes are kept, the reason added once below them, and filed once', async () => {
  const hold = holdOnce();
  const p = await open(RESTRICTED, { over: { '3:1:HRT1-IMG2': hold.answer } });
  p.$('f-notes').value = 'Calvin, the farmer';
  hold.release();
  await settle();
  const [mine, line] = p.$('f-notes').value.split('\n');
  assert.strictEqual(mine, 'Calvin, the farmer');
  assert.match(line, NOTE_RE);
  await p.capture();
  const notes = p.written[0].captureJson.notes;
  assert.ok(notes.startsWith('Calvin, the farmer\n'));
  assert.strictEqual(notes.split('Image not saved:').length, 2);
});

test('a bare image that cannot be saved: the reason travels with the page copy', async () => {
  const p = await open('https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG2');
  assert.match(p.$('f-notes').value, NOTE_RE);
  await p.capture();
  assert.deepStrictEqual(p.files(p.written[0]), ['page-snapshot.html', 'record-data.json']);
  assert.match(p.written[0].captureJson.notes, /Image not saved: FamilySearch image HRT1-IMG2 /);
});

test('an image the check refused but Capture saved after all is not filed as "not saved"', async () => {
  let n = 0; // the first image request is the check (refused), the next the download
  const p = await open(CALVIN, { over: { 'dist.jpg': () => (n++ === 0 ? 403 : null) } });
  assert.match(p.$('f-notes').value, /^Image not saved: FamilySearch image HRT1-IMG1 /);
  await p.capture();
  const b = p.written[0];
  assert.ok(b.captureJson.assets.some((a) => a.role === 'record'), 'the image was saved');
  assert.doesNotMatch(b.captureJson.notes || '', /Image not saved/);
});

test('a new record takes the line away with the rest of the old notes', async () => {
  const p = await open(RESTRICTED);
  assert.match(p.$('f-notes').value, NOTE_RE);
  await p.navigate(CALVIN);
  await settle();
  assert.strictEqual(p.$('f-notes').value, '');
});

// ── a bare film image (#424) ─────────────────────────────────────────────────

const LIVE_CITATION = /^"Deeds, 1785-1851," images, FamilySearch \(https:\/\/www\.familysearch\.org\/ark:\/61903\/3:1:3Q9M-CSVG-HDJG : accessed \d{4}-\d\d-\d\d\); image 11 of 689; citing film 27833, DGS 8129459\.$/;

test('a bare film image saves the image, its film, DGS and image number, and a citation naming the 3:1 link', async () => {
  const p = await open(FILM_IMAGE);
  assert.strictEqual(p.$('f-title').value, 'Deeds, 1785-1851', 'before Capture: the page\'s own title, no request for the film yet');
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const b = p.written[0];
  assert.deepStrictEqual(b.captureJson.assets.map((a) => [a.file, a.role, a.mode]), [
    ['page-snapshot.html', 'webpage', 'singlefile'],
    ['record.jpg', 'record', 'familysearch-api'],
    ['record-data.json', 'site-data', 'familysearch-image-data'],
  ]);
  const cap = b.captureJson;
  assert.strictEqual(cap.url, 'https://www.familysearch.org/ark:/61903/3:1:' + LIVE_ID);
  assert.strictEqual(cap.title, 'Deeds, 1785-1851, image 11');
  assert.strictEqual(cap.recipe_hint, 'familysearch');
  // The citation goes into capture.json itself, so the source file cites the
  // film and image number, not a guess from the page (PR #427 audit).
  assert.match(cap.citation, LIVE_CITATION);
  assert.match(cap.notes, /FamilySearch citation: "Deeds, 1785-1851," images/);
  const data = await recordData(b);
  assert.deepStrictEqual(Object.keys(data), ['note', 'image', 'citation']);
  assert.strictEqual(data.image.filmNumber, '27833');
  assert.strictEqual(data.image.dgs, '8129459');
  assert.strictEqual(data.image.imageNumber, 11);
  assert.strictEqual(data.image.imageCount, 689);
  assert.strictEqual(data.image.filmNote, 'Deeds, v. 1-3 1785-1809');
  assert.strictEqual(data.image.imageSaved, true);
  assert.ok(!(await everything(b)).includes(TOKEN));
});

test('a bare film image asks the film viewer\'s two questions at Capture, and once for the picture', async () => {
  const p = await open(FILM_IMAGE);
  p.service.calls.length = 0;
  await p.capture();
  assert.strictEqual(p.service.calls.filter((c) => c.url.endsWith('3:1:' + LIVE_ID)).length, 0, 'the description the check read is reused');
  assert.strictEqual(p.service.calls.filter((c) => /\/filmdatainfo\/image-data$/.test(c.url)).length, 1);
  assert.strictEqual(p.service.calls.filter((c) => /\/filmdatainfo\/film-data$/.test(c.url)).length, 1);
  assert.strictEqual(fullImageFetches(p), 1);
  assert.ok(p.service.calls.every((c) => !c.auth || /^https:\/\/([a-z0-9-]+\.)*familysearch\.org\//.test(c.url)));
});

test('a bare film image FamilySearch will not hand over still saves its film and citation, with the page copy', async () => {
  const p = await open(FILM_IMAGE, { over: { 'dist.jpg': 403 } });
  await p.capture();
  const b = p.written[0];
  assert.deepStrictEqual(b.captureJson.assets.map((a) => a.role), ['webpage', 'site-data']);
  assert.match(b.captureJson.citation, LIVE_CITATION);
  assert.match(b.captureJson.notes, /could not be downloaded/);
  // Seen It must not tell him he holds this image.
  assert.strictEqual((await recordData(b)).image.imageSaved, false);
});

test('FamilySearch saying slow down at Capture still saves the file she dropped in, with the image\'s link', async () => {
  // The panel's own advice after a refused image is: download it, drop it in,
  // press Capture again. A slow-down on the film details must not lose it.
  for (const over of [{ '/filmdatainfo/': 429 }, { '/filmdatainfo/film-data': 500 }]) {
    const p = await open(FILM_IMAGE, { over });
    const file = Object.assign(new Blob(['scan'], { type: 'image/jpeg' }), { name: 'deed.jpg' });
    p.$('dropzone').listeners.drop[0]({ preventDefault() {}, dataTransfer: { files: [file] } });
    await p.capture();
    assert.strictEqual(p.written.length, 1, p.result());
    const cap = p.written[0].captureJson;
    assert.ok(cap.assets.some((a) => a.file === 'record.jpg' && a.mode === 'manual'));
    assert.match(cap.citation, /^"Deeds, 1785-1851," images, FamilySearch \(https:\/\/www\.familysearch\.org\/ark:\/61903\/3:1:3Q9M-CSVG-HDJG : accessed [\d-]+\)/);
    assert.match(cap.notes, /the film and image number were not saved/);
  }
});

test('with batch downloads on, a bare film image saved by hand joins the queue as an image, never as a record (Codex 4660023408)', async () => {
  // An image id queued as a record would be retried as a 1:1 address that does not exist.
  for (const [over, state] of [[{}, 'done'], [{ 'dist.jpg': 503 }, 'partial'], [{ 'dist.jpg': 403 }, 'failed']]) {
    const p = await open(FILM_IMAGE, { over, storage: { batchDownloads: true } });
    await p.capture();
    await settle();
    assert.strictEqual(p.written.length, 1, p.result());
    const L = p.storage.fsBatchLedger;
    assert.deepStrictEqual(L.order, ['fsimg:' + LIVE_ID]);
    const it = L.items['fsimg:' + LIVE_ID];
    assert.deepStrictEqual([it.state, it.fsId, it.url],
      [state, undefined, 'https://www.familysearch.org/ark:/61903/3:1:' + LIVE_ID]);
  }
  // ...while a record saved by hand still does.
  const r = await open(CALVIN, { storage: { batchDownloads: true } });
  await r.capture();
  await settle();
  assert.ok(Object.keys(r.storage.fsBatchLedger.items).includes('HRT1-CEN1'));
});

test('FamilySearch saying slow down to everything still saves the page copy and the image\'s link', async () => {
  const p = await open(FILM_IMAGE, { over: { '/filmdatainfo/': 429, 'dist.jpg': 429 } });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.deepStrictEqual(p.written[0].captureJson.assets.map((a) => a.role), ['webpage', 'site-data']);
  assert.strictEqual(p.written[0].captureJson.url, 'https://www.familysearch.org/ark:/61903/3:1:' + LIVE_ID);
});

test('a viewer opened from a record is still captured as that record, not as a bare image', async () => {
  const p = await open(FROM_RECORD);
  await p.capture();
  assert.ok(asset(p.written[0], 'record-data.json'));
  assert.deepStrictEqual(Object.keys(await recordData(p.written[0])).slice(0, 2), ['note', 'record']);
});

// ── the next image of a deed he already holds (11-3) ─────────────────────────
// The fixture film image is image 11 of DGS 8129459. Seen It knows the
// archive's film images by where they sit: fsfilm:{DGS}:{image number}.

const filmKey = (n) => 'fsfilm:8129459:' + n;
const SID = 'S-a1b2c3d4e5';

// Press Capture and stop where the panel asks; `answer` presses the button
// whose words match, and the capture runs on to the end.
async function captureAsked(p) {
  const pressed = p.$('btn-capture').fire('click');
  await settle();
  const ask = p.$('attach-ask');
  const shown = ask.hidden === false;
  return {
    shown,
    text: p.$('attach-ask-text').textContent,
    buttons: p.$('attach-ask-choices').children.map((b) => b.textContent),
    async answer(re) {
      const b = p.$('attach-ask-choices').children.find((x) => re.test(x.textContent));
      assert.ok(b, 'no button matching ' + re);
      await b.fire('click');
      await pressed;
      await settle();
    },
    done: pressed,
  };
}

test('a film image next to one the archive holds asks first; Yes files it into that source', async () => {
  const p = await open(FILM_IMAGE, { seenIt: { [filmKey(10)]: { state: 'filed', sid: SID } } });
  const q = await captureAsked(p);
  assert.ok(q.shown, 'the question is shown');
  assert.strictEqual(p.written.length, 0, 'nothing is saved before he answers');
  assert.match(q.text, /You already have image 10 of this film as s-a1b2c3d4e5\. Add this image \(11\) to it\?/);
  assert.deepStrictEqual(q.buttons, ['Yes, add it to s-a1b2c3d4e5', 'No, it’s a separate record']);
  // Seen It was asked about the two images either side, nearest first, and
  // never about this image itself.
  const asked = p.external.find((e) => e.msg.keys && e.msg.keys.some((k) => k.startsWith('fsfilm:')));
  assert.deepStrictEqual(asked.msg.keys, [filmKey(10), filmKey(12), filmKey(9), filmKey(13)]);
  await q.answer(/^Yes/);
  assert.strictEqual(p.written.length, 1, p.result());
  assert.strictEqual(p.written[0].captureJson.attach_to, 's-a1b2c3d4e5');
  assert.match(p.result(), /goes into s-a1b2c3d4e5/);
  assert.notStrictEqual(p.$('attach-ask').hidden, false, 'the question is put away');
});

test('No, or the default button, files the neighbouring image as a new source, as before', async () => {
  const p = await open(FILM_IMAGE, { seenIt: { [filmKey(12)]: { state: 'filed', sid: SID } } });
  const q = await captureAsked(p);
  assert.ok(q.shown);
  await q.answer(/separate record/);
  assert.strictEqual(p.written.length, 1, p.result());
  assert.ok(!('attach_to' in p.written[0].captureJson));
  assert.strictEqual(p.written[0].captureJson.title, 'Deeds, 1785-1851, image 11');
});

test('no question when nothing the archive holds is within two images on the same film', async () => {
  const cases = [
    undefined, // Seen It not installed
    {}, // Seen It knows nothing near
    { [filmKey(14)]: { state: 'filed', sid: SID } }, // three images away
    { [filmKey(1)]: { state: 'filed', sid: SID } }, // ten images away
    { 'fsfilm:8000011:10': { state: 'filed', sid: SID } }, // another film
    { [filmKey(11)]: { state: 'filed', sid: SID } }, // this very image: not a neighbour
    { [filmKey(10)]: 'captured' }, // waiting in the inbox: no source to add it to yet
    { [filmKey(10)]: 'filed' }, // filed, but Seen It does not say which source
  ];
  for (const seenIt of cases) {
    const p = await open(FILM_IMAGE, { seenIt });
    await p.capture();
    assert.notStrictEqual(p.$('attach-ask').hidden, false, JSON.stringify(seenIt));
    assert.strictEqual(p.written.length, 1, p.result());
    assert.ok(!('attach_to' in p.written[0].captureJson), JSON.stringify(seenIt));
  }
});

test('two sources either side: one button for each, nearest first, and nothing chosen for him', async () => {
  const other = 'S-f6g7h8j9k0';
  const p = await open(FILM_IMAGE, { seenIt: {
    [filmKey(13)]: { state: 'filed', sid: other },
    [filmKey(10)]: { state: 'filed', sid: SID },
    [filmKey(9)]: { state: 'filed', sid: SID }, // the same source again: one button
  } });
  const q = await captureAsked(p);
  assert.match(q.text, /image 10 \(s-a1b2c3d4e5\) and image 13 \(s-f6g7h8j9k0\)/);
  assert.deepStrictEqual(q.buttons, ['Add it to s-a1b2c3d4e5 (image 10)', 'Add it to s-f6g7h8j9k0 (image 13)',
    'No, it’s a separate record']);
  await q.answer(/s-f6g7h8j9k0/);
  assert.strictEqual(p.written[0].captureJson.attach_to, 's-f6g7h8j9k0');
});

test('the tab moving to another record while he decides saves nothing, whatever he then presses', async () => {
  for (const re of [/^Yes/, /separate record/]) {
    const p = await open(FILM_IMAGE, { seenIt: { [filmKey(10)]: { state: 'filed', sid: SID } } });
    const q = await captureAsked(p);
    assert.ok(q.shown);
    await p.navigate(CALVIN);
    await q.answer(re);
    assert.strictEqual(p.written.length, 0, p.result());
    assert.match(p.result(), /page in the tab changed/);
  }
});

test('a film image whose image number FamilySearch did not give asks nothing', async () => {
  const p = await open(FILM_IMAGE, { over: { '/filmdatainfo/': 503 }, seenIt: { [filmKey(10)]: { state: 'filed', sid: SID } } });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.ok(!p.external.some((e) => e.msg.keys && e.msg.keys.some((k) => k.startsWith('fsfilm:'))));
  assert.ok(!('attach_to' in p.written[0].captureJson));
});

// ── Full-Text transcription (11-2) ───────────────────────────────────────────

test('a film image whose Full-Text panel is open saves FamilySearch\'s machine reading, marked unchecked', async () => {
  FULLTEXT.text = 'In the name of God Amen , I Joseph Blackwell of Fauquier County do make this my last will';
  try {
    const p = await open(FILM_IMAGE);
    await p.capture();
    assert.strictEqual(p.written.length, 1, p.result());
    const b = p.written[0];
    assert.deepStrictEqual(b.captureJson.assets.map((a) => [a.file, a.role, a.mode]), [
      ['page-snapshot.html', 'webpage', 'singlefile'],
      ['record.jpg', 'record', 'familysearch-api'],
      ['transcript.md', 'transcript', 'familysearch-fulltext'],
      ['record-data.json', 'site-data', 'familysearch-image-data'],
    ]);
    const text = await asset(b, 'transcript.md').blob.text();
    assert.match(text, /^<!-- AI-DRAFT FamilySearch machine transcription, unchecked, captured \d{4}-\d\d-\d\d -->\n\n/);
    assert.strictEqual(text.split('AI-DRAFT').length, 2, 'one marker');
    assert.ok(text.endsWith('Fauquier County do make this my last will\n'));
    assert.ok(!(await everything(b)).includes(TOKEN));
  } finally {
    FULLTEXT.text = null;
  }
});

test('Full-Text with markup characters is filed as written, and --> cannot close or reopen the marker', async () => {
  FULLTEXT.text = 'Smith & Sons <deed> pay $5 --> then <!-- AI-DRAFT again';
  try {
    const p = await open(FILM_IMAGE);
    await p.capture();
    const text = await asset(p.written[0], 'transcript.md').blob.text();
    const [marker, ...rest] = text.split('\n\n');
    assert.strictEqual(marker.match(/-->/g).length, 1, 'the marker closes once, at its own end');
    const body = rest.join('\n\n');
    assert.ok(!body.includes('-->') && !body.includes('<!--'));
    assert.match(body, /^Smith & Sons <deed> pay \$5 --&gt; then &lt;!-- AI-DRAFT again\n$/);
  } finally {
    FULLTEXT.text = null;
  }
});

test('a film image with no Full-Text still saves as before, with no transcript file', async () => {
  const p = await open(FILM_IMAGE);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.deepStrictEqual(p.written[0].captureJson.assets.map((a) => a.role), ['webpage', 'record', 'site-data']);
});

test('a record\'s image opened with its Full-Text panel brings the transcript with the record', async () => {
  FULLTEXT.text = 'Calvin Hartley and Harriet his wife';
  try {
    const p = await open(FROM_RECORD);
    await p.capture();
    const b = p.written[0];
    assert.deepStrictEqual(b.captureJson.assets.map((a) => [a.file, a.role, a.mode]).filter((a) => a[1] === 'transcript'),
      [['transcript.md', 'transcript', 'familysearch-fulltext']]);
  } finally {
    FULLTEXT.text = null;
  }
});

test('the page failing to answer the Full-Text question never fails the capture', async () => {
  const p = await open(FILM_IMAGE, { wrap: (inner) => async (msg, tab) => {
    if (msg.action === 'familysearchFullText') return { ok: false, error: 'the page changed under the question' };
    return inner(msg, tab);
  } });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.ok(!p.written[0].captureJson.assets.some((a) => a.role === 'transcript'));
});

test('a Full-Text question that gets no answer from the tab still saves an indexed record and its image', async () => {
  const p = await open(CALVIN, { wrap: (inner) => async (msg, tab) => (msg.action === 'familysearchFullText' ? PORT_CLOSED : inner(msg, tab)) });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const roles = p.written[0].captureJson.assets.map((a) => a.role);
  assert.ok(roles.includes('record') && roles.includes('site-data'));
  assert.ok(!roles.includes('transcript'));
});

test('Full-Text opened after the image was already saved is still saved with the next capture', async () => {
  const p = await open(FROM_RECORD);
  await p.capture();
  FULLTEXT.text = 'Calvin Hartley and Harriet his wife';
  try {
    await p.capture();
    assert.strictEqual(p.written.length, 2, p.result());
    assert.strictEqual(fullImageFetches(p), 1, 'the image is still downloaded once');
    assert.ok(p.written[1].captureJson.assets.some((a) => a.role === 'transcript'));
  } finally {
    FULLTEXT.text = null;
  }
});
