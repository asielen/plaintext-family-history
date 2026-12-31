// The capture panel driven end to end on Ancestry record pages, without a
// browser (tests/panel-harness.js). The content script is played by the real
// readers in lib/ancestry-record.js run over the scrubbed fixture pages
// (tests/fixtures/capture-samples/ancestry-record-*.html), so what the panel
// stages is what the companion would stage from that page.
//
// What it guards, in the human's terms:
//   - Capture on a record page saves the record's index, its citation and its
//     scan, and files it as the census or death record it is (TI-066);
//   - what she typed in the form wins over what the record suggests;
//   - a record whose scan will not come still saves its index, and says so;
//   - the second person on the same census page does not download the page
//     again - in the same sitting, or when the archive already has it;
//   - nothing the Seen It add-on put on the page is saved as the record.
//
//   node --test browser-companion/tests/test-panel-ancestry.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const { openPanel, read, settle, tick, holdFirst, PORT_CLOSED } = require('./panel-harness.js');
const anc = require('../src/lib/ancestry-record.js');
const { parse, serialize } = require('./mini-dom.js');

const REPO = path.join(__dirname, '..', '..');
const SAMPLES = path.join(REPO, 'tests', 'fixtures', 'capture-samples');

const CALVIN = 'https://www.ancestry.com/search/collections/90001/records/1000001';
const HARRIET = 'https://www.ancestry.com/search/collections/90001/records/1000002';
const ETHEL = 'https://www.ancestry.com/search/collections/90002/records/2000001';
const PAGES = {
  [CALVIN]: 'ancestry-record-census',
  [HARRIET]: 'ancestry-record-census', // same household, same census page image
  [ETHEL]: 'ancestry-record-death-index',
};

// The content script for these pages. `image` is how the scan fetch answers.
function ancestrySite({ image } = {}) {
  return (msg, tab) => {
    const doc = parse(fs.readFileSync(path.join(SAMPLES, PAGES[tab.url] + '.html'), 'utf8'));
    switch (msg.action) {
      case 'prefill':
        return {
          ok: true,
          prefill: {
            url: tab.url, title: doc.title, people: [], recipeHint: 'ancestry',
            ancestryRecord: !!anc.ancParseRecordPage(tab.url),
          },
        };
      case 'ancestryRecordInfo': {
        // As content.js ancestryRecordInfo composes it.
        const info = anc.ancRecordFrom(doc, tab.url, { title: doc.title, origin: 'https://www.ancestry.com' });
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

const open = (url, opts) => openPanel(Object.assign({ url, respond: ancestrySite(opts) }, opts || {}));
const asset = (spec, name) => spec.assets.find((a) => a.filename === name);
const recordData = async (spec) => JSON.parse(await asset(spec, 'record-data.json').blob.text());
const imageAsks = (p) => p.sent.filter((m) => m.action === 'ancestryImage');

// ── one record ───────────────────────────────────────────────────────────────

test('a census record saves its index, citation and scan, filed as a census', async () => {
  const p = await open(CALVIN);
  assert.match(p.$('asset-status').textContent, /the record’s index and citation \+ its scan/);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const b = p.written[0];
  assert.deepStrictEqual(p.files(b), ['page-snapshot.html', 'record.jpg', 'record-data.json']);
  const cap = p.capJson(b);
  assert.strictEqual(cap.url, CALVIN);
  assert.strictEqual(cap.title, 'Calvin Hartley - 1880 United States Federal Census');
  assert.strictEqual(cap.source_type, 'census');
  assert.strictEqual(cap.source_date, '1880');
  assert.ok(!('source_class' in cap));
  assert.strictEqual(cap.recipe_hint, 'ancestry');
  assert.deepStrictEqual(cap.assets.map((a) => [a.file, a.role, a.mode]), [
    ['page-snapshot.html', 'webpage', 'singlefile'],
    ['record.jpg', 'record', 'ancestry-api'],
    ['record-data.json', 'site-data', 'ancestry-page-data'],
  ]);
  assert.match(cap.notes, /Ancestry source citation: Year: 1880; Census Place: Fairview, Breton, Kansas/);
  assert.deepStrictEqual(imageAsks(p).map((m) => [m.dbId, m.imageId]), [['90001', '4000123_00045']]);
  assert.match(p.result(), /^Staged to \/dl\/fha-inbox\//);
});

test('record-data.json is the site\'s index, without the Seen It badges (TI-067)', async () => {
  const p = await open(CALVIN);
  await p.capture();
  const data = await recordData(p.written[0]);
  assert.deepStrictEqual(Object.keys(data), ['note', 'record', 'fields', 'household', 'citation']);
  assert.strictEqual(data.record.imageId, '4000123_00045');
  assert.deepStrictEqual(data.household[0][2], ['Harriet Hartley', '39', 'Wife']);
  const all = JSON.stringify(data);
  for (const badge of ['Captured, not filed', 'Seen 1×', 'Nothing here', 'Not in archive']) {
    assert.ok(!all.includes(badge), 'Seen It text in record-data.json: ' + badge);
  }
});

test('TI-066: a death-index entry files as a vital record, undated (not by the death), marked derivative', async () => {
  const p = await open(ETHEL);
  await p.capture();
  const b = p.written[0];
  const cap = p.capJson(b);
  assert.strictEqual(cap.title, 'Ethel Hartley - California, U.S., Death Index, 1940-1997');
  assert.strictEqual(cap.source_type, 'vital-record');
  assert.strictEqual(cap.source_date, undefined); // not the death, not 1940: an index is undated
  assert.strictEqual(cap.source_class, 'derivative');
  // No scan on an index entry: nothing is fetched, and nothing is missing.
  assert.deepStrictEqual(p.files(b), ['page-snapshot.html', 'record-data.json']);
  assert.strictEqual(imageAsks(p).length, 0);
  assert.doesNotMatch(cap.notes, /image was not saved/);
});

test('what the human typed in the form wins over what the record suggests', async () => {
  const p = await open(ETHEL);
  p.$('f-title').value = 'Ethel Hartley death index entry';
  p.$('f-date').value = '1957';
  p.$('f-type').value = 'other';
  p.$('f-repo').value = 'Ancestry (library edition)';
  await p.capture();
  const cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.title, 'Ethel Hartley death index entry');
  assert.strictEqual(cap.source_date, '1957');
  assert.strictEqual(cap.source_type, 'other');
  assert.strictEqual(cap.repository, 'Ancestry (library edition)');
  assert.strictEqual(cap.source_class, 'derivative'); // the form has no class box
});

test('a scan Ancestry will not hand over still saves the index, and says why', async () => {
  const p = await open(CALVIN, { image: { ok: false, error: 'Ancestry refused (HTTP 403) - sign in on this page' } });
  await p.capture();
  assert.strictEqual(p.written.length, 1);
  const b = p.written[0];
  assert.deepStrictEqual(p.files(b), ['page-snapshot.html', 'record-data.json']);
  assert.match(p.capJson(b).notes, /The record’s image was not saved: Ancestry refused \(HTTP 403\)/);
  assert.match(p.result(), /The full record image was not saved: Ancestry refused \(HTTP 403\)/);
  assert.match(p.$('handoff-title').textContent, /details were saved, but the image was not\. To add it/);
  assert.match(p.resultClass(), /warn/);
});

function dropFile(p, name) {
  const file = Object.assign(new Blob(['scan'], { type: 'image/jpeg' }), { name });
  return p.$('dropzone').listeners.drop[0]({ preventDefault() {}, dataTransfer: { files: [file] } });
}

test('an image she downloads and drops in is saved WITH the record\'s index, not instead of it', async () => {
  const p = await open(CALVIN, { image: { ok: false, error: 'Ancestry refused (HTTP 403)' } });
  await p.capture();
  assert.match(p.result(), /drop the file into the panel and press Capture again/);
  dropFile(p, 'calvin-1880.jpg');
  await p.capture();
  assert.strictEqual(p.written.length, 2);
  const b = p.written[1];
  assert.deepStrictEqual(p.capJson(b).assets.map((a) => [a.file, a.role, a.mode]), [
    ['page-snapshot.html', 'webpage', 'singlefile'],
    ['record.jpg', 'record', 'manual'],
    ['record-data.json', 'site-data', 'ancestry-page-data'],
  ]);
  assert.strictEqual(imageAsks(p).length, 1, 'her file is used; Ancestry is not asked again');
  assert.strictEqual(p.capJson(b).source_type, 'census');
});

test('a dropped screen capture is flagged, and does not stand in for the page for the next person', async () => {
  const p = await open(CALVIN);
  dropFile(p, 'screenshot.png');
  p.$('f-provisional').checked = true;
  await p.capture();
  const cap = p.capJson(p.written[0]);
  assert.deepStrictEqual(cap.assets.find((a) => a.role === 'record'),
    { file: 'record.png', role: 'record', mode: 'manual', provisional: true });
  assert.match(cap.notes, /provisional/i);
  await p.navigate(HARRIET);
  await p.capture();
  assert.strictEqual(imageAsks(p).length, 1, 'the real page is still fetched for the next person');
});

// ── one census page, a whole household ───────────────────────────────────────

test('the next person on the same census page does not download the page again', async () => {
  const p = await open(CALVIN);
  await p.capture();
  await p.navigate(HARRIET);
  await p.capture();
  assert.strictEqual(p.written.length, 2);
  assert.strictEqual(imageAsks(p).length, 1, 'the page image is fetched once');
  const second = p.written[1];
  assert.ok(!p.files(second).includes('record.jpg'));
  const data = await recordData(second);
  assert.strictEqual(data.record.recordId, '1000002');
  // A pointer that outlives the staging folder (ingest re-slugs it, filing
  // renames it): the record that holds the page, by key and address
  // (PR #213 audit #5). Never a path on this computer.
  assert.deepStrictEqual(data.record.same_image_as,
    { record: 'rec:90001:1000001', url: CALVIN, name: 'Calvin Hartley' });
  assert.strictEqual(data.record.imageSaved, false);
  assert.match(p.capJson(second).notes,
    /Same page \(image 4000123_00045\) as the capture of Calvin Hartley \(https:\/\/www\.ancestry\.com\/search\/collections\/90001\/records\/1000001\)/);
  assert.match(p.result(), /not downloaded again: it is already saved in the capture of Calvin Hartley/);
  assert.doesNotMatch(JSON.stringify(data), /\/dl\/|fha-inbox/);
});

test('a page whose first capture lost its image is fetched for the next person', async () => {
  const p = await open(CALVIN, { image: { ok: false, error: 'no answer' } });
  await p.capture();
  await p.navigate(HARRIET);
  await p.capture();
  assert.strictEqual(imageAsks(p).length, 2);
});

test('a page the archive already holds (Seen It knows it) is not downloaded', async () => {
  const p = await open(CALVIN, { seenIt: { 'img:90001:4000123_00045': 'filed' } });
  await p.capture();
  assert.strictEqual(imageAsks(p).length, 0);
  const data = await recordData(p.written[0]);
  assert.deepStrictEqual(data.record.same_image_as, { where: 'archive' });
  assert.deepStrictEqual(p.external.map((e) => e.msg),
    [{ type: 'knownKeys', keys: ['img:90001:4000123_00045'] }]);
});

test('a page the archive holds is named by its source id when Seen It knows it (audit #5)', async () => {
  const p = await open(CALVIN, { seenIt: { 'img:90001:4000123_00045': { state: 'filed', sid: 'S-a1b2c3d4e5' } } });
  await p.capture();
  const data = await recordData(p.written[0]);
  assert.deepStrictEqual(data.record.same_image_as, { where: 'archive', source: 'S-a1b2c3d4e5' });
  assert.match(p.capJson(p.written[0]).notes, /as the archive, source S-a1b2c3d4e5; the image was not downloaded again/);
  assert.match(p.result(), /already saved in the archive, source S-a1b2c3d4e5\./);
});

test('an entry on a page already saved says where filing puts it: a census entry with the page, any other on its own', async () => {
  const seenIt = { 'img:90001:4000123_00045': { state: 'filed', sid: 'S-a1b2c3d4e5' } };
  const census = await open(CALVIN, { seenIt });
  await census.capture();
  assert.match(census.result(), /The page image was not downloaded again: it is already saved in the archive, source S-a1b2c3d4e5\. When you file this entry, it normally joins the source that has the page\./);
  // Two baptisms on one register page are two records, and it is no census page.
  const register = await open(CALVIN, { seenIt });
  register.$('f-type').value = 'vital-record';
  await register.capture();
  assert.match(register.result(), /When you file this entry, it gets a source of its own\./);
  assert.doesNotMatch(register.result(), /census page/);
});

test('a page waiting in the inbox (Seen It: captured) is named as such', async () => {
  const p = await open(CALVIN, { seenIt: { 'img:90001:4000123_00045': 'captured' } });
  await p.capture();
  assert.deepStrictEqual((await recordData(p.written[0])).record.same_image_as, { where: 'inbox' });
  assert.match(p.result(), /a capture waiting in the inbox to be filed/);
});

// ── PR #213 review: what a bundle says about its own scan ────────────────────

test('record-data.json says whether THIS capture holds the scan (Codex 4500176561, audit #1)', async () => {
  // imageId is only the image the record links to. imageSaved is what Seen
  // It's helper may count as "this page is saved".
  const good = await open(CALVIN);
  await good.capture();
  let rec = (await recordData(good.written[0])).record;
  assert.strictEqual(rec.imageId, '4000123_00045');
  assert.strictEqual(rec.imageSaved, true);

  const refused = await open(CALVIN, { image: { ok: false, error: 'Ancestry refused (HTTP 403)' } });
  await refused.capture();
  rec = (await recordData(refused.written[0])).record;
  assert.strictEqual(rec.imageId, '4000123_00045'); // still the link
  assert.strictEqual(rec.imageSaved, false);

  const shot = await open(CALVIN);
  dropFile(shot, 'screenshot.png');
  shot.$('f-provisional').checked = true;
  await shot.capture();
  assert.strictEqual((await recordData(shot.written[0])).record.imageSaved, false);

  const index = await open(ETHEL);
  await index.capture();
  assert.strictEqual((await recordData(index.written[0])).record.imageSaved, false);
});

// ── end to end: the panel's bundles, Seen It's helper, the next capture ──────
// The real chain behind "already saved": the panel stages a bundle, Seen It's
// helper (seen-it/host/seenit_host.py scan_known) reads the download folder,
// and its answer decides whether the next household member's capture
// downloads the page. Runs the helper with the Python on this computer; skipped
// (and says so) if there is none.

const { spawnSync } = require('node:child_process');
const os = require('node:os');

function findPython() {
  const tries = process.env.FHA_PYTHON ? [[process.env.FHA_PYTHON]]
    : [['py', '-3'], ['python3'], ['python']];
  for (const cmd of tries) {
    const r = spawnSync(cmd[0], cmd.slice(1).concat(['-c', 'import sys; print(sys.version_info[0])']), { encoding: 'utf8' });
    if (r.status === 0 && r.stdout.trim() === '3') return cmd;
  }
  return null;
}
const PYTHON = findPython();

// Write what the panel staged, as the browser's download would, and ask the helper.
async function helperAnswerFor(bundles) {
  const staging = fs.mkdtempSync(path.join(os.tmpdir(), 'fha-seenit-e2e-'));
  try {
    for (const spec of bundles) {
      const dir = path.join(staging, spec.bundleName);
      fs.mkdirSync(dir, { recursive: true });
      fs.writeFileSync(path.join(dir, 'page.html'), spec.pageHtml);
      for (const a of spec.assets) fs.writeFileSync(path.join(dir, a.filename), Buffer.from(await a.blob.arrayBuffer()));
      fs.writeFileSync(path.join(dir, 'capture.json'), JSON.stringify(spec.captureJson, null, 2));
    }
    const host = path.join(REPO, 'seen-it', 'host');
    const code = 'import json, sys; sys.path.insert(0, sys.argv[1]); import seenit_host as h; ' +
      'items, _ = h.scan_known({"captured": [sys.argv[2]]}); print(json.dumps(items))';
    const r = spawnSync(PYTHON[0], PYTHON.slice(1).concat(['-c', code, host, staging]), { encoding: 'utf8' });
    assert.strictEqual(r.status, 0, r.stderr);
    return JSON.parse(r.stdout);
  } finally {
    fs.rmSync(staging, { recursive: true, force: true });
  }
}

test('Seen It counts a census page as saved only after a capture really saved it (Codex 4500176561)',
  { skip: PYTHON ? false : 'no Python 3 on this computer to run seen-it/host/seenit_host.py' }, async () => {
    const scenarios = [
      ['a good capture', {}, null, true],
      ['a refused scan', { image: { ok: false, error: 'Ancestry refused (HTTP 403)' } }, null, false],
      ['a screen capture only', {}, 'screenshot.png', false],
    ];
    for (const [what, opts, shot, saved] of scenarios) {
      const first = await open(CALVIN, opts);
      if (shot) {
        dropFile(first, shot);
        first.$('f-provisional').checked = true;
      }
      await first.capture();
      const items = await helperAnswerFor(first.written);
      // The record itself is captured either way; its page only when saved.
      assert.strictEqual(items['rec:90001:1000001'].state, 'captured', what);
      assert.strictEqual('img:90001:4000123_00045' in items, saved, what);

      // Seen It answers the next capture from exactly what the helper found.
      const seenIt = {};
      for (const [k, v] of Object.entries(items)) seenIt[k] = v.sid ? { state: v.state, sid: v.sid } : v.state;
      const next = await open(HARRIET, { seenIt });
      await next.capture();
      assert.strictEqual(imageAsks(next).length, saved ? 0 : 1, what + ': the next person\'s page');
      assert.strictEqual(next.files(next.written[0]).includes('record.jpg'), !saved, what);

      // And the household member's bundle never claims the page for itself.
      if (saved) {
        const again = await helperAnswerFor([first.written[0], next.written[0]]);
        assert.ok('img:90001:4000123_00045' in again);
        const only = await helperAnswerFor([next.written[0]]);
        assert.ok(!('img:90001:4000123_00045' in only), 'a bundle pointing at another holds no page');
        assert.strictEqual(only['rec:90001:1000002'].state, 'captured');
      }
    }
  });

test('a record with no scan keeps the page copy even when it was unticked (audit #4)', async () => {
  // Filed alone, record-data.json would become the source's main file and
  // lose its role; the page copy is what the index is filed with.
  for (const [url, opts] of [[ETHEL, {}], [CALVIN, { image: { ok: false, error: 'no answer' } }]]) {
    const p = await open(url, opts);
    p.$('cb-pagecopy').checked = false;
    await p.capture();
    const cap = p.capJson(p.written[0]);
    assert.deepStrictEqual(cap.assets.map((a) => [a.file, a.role]),
      [['page-snapshot.html', 'webpage'], ['record-data.json', 'site-data']], url);
    assert.match(p.result(), /A copy of the web page was kept too/);
  }
  // With a scan, an unticked page copy stays off.
  const p = await open(CALVIN);
  p.$('cb-pagecopy').checked = false;
  await p.capture();
  assert.deepStrictEqual(p.files(p.written[0]), ['record.jpg', 'record-data.json']);
  assert.doesNotMatch(p.result(), /copy of the web page was kept/);
});

test('a household member pointing at another capture also keeps the page copy (audit #4)', async () => {
  const p = await open(CALVIN);
  p.$('cb-pagecopy').checked = false;
  await p.capture();
  await p.navigate(HARRIET);
  await p.capture();
  assert.deepStrictEqual(p.files(p.written[1]), ['page-snapshot.html', 'record-data.json']);
});

test('without Seen It, or when it does not know the page, the page is downloaded', async () => {
  for (const seenIt of [undefined, {}, { 'img:90001:other': 'filed' }]) {
    const p = await open(CALVIN, { seenIt });
    await p.capture();
    assert.strictEqual(imageAsks(p).length, 1, JSON.stringify(seenIt));
    assert.ok(p.files(p.written[0]).includes('record.jpg'));
  }
});

test('the Seen It id the panel asks is the one its manifest key gives everyone', () => {
  // Chrome derives an unpacked extension's id from its manifest "key": the
  // first 32 hex digits of the key's SHA-256, written a-p.
  const key = JSON.parse(fs.readFileSync(path.join(REPO, 'seen-it', 'manifest.json'), 'utf8')).key;
  const hex = crypto.createHash('sha256').update(Buffer.from(key, 'base64')).digest('hex').slice(0, 32);
  const id = [...hex].map((c) => String.fromCharCode(97 + parseInt(c, 16))).join('');
  assert.ok(read('panel.js').includes("const SEEN_IT_ID = '" + id + "';"), 'panel.js should ask ' + id);
});

// ── the panel elsewhere is untouched ─────────────────────────────────────────

test('choosing "the page copy is the record" on a record page saves just the page copy', async () => {
  const p = await open(CALVIN);
  p.doc.radios.forEach((r) => { r.checked = r.value === 'none'; });
  await p.capture();
  assert.strictEqual(p.written.length, 1);
  assert.ok(!p.sent.some((m) => m.action === 'ancestryRecordInfo'));
  assert.deepStrictEqual(p.files(p.written[0]), ['page-snapshot.html']);
});

// ── PR #214 review sweep: the tab moves mid-capture; a recapture ────────────

async function untilHeld(h) {
  for (let i = 0; i < 200 && !h.held; i++) await tick();
  assert.ok(h.held, 'the held request was never made');
}

test('moving to the next record while the scan downloads: the bundle is all the record captured (#214 sweep)', async () => {
  const hold = holdFirst(ancestrySite(), 'ancestryImage');
  const p = await open(CALVIN, { respond: hold.respond });
  const pending = p.capture();
  await untilHeld(hold);
  await p.navigate(ETHEL);
  hold.release();
  await pending;
  await settle();
  assert.strictEqual(p.written.length, 1, p.result());
  const b = p.written[0];
  assert.strictEqual(b.captureJson.url, CALVIN);
  assert.match(await asset(b, 'page-snapshot.html').blob.text(), /records\/1000001/);
  assert.strictEqual((await recordData(b)).record.recordId, '1000001');
});

test('moving to another record while it is being read: nothing is saved (#214 sweep)', async () => {
  const hold = holdFirst(ancestrySite(), 'ancestryRecordInfo');
  const p = await open(CALVIN, { respond: hold.respond });
  const pending = p.capture();
  await untilHeld(hold);
  await p.navigate(ETHEL);
  hold.release();
  await pending;
  await settle();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /the page in the tab changed while this record was being saved, so nothing was saved/);
});

test('a recapture of the same record keeps her corrections (#214 sweep)', async () => {
  const p = await open(CALVIN, { image: { ok: false, error: 'Ancestry refused (HTTP 403)' } });
  p.$('f-title').value = 'Calvin Hartley, Fairview, 1880';
  await p.$('f-title').fire('input');
  p.$('f-date').value = '1880-06';
  await p.$('f-date').fire('input');
  await p.capture();
  dropFile(p, 'calvin-1880.jpg');
  await p.capture();
  assert.strictEqual(p.written.length, 2);
  assert.strictEqual(p.written[1].captureJson.title, 'Calvin Hartley, Fairview, 1880');
  assert.strictEqual(p.written[1].captureJson.source_date, '1880-06');
});

// ── PR #214, second Codex round (sweep) ──────────────────────────────────────

const failingSingleFile = (respond) => (msg, tab) =>
  (msg.action === 'singlefile' ? { ok: false, error: 'the page is too large to copy' } : respond(msg, tab));

test('a title she typed is filed as typed, even one ending like the tab\'s (#214 sweep)', async () => {
  for (const typed of ['Calvin Hartley census page - Ancestry.com', 'Calvin in 1880 | Ancestry']) {
    const p = await open(CALVIN);
    p.$('f-title').value = typed;
    await p.$('f-title').fire('input');
    await p.capture();
    assert.strictEqual(p.written[0].captureJson.title, typed);
  }
  const p = await open(CALVIN);   // untouched: the tab's title gives way
  await p.capture();
  assert.strictEqual(p.written[0].captureJson.title, 'Calvin Hartley - 1880 United States Federal Census');
});

test('page copy unticked and it cannot be made, but the scan is there: the record is still saved (#214 sweep)', async () => {
  const p = await open(CALVIN, { respond: failingSingleFile(ancestrySite()) });
  p.$('cb-pagecopy').checked = false;
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.deepStrictEqual(p.files(p.written[0]), ['record.jpg', 'record-data.json']);
  assert.ok(!p.sent.some((m) => m.action === 'singlefile'));
});

test('an index entry needs its page copy: if it cannot be made, nothing half-filed is saved (#214 sweep)', async () => {
  const p = await open(ETHEL, { respond: failingSingleFile(ancestrySite()) });
  p.$('cb-pagecopy').checked = false;
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /the copy of the web page could not be made/);
});

test('PR #221 sweep (F8): the page going away while the scan downloads says "the page changed", not Chrome\'s port error', async () => {
  const site = ancestrySite();
  const hold = holdFirst((msg, tab) => (msg.action === 'ancestryImage' ? PORT_CLOSED : site(msg, tab)), 'ancestryImage');
  const p = await openPanel({ url: CALVIN, respond: hold.respond });
  const pending = p.capture();
  for (let i = 0; i < 200 && !hold.held; i++) await tick();
  assert.ok(hold.held);
  await p.navigate(ETHEL);
  hold.release();
  await pending;
  await settle();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /^Could not capture: the page in the tab changed while this record was being saved, so nothing was saved/);
  assert.doesNotMatch(p.result(), /message port/);
});

// ── a photo someone shared to their tree ─────────────────────────────────────
// The owner: "we should be able to download shared photos as sources". On a
// photo's viewer page Capture saves the photo and its Details as a bundle
// that files as a PHOTO source, under the address Seen It knows it by. The
// page is the synthetic viewer page tests/fixtures/capture-samples/
// ancestry-media-photo.html; the bundle it stages is the committed sample
// in browser-companion/test-bundle/, which tests/test_browser_companion.py
// files through `fha process`.

const MEDIA_ID = '7c0ffee0-1234-4abc-8def-0123456789ab';
const PHOTO = 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + MEDIA_ID;
const PHOTO_OPEN = PHOTO + '?destTreeId=90000003&destPersonId=90000004&hid=h1&usePUBJs=true';
const HINTS = 'https://www.ancestry.com/family-trees/90000001/people/90000002/hints';
// A tiny file shaped like a JPEG (start, a JFIF header, one scan, end), so
// the archive's picture-data hash can read it: fictional, not a picture.
const PHOTO_BYTES = Buffer.from('\xff\xd8\xff\xe0\x00\x07JFIF\x00\xff\xda\x00\x04\x00\x00' +
  'fictional shared photo\xff\xd9', 'latin1');
const SAMPLE_BUNDLE = path.join(REPO, 'browser-companion', 'test-bundle',
  'thomas-and-margaret-hartley-at-the-fairview-farm-about-1925-20261110-101500-k3m9px');
const PHOTO_FILE = 'ancestry-' + MEDIA_ID + '-photo.jpg';

// The content script on the photo's page, answering as content.js does, or
// on a person's Hints page. `photo` is how the photo fetch answers;
// `detailsAtFirst: false` is a Details panel she opened only after the panel
// first read the page.
const photoCopies = []; // every page copy a shared photo's page was asked for
function photoSite({ photo, detailsAtFirst = true, detailsNever = false, edit, oldPageScript = false } = {}) {
  const raw = fs.readFileSync(path.join(SAMPLES, 'ancestry-media-photo.html'), 'utf8');
  const html = edit ? edit(raw) : raw; // `edit`: the page as some other photo shows it
  let reads = 0;
  return (msg, tab) => {
    const full = parse(html);
    const doc = detailsNever ? parse('<html><title>' + full.title + '</title><body>' +
      '<img src="https://www.ancestry.com/api/media/retrieval/v2/image/namespaces/4242/media/' + MEDIA_ID +
      '?client=trees-mediaservice&amp;imageQuality=hq"></body></html>') : full;
    const media = anc.ancParseMediaPage(tab.url);
    const read = (d) => {
      const info = anc.ancMediaFrom(d, tab.url, { title: d.title, origin: 'https://www.ancestry.com' });
      if (info.ok) info.hints = anc.ancMediaHints(info.details);
      return info;
    };
    switch (msg.action) {
      case 'prefill': {
        reads += 1;
        const closed = !detailsAtFirst && reads === 1;
        const info = media ? read(closed ? parse('<html><title>' + doc.title + '</title></html>') : doc) : null;
        return {
          ok: true,
          prefill: {
            url: tab.url, title: info ? info.media.title : 'Hints for Thomas Hartley',
            sourceDate: info ? info.hints.sourceDate || '' : null,
            people: info ? (info.details.linkedTo || []).slice() : [],
            repository: 'ancestry.com', recipeHint: 'ancestry',
            // As content.js: a photo unless its Ancestry category names a document (#261).
            sourceType: media ? (info && info.hints.sourceType) || 'photo' : undefined,
            ancestryPhoto: !!media, ancestryMediaId: media ? media.mediaId : null,
            ancestryPhotoShown: info && !oldPageScript ? Object.keys(info.details) : undefined,
            ancestryRecord: !!anc.ancParseRecordPage(tab.url),
          },
        };
      }
      case 'ancestryPhotoInfo':
        return read(doc);
      case 'ancestryPhoto':
        return photo || { ok: true, base64: PHOTO_BYTES.toString('base64'), ext: 'jpg', contentType: 'image/jpeg' };
      case 'pagehtml':
        // content.js serializePage: the page as it is - the scrape source,
        // which ingestion reads and never files.
        return { ok: true, html };
      case 'singlefile':
        // A shared photo never asks for a copy of the page (PR #258 round 4).
        // Asked anyway, it answers as content.js would: the page itself.
        photoCopies.push(tab.url);
        return { ok: true, html: serialize(doc) };
      default: return { ok: false, error: 'unexpected ' + msg.action };
    }
  };
}
const openPhoto = (url, opts) => openPanel(Object.assign({ url, respond: photoSite(opts) }, opts || {}));
const photoAsks = (p) => p.sent.filter((m) => m.action === 'ancestryPhoto');

test('round 4: a shared photo never keeps a copy of Ancestry\'s page, whatever the page-copy setting', async () => {
  // Ancestry's page lists the other members who saved the photo: the archive
  // keeps the photo and its details instead (the owner's call, reversible).
  photoCopies.length = 0;
  const p = await openPhoto(PHOTO_OPEN);
  assert.strictEqual(p.$('cb-pagecopy').checked, true, 'her page-copy setting is left as it is');
  assert.strictEqual(p.$('page-copy-card').style.display, 'none');
  assert.strictEqual(p.$('opt-none').style.display, 'none', '"the page copy is the record" is not offered either');
  assert.strictEqual(p.$('pagecopy-note').style.display, 'block');
  assert.doesNotMatch(p.$('asset-status').textContent, /Whole-page copy/);
  await p.capture();
  assert.deepStrictEqual(p.files(p.written[0]), [PHOTO_FILE, 'photo-data.json']);
  assert.deepStrictEqual(photoCopies, [], 'a page copy was asked for');
  // On a record page the copy is offered and kept, as before.
  const rec = await open(CALVIN);
  assert.strictEqual(rec.$('page-copy-card').style.display, '');
  await rec.capture();
  assert.ok(rec.files(rec.written[0]).includes('page-snapshot.html'));
});

test('a shared photo\'s page offers "Capture this photo"; a record page and a Hints page do not', async () => {
  const p = await openPhoto(PHOTO_OPEN);
  assert.strictEqual(p.$('btn-capture').textContent, 'Capture this photo');
  assert.match(p.$('recipe-banner').textContent, /^Looks like a photo shared on Ancestry\./);
  assert.match(p.$('asset-status').textContent, /Record files: the photo \+ its details \(Ancestry, auto\)/);
  assert.strictEqual(p.$('f-type').value, 'photo');
  // Out of scope: the "Evaluate photo" panel on a Hints page keeps the page's
  // own address, so the panel cannot tell which photo is open there.
  const hints = await openPhoto(HINTS);
  assert.strictEqual(hints.$('btn-capture').textContent, 'Capture & save');
  assert.doesNotMatch(hints.$('asset-status').textContent, /the photo/);
  const rec = await open(CALVIN);
  assert.strictEqual(rec.$('btn-capture').textContent, 'Capture & save');
});

test('the people the photo is linked to are offered as people she can untick, never added behind her back', async () => {
  const p = await openPhoto(PHOTO_OPEN);
  assert.deepStrictEqual(p.$('people-list').children.map((l) => l.children[1].textContent),
    ['Thomas Hartley', 'Margaret Hartley']);
  // She unticks one: it is not filed with the photo.
  p.$('people-list').children[1].children[0].checked = false;
  await p.capture();
  assert.deepStrictEqual(p.capJson(p.written[0]).people, ['Thomas Hartley']);
});

test('round 3 (Codex PRRT_kwDOS6vm6c61wZYJ): Details opened after the panel read the page are shown before anything is saved', async () => {
  const late = await openPhoto(PHOTO_OPEN, { detailsAtFirst: false });
  assert.deepStrictEqual(late.$('people-list').children, []);
  // The first Capture reads the page again, finds the Details, and saves nothing.
  await late.capture();
  assert.strictEqual(late.written.length, 0);
  assert.strictEqual(late.result(), 'More details are on the page now. Check the people below, then press Capture this photo.');
  assert.match(late.resultClass(), /warn/);
  assert.deepStrictEqual(late.$('people-list').children.map((l) => [l.children[1].textContent, l.children[0].checked]),
    [['Thomas Hartley', true], ['Margaret Hartley', true]]);
  assert.strictEqual(late.$('f-date').value, '1925~');
  assert.strictEqual(photoAsks(late).length, 0, 'the photo is not fetched before she has checked');
  // She unticks one and presses Capture: one bundle, with what she saw.
  late.$('people-list').children[1].children[0].checked = false;
  await late.capture();
  assert.strictEqual(late.written.length, 1);
  const cap = late.capJson(late.written[0]);
  assert.deepStrictEqual(cap.people, ['Thomas Hartley']);
  assert.strictEqual(cap.source_date, '1925~');
  // No advice anywhere to capture the same photo again once it is staged.
  assert.doesNotMatch(late.result(), /again/i);
});

test('round 3: a page script that does not say which Details it read still stages once the names are shown', async () => {
  // (scratch258/advice-retry.test.js) Capture, the names appear; Re-read
  // page; Capture: one bundle, not a second "found more".
  const p = await openPhoto(PHOTO_OPEN, { detailsAtFirst: false, oldPageScript: true });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  await p.reread();
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
});

test('round 3 (audit C): a photo with nothing new on the page is staged once, with no advice to capture it again', async () => {
  const p = await openPhoto(PHOTO_OPEN);
  await p.capture();
  assert.strictEqual(p.written.length, 1);
  assert.doesNotMatch(p.result(), /again/i);
  // Details closed on the page: said BEFORE Capture, never after.
  const closed = await openPhoto(PHOTO_OPEN, { detailsAtFirst: false, detailsNever: true });
  assert.match(closed.$('asset-status').textContent, /The add-on couldn’t find this photo’s Details on the page \(they may be closed, or Ancestry shows them in a way it doesn’t recognise yet\)\. The photo and its address are saved; its date, place and description can be read on Ancestry from that address/);
  await closed.capture();
  assert.strictEqual(closed.written.length, 1);
  assert.doesNotMatch(closed.result(), /again/i);
});

test('#261: on Ancestry\'s own Details panel the add-on finds the Details - no "couldn\'t find" - and files its title and people', async () => {
  // The panel as a real page drew it: a title and a category, the member
  // who shared it, two linked people (tests/fixtures/capture-samples/
  // ancestry-media-panel.html, fictional Hartleys).
  const panel = fs.readFileSync(path.join(SAMPLES, 'ancestry-media-panel.html'), 'utf8')
    .replace(/<div class="mediaDataFieldWrapper"><div class="mediaDataField flex  "><span aria-label="(Date|Location|Description)"[^]*?<\/div><\/div>/g, '');
  assert.ok(!/aria-label="(Date|Location|Description)"/.test(panel) && /aria-label="Category"/.test(panel), 'the fixture edit took');
  const p = await openPhoto(PHOTO_OPEN, { edit: () => panel });
  assert.doesNotMatch(p.$('asset-status').textContent, /couldn’t find this photo’s Details/);
  assert.deepStrictEqual(p.$('people-list').children.map((l) => l.children[1].textContent), ['Thomas Hartley', 'Margaret Hartley']);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const data = JSON.parse(await p.written[0].assets.find((a) => a.filename === 'photo-data.json').blob.text());
  assert.deepStrictEqual(data.details, {
    title: 'Wedding of Thomas Hartley and Margaret Ellis',
    category: 'Portrait / Family Photo',
    originallyAddedBy: 'hartley_family_tree on 3 Mar 2015',
    linkedTo: ['Thomas Hartley', 'Margaret Hartley'],
  });
  const kept = JSON.stringify(p.capJson(p.written[0])) + JSON.stringify(data);
  for (const never of ['cousin_member_one', 'cousin_member_two', 'cousin_member_three']) {
    assert.ok(!kept.includes(never), 'kept from the page: ' + never);
  }
  // A portrait is a photo: its picture is the photo's front, for her photo library.
  const cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.source_type, 'photo');
  assert.strictEqual(cap.assets.find((a) => a.mode === 'ancestry-media').role, 'front');
});

// #261 audit A1: she moves to photo B with Ancestry's gallery arrow; the
// panel reads the page before Ancestry's Details panel shows B, so the form
// is filled from photo A. By Capture the page shows B. B must never be
// filed with A's date (or title, or Kind, or people).
const PHOTO_B = '0b0b0b0b-1234-4abc-8def-0123456789ab';
const PHOTO_B_URL = 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + PHOTO_B;
const PANEL_A = fs.readFileSync(path.join(SAMPLES, 'ancestry-media-panel.html'), 'utf8').replace('<div class="viewerStage">',
  '<div class="viewerStage"><img id="' + PHOTO_B + '" src="https://www.ancestry.com/api/media/retrieval/v2/image/namespaces/4242/media/' +
  PHOTO_B + '?client=trees-mediaservice&amp;imageQuality=hq">');
const A_DATE_FIELD = '<div class="mediaDataFieldWrapper"><div class="mediaDataField flex  "><span aria-label="Date" class="icon iconCalendar">' +
  '</span><span class="mediaDataFieldValue textWrap ">12 Jun 1919</span></div></div>';
const A_TITLE = 'Wedding of Thomas Hartley and Margaret Ellis</span>';
// The page as the panel first reads it (A's Details), then as it is at Capture.
function stalePanelSite(pageB) {
  let reads = 0;
  return (msg, tab) => {
    const read = (html) => {
      const d = parse(html);
      const i = anc.ancMediaFrom(d, tab.url, { title: d.title, origin: 'https://www.ancestry.com' });
      i.hints = anc.ancMediaHints(i.details);
      return i;
    };
    switch (msg.action) {
      case 'prefill': {
        reads += 1;
        const info = read(reads === 1 ? PANEL_A : pageB);
        return { ok: true, prefill: { url: tab.url, title: info.media.title, sourceDate: info.hints.sourceDate || '',
          people: (info.details.linkedTo || []).slice(), repository: 'ancestry.com', recipeHint: 'ancestry',
          sourceType: info.hints.sourceType || 'photo', ancestryPhoto: true, ancestryMediaId: PHOTO_B,
          ancestryPhotoShown: Object.keys(info.details), ancestryRecord: false } };
      }
      case 'ancestryPhotoInfo': return read(pageB);
      case 'ancestryPhoto': return { ok: true, base64: PHOTO_BYTES.toString('base64'), ext: 'jpg', contentType: 'image/jpeg' };
      case 'pagehtml': return { ok: true, html: pageB };
      default: return { ok: false, error: 'unexpected ' + msg.action };
    }
  };
}

test('#261 audit A1: photo B is never filed with photo A\'s date - the form shows B\'s first, then Capture files it', async () => {
  const pageB = PANEL_A.replace('>12 Jun 1919<', '>4 Feb 1958<').replace(A_TITLE, 'Photo B title</span>');
  const p = await openPanel({ url: PHOTO_B_URL, respond: stalePanelSite(pageB) });
  assert.strictEqual(p.$('f-date').value, '1919-06-12'); // A's, as first read
  await p.capture();
  assert.strictEqual(p.written.length, 0, 'nothing is saved while the form shows another photo\'s details');
  assert.match(p.result(), /Check .* then press Capture this photo/);
  assert.match(p.resultClass(), /warn/);
  assert.strictEqual(p.$('f-date').value, '1958-02-04');
  assert.strictEqual(p.$('f-title').value, 'Photo B title');
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.source_date, '1958-02-04');
  assert.strictEqual(cap.title, 'Photo B title');
});

test('#261 audit A1: an undated photo B after a dated photo A is filed undated', async () => {
  const pageB = PANEL_A.replace(A_DATE_FIELD, '').replace(A_TITLE, 'Photo B title</span>');
  assert.ok(pageB !== PANEL_A.replace(A_TITLE, 'Photo B title</span>'), 'the fixture edit took');
  const p = await openPanel({ url: PHOTO_B_URL, respond: stalePanelSite(pageB) });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.strictEqual(p.$('f-date').value, '');
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.ok(!p.capJson(p.written[0]).source_date, 'no date is filed');
});

test('#261 audit A1: what she typed herself always wins; people she never touched follow photo B', async () => {
  // B is linked to Margaret only, and is a document; she typed a date.
  const pageB = PANEL_A.replace('>12 Jun 1919<', '>4 Feb 1958<').replace(A_TITLE, 'Obituary for Thomas Hartley</span>')
    .replace('Portrait / Family Photo', 'Document / Certificate')
    .replace(/<button type="button" class="ancBtn sml inThisTreeButton[^>]*><img[^>]*><span class="linkedToName textClipped extraSpace">Thomas Hartley<\/span><\/button>/, '');
  assert.ok(!/linkedToName[^>]*>Thomas Hartley/.test(pageB), 'the fixture edit took');
  const p = await openPanel({ url: PHOTO_B_URL, respond: stalePanelSite(pageB) });
  p.$('f-date').value = 'abt 1950';
  await p.$('f-date').fire('input');
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.strictEqual(p.$('f-date').value, 'abt 1950'); // hers
  assert.strictEqual(p.$('f-type').value, 'newspaper'); // B's Kind
  assert.strictEqual(p.$('btn-capture').textContent, 'Capture this record');
  assert.deepStrictEqual(p.$('people-list').children.map((l) => l.children[1].textContent), ['Margaret Hartley']);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.source_date, 'abt 1950');
  assert.strictEqual(cap.source_type, 'newspaper');
  assert.deepStrictEqual(cap.people, ['Margaret Hartley']);
});

// #261 audit B1: she presses Capture at once, and Ancestry's Details still
// describe photo A on every read - B's picture, with B's title as its alt
// text, is already there. `site.html` is the page as it is now; the prefill
// answers as content.js does.
function behindSite(html) {
  const site = { html };
  site.respond = (msg, tab) => {
    const read = () => {
      const d = parse(site.html);
      const i = anc.ancMediaFrom(d, tab.url, { title: d.title, origin: 'https://www.ancestry.com' });
      if (i.ok) i.hints = anc.ancMediaHints(i.details);
      return i;
    };
    switch (msg.action) {
      case 'prefill': {
        const info = read();
        const ok = info.ok ? info : null;
        return { ok: true, prefill: { url: tab.url, title: ok ? ok.media.title : 'Photo B | Ancestry',
          sourceDate: ok ? ok.hints.sourceDate || '' : null, people: ok ? (ok.details.linkedTo || []).slice() : [],
          repository: 'ancestry.com', recipeHint: 'ancestry', sourceType: (ok && ok.hints.sourceType) || 'photo',
          ancestryPhoto: true, ancestryMediaId: PHOTO_B, ancestryPhotoShown: ok ? Object.keys(ok.details) : null,
          ancestryPhotoNotReady: !info.ok && info.transient ? info.error : null, ancestryRecord: false } };
      }
      case 'ancestryPhotoInfo': return read();
      case 'ancestryPhoto': return { ok: true, base64: PHOTO_BYTES.toString('base64'), ext: 'jpg', contentType: 'image/jpeg' };
      case 'pagehtml': return { ok: true, html: site.html };
      default: return { ok: false, error: 'unexpected ' + msg.action };
    }
  };
  return site;
}

test('#261 audit B1: photo B is never filed with photo A\'s details, however fast she presses Capture', async () => {
  const stale = PANEL_A.replace('<img id="' + PHOTO_B + '" src=', '<img id="' + PHOTO_B + '" alt="Photo B" src=');
  assert.ok(stale.includes('alt="Photo B"'), 'the fixture edit took');
  const site = behindSite(stale);
  const p = await openPanel({ url: PHOTO_B_URL, respond: site.respond });
  assert.match(p.$('asset-status').textContent, /The details on the page have not caught up with the photo yet - wait a moment, then press Re-read page \(or press Capture this photo twice to save the photo and its address without them\)/);
  assert.deepStrictEqual(p.$('people-list').children, []);
  assert.strictEqual(p.$('f-date').value, '');
  await p.capture();
  assert.strictEqual(p.written.length, 0, 'nothing is saved with another photo\'s details');
  assert.strictEqual(p.result(), 'The details on the page have not caught up with the photo yet, so nothing was saved. ' +
    'Wait a moment and press Capture this photo again: if they have caught up by then, they are saved with it; if not, ' +
    'the photo and its address are saved without them (they can still be read on Ancestry from that address).');
  assert.match(p.resultClass(), /warn/);
  // Ancestry catches up before she presses again: the normal way - B's own
  // details are shown to her, then filed.
  site.html = stale.replace('>12 Jun 1919<', '>4 Feb 1958<').replace(A_TITLE, 'Photo B</span>');
  await p.capture();
  assert.strictEqual(p.written.length, 0, 'what the page now shows is put in front of her first');
  assert.strictEqual(p.$('f-date').value, '1958-02-04');
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.title, 'Photo B');
  assert.strictEqual(cap.source_date, '1958-02-04');
  assert.ok(!JSON.stringify(cap).includes('Wedding'));
});

test('#261 audit C1: if Ancestry never catches up, the second press saves the photo and its address without the page\'s details', async () => {
  // Photo A's panel (12 Jun 1919, Thomas and Margaret) on photo B's page,
  // whose picture's alt text is B's title - on every read.
  const stale = PANEL_A.replace('<img id="' + PHOTO_B + '" src=', '<img id="' + PHOTO_B + '" alt="Photo B at the farm" src=');
  const site = behindSite(stale);
  const p = await openPanel({ url: PHOTO_B_URL, respond: site.respond });
  p.$('f-notes').value = 'From cousin Ruth.';
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.url, PHOTO_B_URL);
  assert.strictEqual(cap.title, 'Photo B at the farm'); // its picture's own alt text
  assert.ok(!cap.source_date, 'no date');
  assert.strictEqual(cap.source_type, 'photo');
  assert.ok(!cap.people || cap.people.length === 0, 'no people');
  assert.strictEqual(cap.assets.find((a) => a.mode === 'ancestry-media').role, 'front');
  assert.strictEqual(cap.notes, 'From cousin Ruth.\n\nA photo on Ancestry. Its details on Ancestry ' +
    'were left out: the page had not caught up with the picture when it was saved. They can be read on Ancestry from the ' +
    'saved address.');
  const data = JSON.parse(await p.written[0].assets.find((a) => a.filename === 'photo-data.json').blob.text());
  assert.deepStrictEqual(data.details, {});
  assert.strictEqual(data.media.mediaId, PHOTO_B);
  assert.strictEqual(data.media.title, 'Photo B at the farm');
  const kept = JSON.stringify(cap) + JSON.stringify(data);
  for (const never of ['Wedding', '1919', 'Thomas Hartley', 'Margaret Hartley', 'Fairview', 'hartley_family_tree', 'cousin_member']) {
    assert.ok(!kept.includes(never), 'photo A\'s details were filed: ' + never);
  }
});

test('#261 audit C1: what she typed, chose and added herself is kept without the page\'s details; her own file saves at once', async () => {
  const stale = PANEL_A.replace('<img id="' + PHOTO_B + '" src=', '<img id="' + PHOTO_B + '" alt="Photo B at the farm" src=');
  const p = await openPanel({ url: PHOTO_B_URL, respond: behindSite(stale).respond });
  p.$('f-title').value = 'Aunt Ethel at the farm';
  await p.$('f-title').fire('input');
  p.$('f-date').value = '1931';
  await p.$('f-date').fire('input');
  p.$('f-type').value = 'letter';
  await p.$('f-type').fire('change');
  p.$('f-add-person').value = 'Ethel Hartley';
  await p.$('btn-add-person').fire('click');
  dropFile(p, 'my download.jpg');
  await p.capture();
  assert.strictEqual(p.written.length, 1, 'her own file is saved at the first press: ' + p.result());
  const cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.title, 'Aunt Ethel at the farm');
  assert.strictEqual(cap.source_date, '1931');
  assert.strictEqual(cap.source_type, 'letter');
  assert.deepStrictEqual(cap.people, ['Ethel Hartley']);
  assert.deepStrictEqual(cap.assets[0], { file: 'ancestry-' + PHOTO_B + '-photo.jpg', role: 'record', mode: 'manual',
    is_primary: true });
  const data = JSON.parse(await p.written[0].assets.find((a) => a.filename === 'photo-data.json').blob.text());
  assert.deepStrictEqual(data.details, {});
  assert.strictEqual(photoAsks(p).length, 0, 'her file is used; Ancestry is not asked');
});
test('#261 audit B2: on an item filed as a record, the panel\'s words say "item", not "photo"', async () => {
  const clip = '5eed0000-1234-4abc-8def-0123456789ab';
  const p = await openPhoto('https://www.ancestry.com/mediaui-viewer/collection/90003/tree/90000001/person/90000002/media/' +
    clip, { edit: () => fs.readFileSync(path.join(SAMPLES, 'ancestry-media-clipping.html'), 'utf8') });
  assert.strictEqual(p.$('btn-capture').textContent, 'Capture this record');
  assert.match(p.$('asset-status').textContent, /Record files: the item \+ its details \(Ancestry, auto\)/);
  assert.doesNotMatch(p.$('asset-status').textContent, /photo/);
  // She calls it a photo: the words follow her Kind.
  p.$('f-type').value = 'photo';
  await p.$('f-type').fire('change');
  assert.match(p.$('asset-status').textContent, /Record files: the photo \+ its details \(Ancestry, auto\)/);
});

// A newspaper clipping shared from Newspapers.com, which its sharer put in
// Ancestry's "Document / Certificate" category (#261, the owner: "should be
// saved as a document").
const CLIP_ID = '5eed0000-1234-4abc-8def-0123456789ab';
const CLIP_PAGE = 'https://www.ancestry.com/mediaui-viewer/collection/90003/tree/90000001/person/90000002/media/' + CLIP_ID;
const clipHtml = () => fs.readFileSync(path.join(SAMPLES, 'ancestry-media-clipping.html'), 'utf8');

test('#261: an obituary Ancestry files under "Document / Certificate" is captured as a newspaper record, for her documents', async () => {
  const p = await openPhoto(CLIP_PAGE + '?hid=h1', { edit: clipHtml });
  assert.strictEqual(p.$('f-type').value, 'newspaper');
  assert.strictEqual(p.$('btn-capture').textContent, 'Capture this record');
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.source_type, 'newspaper');
  assert.strictEqual(cap.url, CLIP_PAGE); // still the address Seen It knows (med:{mediaId})
  const picture = cap.assets.find((a) => a.mode === 'ancestry-media');
  assert.strictEqual(picture.role, 'record');
  assert.strictEqual(picture.file, 'ancestry-' + CLIP_ID + '-photo.jpg');
  assert.match(cap.notes, /^An item on Ancestry\. Its details on Ancestry:\nDate: 4 Feb 1958\n/);
  const data = JSON.parse(await p.written[0].assets.find((a) => a.filename === 'photo-data.json').blob.text());
  assert.strictEqual(data.details.category, 'Document / Certificate');
  const kept = JSON.stringify(cap) + JSON.stringify(data);
  for (const never of ['cousin_member_one', 'this article', 'Add a']) assert.ok(!kept.includes(never), never);
});

test('#261: the Kind she chooses decides - a document she calls a photo goes to her photos, and back', async () => {
  const p = await openPhoto(CLIP_PAGE, { edit: clipHtml });
  p.$('f-type').value = 'photo';
  await p.$('f-type').fire('change');
  assert.strictEqual(p.$('btn-capture').textContent, 'Capture this photo');
  await p.capture();
  let cap = p.capJson(p.written[0]);
  assert.strictEqual(cap.source_type, 'photo');
  assert.strictEqual(cap.assets.find((a) => a.mode === 'ancestry-media').role, 'front');
  assert.match(cap.notes, /^A photo on Ancestry\./);
  // A photo she calls a letter is a record.
  const q = await openPhoto(PHOTO_OPEN);
  assert.strictEqual(q.$('btn-capture').textContent, 'Capture this photo');
  q.$('f-type').value = 'letter';
  await q.$('f-type').fire('change');
  assert.strictEqual(q.$('btn-capture').textContent, 'Capture this record');
  await q.capture();
  cap = q.capJson(q.written[0]);
  assert.strictEqual(cap.source_type, 'letter');
  assert.strictEqual(cap.assets.find((a) => a.mode === 'ancestry-media').role, 'record');
});

// She may have shared it herself: the add-on cannot tell which member she is,
// so nothing it saves says "another member" shared it.
test('a shared photo\'s notes say "A photo on Ancestry", a document\'s "An item on Ancestry" - never "another member"', async () => {
  const p = await openPhoto(PHOTO_OPEN);
  await p.capture();
  const photo = p.capJson(p.written[0]).notes;
  assert.match(photo, /^A photo on Ancestry\. Its details on Ancestry:\nDate: abt 1925\n/);
  const q = await openPhoto(CLIP_PAGE, { edit: clipHtml });
  await q.capture();
  const item = q.capJson(q.written[0]).notes;
  assert.match(item, /^An item on Ancestry\. Its details on Ancestry:\nDate: 4 Feb 1958\n/);
  for (const notes of [photo, item]) assert.doesNotMatch(notes, /another member/);
});

test('photo-data.json\'s note says "item" for a shared item filed as a record, and never "another member"', async () => {
  const noteOf = async (p) => {
    await p.capture();
    return JSON.parse(await p.written[0].assets.find((a) => a.filename === 'photo-data.json').blob.text()).note;
  };
  const photo = await noteOf(await openPhoto(PHOTO_OPEN));
  assert.match(photo, /^Captured from Ancestry by the archive capture extension: a photo shared to an Ancestry tree\. "details" is what its Details panel showed - written by whoever shared it, not checked\. "photoSaved" is false/);
  const item = await noteOf(await openPhoto(CLIP_PAGE, { edit: clipHtml }));
  assert.match(item, /^Captured from Ancestry by the archive capture extension: an item shared to an Ancestry tree\. "details" is what its Details panel showed/);
  for (const note of [photo, item]) assert.doesNotMatch(note, /another member/);
});

test('Capture saves the shared photo as a photo source: the photo as served, its details, the address to keep', async () => {
  const p = await openPhoto(PHOTO_OPEN);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const b = p.written[0];
  assert.deepStrictEqual(p.files(b), [PHOTO_FILE, 'photo-data.json']);
  const cap = p.capJson(b);
  // The viewer's own address without how she got there: Seen It's med: key.
  assert.strictEqual(cap.url, PHOTO);
  assert.strictEqual(cap.title, 'Thomas and Margaret Hartley at the Fairview farm, about 1925');
  assert.strictEqual(cap.source_type, 'photo');
  assert.strictEqual(cap.source_date, '1925~');
  assert.deepStrictEqual(cap.people, ['Thomas Hartley', 'Margaret Hartley']);
  assert.deepStrictEqual(cap.assets, [
    { file: PHOTO_FILE, role: 'front', mode: 'ancestry-media', is_primary: true },
    { file: 'photo-data.json', role: 'site-data', mode: 'ancestry-media-data' },
  ]);
  // The photo as Ancestry sent it, never re-encoded: the page's bytes go
  // straight to bundle.js base64ToBlob (which the harness leaves as text).
  const photo = b.assets.find((a) => a.filename === PHOTO_FILE);
  assert.strictEqual(await photo.blob.text(), PHOTO_BYTES.toString('base64'));
  assert.strictEqual(photo.blob.type, 'image/jpeg');
  assert.deepStrictEqual(photoAsks(p), [{ action: 'ancestryPhoto', mediaId: MEDIA_ID }]);
  const data = JSON.parse(await b.assets.find((a) => a.filename === 'photo-data.json').blob.text());
  assert.deepStrictEqual(data.media, {
    mediaId: MEDIA_ID, treeId: '90000001', personId: '90000002', url: PHOTO,
    title: 'Thomas and Margaret Hartley at the Fairview farm, about 1925',
    imageUrl: 'https://www.ancestry.com/api/media/retrieval/v2/image/namespaces/4242/media/' + MEDIA_ID +
      '?client=trees-mediaservice&imageQuality=hq',
    photoSaved: true,
  });
  assert.strictEqual(data.details.place, 'Fairview, Breton, Kansas, USA');
  // Who first added it is kept with Ancestry's data, not in the record's notes.
  assert.strictEqual(data.details.originallyAddedBy, 'hartley_family_tree on 3 Mar 2015');
  assert.strictEqual(cap.notes, 'A photo on Ancestry. Its details on Ancestry:\n' +
    'Date: abt 1925\nPlace: Fairview, Breton, Kansas, USA\nLinked to: Thomas Hartley; Margaret Hartley\n\n' +
    'Description on Ancestry:\nThomas and Margaret on the porch of the farmhouse.\nThe dog is Shep.');
  // Other members who saved it are in nothing that is filed (page.html is
  // the scrape source only, never filed).
  const kept = JSON.stringify(cap) + JSON.stringify(data);
  for (const never of ['cousin_member_one', 'cousin_member_two', 'Saved by']) {
    assert.ok(!kept.includes(never), 'copied out of the page: ' + never);
  }
  assert.match(p.result(), /^Staged to \/dl\/fha-inbox\//);
  assert.doesNotMatch(p.resultClass(), /warn|error/);
});

test('the staged photo bundle is the committed sample that tests/test_browser_companion.py files', async () => {
  const p = await openPhoto(PHOTO_OPEN);
  await p.capture();
  const b = p.written[0];
  const sample = (name) => fs.readFileSync(path.join(SAMPLE_BUNDLE, name));
  const want = JSON.parse(sample('capture.json'));
  assert.deepStrictEqual(Object.assign({}, p.capJson(b), { accessed: want.accessed }), want);
  assert.strictEqual(b.pageHtml, sample('page.html').toString('utf8'));
  for (const a of b.assets) {
    // (The harness's base64ToBlob keeps the photo as its base64 text.)
    const got = a.filename === PHOTO_FILE ? Buffer.from(await a.blob.text(), 'base64')
      : Buffer.from(await a.blob.arrayBuffer());
    assert.ok(got.equals(sample(a.filename)), a.filename + ' differs from the sample');
  }
});

test('what she typed wins; a file she drops in is the photo, saved with its details', async () => {
  const p = await openPhoto(PHOTO_OPEN);
  p.$('f-title').value = 'Grandpa Tom and Grandma Maggie on the farm';
  await p.$('f-title').fire('input');
  p.$('f-date').value = '1926';
  dropFile(p, 'Hartley farm original.png');
  await p.capture();
  const b = p.written[0];
  const cap = p.capJson(b);
  assert.strictEqual(cap.title, 'Grandpa Tom and Grandma Maggie on the farm');
  assert.strictEqual(cap.source_date, '1926');
  assert.deepStrictEqual(p.files(b), ['ancestry-' + MEDIA_ID + '-photo.png', 'photo-data.json']);
  assert.deepStrictEqual(cap.assets[0], { file: 'ancestry-' + MEDIA_ID + '-photo.png', role: 'front', mode: 'manual',
    is_primary: true });
  assert.strictEqual(photoAsks(p).length, 0, 'her file is used; Ancestry is not asked');
});

test('PR #258 review: no photo, no capture - a refused photo stages nothing, and says how to add it by hand', async () => {
  const p = await openPhoto(PHOTO_OPEN, { photo: { ok: false, error: 'Ancestry refused the photo (HTTP 403) - sign in ' +
    'on this page and press Capture again' } });
  await p.capture();
  // A photo source without its picture would file as the photo (Seen It
  // would show it saved), and the retry with her own file a second source.
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /^Could not capture: the photo could not be fetched from Ancestry: Ancestry refused the photo \(HTTP 403\)/);
  assert.match(p.result(), /Nothing was saved\. If you can download the photo yourself \(right-click it, Save image as\), drop that file into the panel and press Capture this photo$/);
  assert.match(p.resultClass(), /error/);
  // Her downloaded file, dropped in: one capture, with her file as the photo.
  dropFile(p, 'downloaded.jpg');
  await p.capture();
  assert.strictEqual(p.written.length, 1);
  assert.deepStrictEqual(p.files(p.written[0]), [PHOTO_FILE, 'photo-data.json']);
  assert.strictEqual(p.capJson(p.written[0]).assets[0].mode, 'manual');
});

// ── a picture too small to be the whole thing (#956) ────────────────────────

const photoData = async (p) =>
  JSON.parse(await p.written[0].assets.find((a) => a.filename === 'photo-data.json').blob.text());
const SMALL = 'This is a small preview (400 by 312 pixels), not the full ';
const AT_NEWSPAPERS = ' Open it on Newspapers.com to save it at full size.';
const ELSEWHERE_LOOK = ' Look for the original where it was first published.';

test('#956: a clipping 400 pixels on its longer side is called a small preview, in the panel, the notes and photo-data.json',
  async () => {
    const p = await openPhoto(CLIP_PAGE, { edit: clipHtml, picture: { width: 400, height: 312 } });
    await p.capture();
    assert.strictEqual(p.written.length, 1, p.result());
    const say = SMALL + 'clipping.' + AT_NEWSPAPERS;
    assert.ok(p.result().includes('\n' + say), p.result());
    assert.match(p.resultClass(), /warn/);
    assert.ok(p.capJson(p.written[0]).notes.endsWith('\n\n' + say), p.capJson(p.written[0]).notes);
    const data = await photoData(p);
    assert.strictEqual(data.media.width, 400);
    assert.strictEqual(data.media.height, 312);
    assert.strictEqual(data.media.smallPreview, true);
    assert.strictEqual(data.media.photoSaved, true);
    assert.match(data.note, /"width" and "height" are the saved picture's size in pixels; "smallPreview" is true when its longer side is 400 pixels or less/);
  });

test('#956: a tall picture counts its height; 401 pixels is not called small', async () => {
  const tall = await openPhoto(PHOTO_OPEN, { picture: { width: 300, height: 400 } });
  await tall.capture();
  assert.strictEqual((await photoData(tall)).media.smallPreview, true);
  for (const picture of [{ width: 401, height: 312 }, { width: 312, height: 401 }]) {
    const p = await openPhoto(PHOTO_OPEN, { picture });
    await p.capture();
    const data = await photoData(p);
    assert.strictEqual(data.media.width, picture.width);
    assert.strictEqual(data.media.height, picture.height);
    assert.ok(!('smallPreview' in data.media));
    assert.doesNotMatch(p.result() + p.capJson(p.written[0]).notes, /small preview/);
    assert.doesNotMatch(p.resultClass(), /warn/);
  }
});

test('#956: a small family photo is "not the full picture"; without a known clipping, no Newspapers.com is named', async () => {
  const p = await openPhoto(PHOTO_OPEN, { picture: { width: 400, height: 312 } });
  await p.capture();
  const notes = p.capJson(p.written[0]).notes;
  assert.ok(notes.endsWith('\n\n' + SMALL + 'picture.' + ELSEWHERE_LOOK), notes);
  assert.ok(p.result().includes(SMALL + 'picture.' + ELSEWHERE_LOOK), p.result());
  assert.doesNotMatch(notes + p.result(), /Newspapers\.com/);
  // A newspaper item whose card links no clipping.
  const q = await openPhoto(CLIP_PAGE, { picture: { width: 400, height: 312 },
    edit: () => clipHtml().replace('class="mediaOriginallyShared"', 'class="mediaComment"') });
  await q.capture();
  assert.ok(q.capJson(q.written[0]).notes.endsWith(SMALL + 'clipping.' + ELSEWHERE_LOOK), q.capJson(q.written[0]).notes);
});

test('#956: a picture the browser cannot open is saved as before, with no size and no warning', async () => {
  const p = await openPhoto(PHOTO_OPEN);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.strictEqual(p.decoded.length, 1, 'the picture was not measured');
  const data = await photoData(p);
  for (const key of ['width', 'height', 'smallPreview']) assert.ok(!(key in data.media), key);
  assert.doesNotMatch(p.result() + p.capJson(p.written[0]).notes, /small preview/);
  assert.match(p.result(), /^Staged to /);
});

test('#956: a PDF is not measured', async () => {
  const p = await openPanel({ url: PDF_PAGE, respond: pdfSite(), picture: { width: 100, height: 100 } });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.strictEqual(p.decoded.length, 0);
  assert.ok(!('smallPreview' in (await photoData(p)).media));
  assert.doesNotMatch(p.result() + p.capJson(p.written[0]).notes, /small preview/);
});

test('#956: a small file she drops in is called a small preview too', async () => {
  const p = await openPhoto(PHOTO_OPEN, { picture: { width: 312, height: 200 } });
  dropFile(p, 'downloaded.jpg');
  await p.capture();
  assert.strictEqual((await photoData(p)).media.smallPreview, true);
  assert.match(p.result(), /This is a small preview \(312 by 200 pixels\), not the full picture\./);
});

// An undated photo, from the page to the inbox: the panel sends no date, and
// ingestion must not take one from the page - "Thomas Hartley 1840–1910" is
// a linked relative's life, not the photo's day (Codex PRRT_kwDOS6vm6c61wZYE).
test('round 3 (Codex PRRT_kwDOS6vm6c61wZYE): an undated shared photo reaches the inbox undated',
  { skip: PYTHON ? false : 'no Python 3 on this computer to run tools/capture.py' }, async () => {
    const undated = (h) => h.replace(/about 1925/g, 'on the porch')
      .replace('<div class="detail-row"><div><span>Date</span></div><div>abt 1925</div></div>', '');
    const p = await openPhoto(PHOTO_OPEN, { edit: undated });
    await p.capture();
    const b = p.written[0];
    assert.ok(!('source_date' in b.captureJson), 'the panel sent a date: ' + b.captureJson.source_date);
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'fha-undated-'));
    try {
      const dir = path.join(tmp, 'staging', b.bundleName);
      fs.mkdirSync(dir, { recursive: true });
      fs.writeFileSync(path.join(dir, 'page.html'), b.pageHtml);
      for (const a of b.assets) {
        const buf = a.filename === PHOTO_FILE ? Buffer.from(await a.blob.text(), 'base64')
          : Buffer.from(await a.blob.arrayBuffer());
        fs.writeFileSync(path.join(dir, a.filename), buf);
      }
      fs.writeFileSync(path.join(dir, 'capture.json'), JSON.stringify(b.captureJson, null, 2));
      fs.mkdirSync(path.join(tmp, 'archive'));
      fs.writeFileSync(path.join(tmp, 'archive', 'fha.yaml'), 'roots:\n  photos: photos\n  documents: documents\n');
      const code = 'import sys, io, contextlib, json; from pathlib import Path; sys.path.insert(0, sys.argv[1]); ' +
        'import capture; from _lib import load_fha_yaml, read_record; a = Path(sys.argv[2]); ' +
        'out = io.StringIO()\nwith contextlib.redirect_stdout(out):\n  capture.run_ingest(a, load_fha_yaml(a, strict=True), staging_dir=sys.argv[3])\n' +
        'm = read_record(next((a / "inbox").rglob("notes.md")))["meta"]; print(json.dumps({k: str(v) for k, v in m.items()}))';
      const r = spawnSync(PYTHON[0], PYTHON.slice(1).concat(['-c', code, path.join(REPO, 'tools'),
        path.join(tmp, 'archive'), path.join(tmp, 'staging')]), { encoding: 'utf8' });
      assert.strictEqual(r.status, 0, r.stderr);
      const meta = JSON.parse(r.stdout.trim().split('\n').pop());
      assert.strictEqual(meta.source_type, 'photo');
      assert.ok(!('source_date' in meta), 'filed with a date: ' + meta.source_date);
      assert.doesNotMatch(meta.citation, /1840|1910|2015/);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

// The invariant, end to end (PR #258 round 4): no other member's username
// reaches the archive. A shared photo whose page lists "Saved by 2 members"
// the awkward ways - sibling rows, a two-line row, a "Jr.", a long name -
// is staged by the panel, ingested and filed with the archive's own tools,
// and the whole archive is searched. The family's words stay: a caption, and
// a sentence that happens to begin "Saved by".
test('round 4: from the page to the archive, no member who saved the photo is named anywhere in it',
  { skip: PYTHON ? false : 'no Python 3 on this computer to run tools/capture.py and tools/process.py' }, async () => {
    const MEMBERS = ['cousin_member_one', 'Cousin Member Two Jr.', 'Joined Ancestry in 2015',
      'cousin member with a very long display name that goes on past sixty characters'];
    const edit = (h) => h
      .replace('<p>The dog is Shep. <button type="button">Show more</button></p>',
        '<p>The dog is Shep. <button type="button">Show more</button></p>' +
        '<p>Saved by Aunt Ethel from the 1938 farmhouse fire.</p><p>Hartley farm, 1925</p>')
      .replace(/<section>\s*<h3>Saved by<\/h3>[\s\S]*?<\/section>/,
        '<section><h3>Saved by 2 members</h3><div>cousin_member_one</div>' +
        '<div>Cousin Member Two Jr.<br>Joined Ancestry in 2015</div>' +
        '<div>cousin member with a very long display name that goes on past sixty characters</div></section>');
    assert.ok(edit(fs.readFileSync(path.join(SAMPLES, 'ancestry-media-photo.html'), 'utf8')).includes('Saved by 2 members'));
    const p = await openPhoto(PHOTO_OPEN, { edit });
    await p.capture();
    const b = p.written[0];
    assert.ok(b, p.result());
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'fha-members-'));
    try {
      const dir = path.join(tmp, 'staging', b.bundleName);
      fs.mkdirSync(dir, { recursive: true });
      fs.writeFileSync(path.join(dir, 'page.html'), b.pageHtml);
      for (const a of b.assets) {
        const buf = a.filename === PHOTO_FILE ? Buffer.from(await a.blob.text(), 'base64')
          : Buffer.from(await a.blob.arrayBuffer());
        fs.writeFileSync(path.join(dir, a.filename), buf);
      }
      fs.writeFileSync(path.join(dir, 'capture.json'), JSON.stringify(b.captureJson, null, 2));
      const archive = path.join(tmp, 'archive');
      fs.mkdirSync(archive);
      fs.writeFileSync(path.join(archive, 'fha.yaml'), 'roots:\n  photos: photos\n  documents: documents\n');
      const code = [
        'import sys, io, json, contextlib',
        'from pathlib import Path',
        'from unittest import mock',
        'sys.path.insert(0, sys.argv[1])',
        'import capture, process',
        'from _lib import load_fha_yaml',
        'a = Path(sys.argv[2]); cfg = load_fha_yaml(a, strict=True)',
        'out = io.StringIO()',
        'with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):',
        '    capture.run_ingest(a, cfg, staging_dir=sys.argv[3])',
        '    folder = next(p for p in (a / "inbox").iterdir() if p.is_dir())',
        '    with mock.patch.object(process, "_run_exiftool_embed_source", return_value=None), \\',
        '            mock.patch.object(process, "_run_exiftool_read_keywords", return_value=[]), \\',
        '            mock.patch.object(process, "_run_exiftool_remove_source", return_value=None):',
        '        rc = process.process_bundle(a, cfg, folder, source_date=None, dry_run=False)',
        'files = {str(p.relative_to(a)): p.read_bytes().decode("utf-8", "replace") for p in a.rglob("*") if p.is_file()}',
        'rec = next(t for n, t in files.items() if n.startswith("sources"))',
        'print(json.dumps({"rc": rc, "files": files, "record": rec}))',
      ].join('\n');
      const r = spawnSync(PYTHON[0], PYTHON.slice(1).concat(['-c', code, path.join(REPO, 'tools'), archive,
        path.join(tmp, 'staging')]), { encoding: 'utf8' });
      assert.strictEqual(r.status, 0, r.stderr);
      const got = JSON.parse(r.stdout.trim().split('\n').pop());
      assert.strictEqual(got.rc, 0);
      for (const [name, text] of Object.entries(got.files)) {
        for (const m of MEMBERS) assert.ok(!text.includes(m), name + ' names a member: ' + m);
        assert.ok(!/Saved by 2 members/.test(text), name);
      }
      assert.ok(Object.keys(got.files).some((n) => /^photos[\\/]_from-archive[\\/]ancestry-.*-photo\.jpg$/.test(n)), 'the photo is filed');
      assert.match(got.record, /Saved by Aunt Ethel from the 1938 farmhouse fire\./);
      assert.match(got.record, /Hartley farm, 1925/);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

test('round 5 (Codex PRRT_kwDOS6vm6c61yqx6): with an empty description, who added the photo is only in photo-data.json', async () => {
  const edit = (h) => h
    .replace('<p class="attribution">Originally added by <a href="/profile/x">hartley_family_tree</a> on 3 Mar 2015</p>', '')
    .replace(/<section>\s*<h3>Description<\/h3>[\s\S]*?<\/section>/,
      '<section><h3>Description</h3></section><p>Originally added by <a href="/profile/z">cousin_member_three</a> on 3 Mar 2015</p>');
  assert.ok(edit(fs.readFileSync(path.join(SAMPLES, 'ancestry-media-photo.html'), 'utf8')).includes('cousin_member_three'));
  const p = await openPhoto(PHOTO_OPEN, { edit });
  await p.capture();
  const b = p.written[0];
  const cap = p.capJson(b);
  assert.ok(!JSON.stringify(cap).includes('cousin_member_three'), cap.notes);
  assert.doesNotMatch(cap.notes, /Description on Ancestry/);
  const data = JSON.parse(await b.assets.find((a) => a.filename === 'photo-data.json').blob.text());
  assert.strictEqual(data.details.originallyAddedBy, 'cousin_member_three on 3 Mar 2015');
  assert.ok(!('description' in data.details));
});

// ── a shared item whose file is a PDF (issue #901) ───────────────────────────
// tests/fixtures/capture-samples/ancestry-media-pdf.html: a scanned will the
// viewer draws on a <canvas>. The content script answers as content.js does:
// the item is read with the page's own requests, and its file is the PDF.

const PDF_ID = 'd0c5d0c5-1234-4abc-8def-0123456789ab';
const PDF_PAGE = 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + PDF_ID;
const PDF_STREAM = 'https://www.ancestry.com/api/media/retrieval/v2/stream/namespaces/4242/media/' + PDF_ID +
  '.pdf?client=trees-mediaservice&filename=will-page-1.pdf';
const PDF_BYTES = Buffer.from('%PDF-1.4\n% fictional will of Thomas Hartley\n%%EOF\n', 'latin1');
const PDF_FILE = 'ancestry-' + PDF_ID + '-photo.pdf';

function pdfSite({ file } = {}) {
  const html = fs.readFileSync(path.join(SAMPLES, 'ancestry-media-pdf.html'), 'utf8');
  return (msg, tab) => {
    const doc = parse(html);
    const read = () => {
      const info = anc.ancMediaFrom(doc, tab.url, { title: doc.title, origin: 'https://www.ancestry.com',
        resources: [PDF_STREAM] });
      if (info.ok) info.hints = anc.ancMediaHints(info.details, info.media.pdf);
      return info;
    };
    switch (msg.action) {
      case 'prefill': {
        const info = read();
        return { ok: true, prefill: { url: tab.url, title: info.media.title, sourceDate: info.hints.sourceDate || '',
          people: (info.details.linkedTo || []).slice(), repository: 'ancestry.com', recipeHint: 'ancestry',
          sourceType: info.hints.sourceType || 'photo', ancestryPhoto: true, ancestryMediaId: PDF_ID,
          ancestryPhotoShown: Object.keys(info.details), ancestryRecord: false } };
      }
      case 'ancestryPhotoInfo': return read();
      case 'ancestryPhoto':
        return file || { ok: true, base64: PDF_BYTES.toString('base64'), ext: 'pdf', contentType: 'application/pdf',
          pdf: true, imageUrl: PDF_STREAM };
      case 'pagehtml': return { ok: true, html };
      default: return { ok: false, error: 'unexpected ' + msg.action };
    }
  };
}

test('#901: a shared PDF is captured as a document, its file the PDF, and capture.json says so', async () => {
  const p = await openPanel({ url: PDF_PAGE + '?hid=h1', respond: pdfSite() });
  assert.strictEqual(p.$('f-type').value, 'other', 'a PDF starts as a document, whatever its category');
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const b = p.written[0];
  assert.deepStrictEqual(p.files(b), [PDF_FILE, 'photo-data.json']);
  const cap = p.capJson(b);
  assert.strictEqual(cap.url, PDF_PAGE);
  assert.strictEqual(cap.title, 'Will of Thomas Hartley');
  assert.strictEqual(cap.source_type, 'other');
  assert.strictEqual(cap.source_date, '1958-02-04');
  // A document's file is its record, for her documents: never the photo library.
  assert.deepStrictEqual(cap.assets, [
    { file: PDF_FILE, role: 'record', mode: 'ancestry-media-pdf', is_primary: true },
    { file: 'photo-data.json', role: 'site-data', mode: 'ancestry-media-data' },
  ]);
  const pdf = b.assets.find((a) => a.filename === PDF_FILE);
  assert.strictEqual(await pdf.blob.text(), PDF_BYTES.toString('base64'));
  assert.strictEqual(pdf.blob.type, 'application/pdf');
  const data = JSON.parse(await b.assets.find((a) => a.filename === 'photo-data.json').blob.text());
  assert.strictEqual(data.media.imageUrl, PDF_STREAM);
  assert.strictEqual(data.media.pdf, true);
  assert.match(data.note, /"pdf" is true when the item's file is a PDF/);
});

test('#901: a document whose file cannot be found stages nothing and says how to add it by hand', async () => {
  const p = await openPanel({ url: PDF_PAGE, respond: pdfSite({ file: { ok: false, document: true,
    error: 'this item is a document (a PDF Ancestry draws page by page), and its file could not be found on the ' +
      'page, so it was not fetched' } }) });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /^Could not capture: the item could not be fetched from Ancestry: this item is a document/);
  assert.match(p.result(), /Nothing was saved\. Use Ancestry’s Download button on the viewer to save the file, then drop it into the panel and press Capture this record$/);
  assert.doesNotMatch(p.result(), /right-click|wait until/);
});
