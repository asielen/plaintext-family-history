// Sync guards for the companion's documented keep-in-sync pairs.
//
// content.js is an injected classic script that cannot import, so it carries
// COPIES of logic whose canonical, tested home is src/lib/ - and the browser
// capture-json.js has a pure CommonJS twin the node tests exercise. Until now
// those pairs were held together by comments alone ("keep in sync"); these
// tests make a drift a failing build instead of a hope.
//
//   node --test browser-companion/tests/test-sync.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const readSrc = (rel) =>
  fs.readFileSync(path.join(__dirname, '..', 'src', rel), 'utf8');

const pure = require('../src/lib/capture-json-pure.js');
const iiif = require('../src/lib/iiif.js');
const harvest = require('../src/lib/people-harvest.js');
const readiness = require('../src/lib/capture-readiness.js');
const srcset = require('../src/lib/srcset.js');

// ── capture-json.js ↔ capture-json-pure.js (functional equivalence) ──────────
// The browser file is an IIFE that attaches to window.FHA; run it against a
// stub window and drive both implementations through the same battery.

function loadBrowserCaptureJson() {
  const w = {};
  new Function('window', readSrc('lib/capture-json.js'))(w);
  return w.FHA.captureJson;
}

test('capture-json.js behaves identically to its pure twin', () => {
  const b = loadBrowserCaptureJson();
  assert.strictEqual(b.SCHEMA, pure.CAPTURE_JSON_SCHEMA);
  assert.strictEqual(b.DEFAULT_FOLDER, pure.DEFAULT_FOLDER);

  const when = new Date(2026, 0, 2, 3, 4, 5, 6);
  assert.strictEqual(b.timestamp(when), pure.timestamp(when));
  assert.strictEqual(b.accessedDate(when), pure.accessedDate(when));

  for (const s of ['1880 Census - Thomas!', '', null, '  A  B  ', 'Émile Zola']) {
    assert.strictEqual(b.slugify(s), pure.slugify(s), 'slugify(' + s + ')');
    // The bundle name now carries a per-capture random token, so the twins are
    // compared with the token injected - the same way the clock is injected.
    assert.strictEqual(b.bundleName(s, when, 'tok123'), pure.bundleName(s, when, 'tok123'));
    // ...and each twin, left to itself, really does draw a fresh one.
    assert.notStrictEqual(b.bundleName(s, when), b.bundleName(s, when));
    assert.notStrictEqual(pure.bundleName(s, when), pure.bundleName(s, when));
  }
  for (let i = 0; i < 50; i++) {
    assert.match(b.randomToken(), /^[0-9abcdefghjkmnpqrstvwxyz]{6}$/);
    assert.match(pure.randomToken(), /^[0-9abcdefghjkmnpqrstvwxyz]{6}$/);
  }

  const dirs = [
    '', null, '/Users/me/Downloads/fha-inbox',
    'C:\\Users\\me\\OneDrive\\Downloads\\fha-inbox', '/home/me/my "downloads"',
  ];
  for (const f of ['fha-inbox', 'my captures', '../x', 'a\\b', '/abs/', '', null]) {
    assert.strictEqual(b.sanitizeFolder(f), pure.sanitizeFolder(f),
      'sanitizeFolder(' + f + ')');
    for (const d of dirs) {
      assert.strictEqual(b.ingestCommand(d), pure.ingestCommand(d),
        'ingestCommand(' + d + ')');
      assert.strictEqual(b.ingestHint(f, d), pure.ingestHint(f, d),
        'ingestHint(' + f + ', ' + d + ')');
    }
  }
  for (const p of ['/Users/me/Downloads/fha-inbox/c-1/page.html',
                   'C:\\dl\\fha-inbox\\c-1\\page.html', 'page.html', '', null]) {
    assert.deepStrictEqual(b.stagedPaths(p), pure.stagedPaths(p),
      'stagedPaths(' + p + ')');
  }

  const fields = {
    url: 'https://example.com/r/1',
    title: 'T',
    accessed: '2026-07-27',
    sourceDate: '1880',
    sourceType: 'census',
    repository: '  Ancestry.com  ',
    citation: '  The Gazette, March 3, 1931, Page 5.  ',
    sourceClass: 'derivative',
    people: [' Thomas ', '', null, 'Margaret'],
    notes: 'a note',
    recipeHint: 'ancestry',
    assets: [
      { file: 'record.jpg', role: 'record', mode: 'fetch', provisional: false, primary: true },
      { file: 'page-snapshot.html', role: 'webpage', mode: 'singlefile', provisional: true },
      { file: '', role: 'record' },
      null,
    ],
  };
  assert.deepStrictEqual(b.build(fields), pure.build(fields));
  assert.strictEqual(pure.build(fields).citation, 'The Gazette, March 3, 1931, Page 5.');
  // the main file (a memorial's gravestone) is marked; no other is
  assert.deepStrictEqual(pure.build(fields).assets.map((a) => !!a.is_primary), [true, false]);
  assert.ok(!('citation' in pure.build({ url: 'u', citation: '   ' })));
  assert.strictEqual(pure.build(fields).source_class, 'derivative');
  for (const bad of ['', 'Derivative', 'index', null, 3]) {
    assert.ok(!('source_class' in pure.build({ url: 'u', sourceClass: bad })), String(bad));
    assert.deepStrictEqual(b.build({ url: 'u', sourceClass: bad }), pure.build({ url: 'u', sourceClass: bad }));
  }
  assert.deepStrictEqual(
    b.build({ url: 'u', assets: [] }),
    pure.build({ url: 'u', assets: [] })
  );
});

// ── content.js copies ↔ lib canonical modules (literal extraction) ───────────
// Pull each duplicated literal out of content.js's source text and evaluate it
// in isolation (the file itself cannot be require()d - it registers a
// chrome.runtime listener at load). A marker that stops matching means the
// copy moved or was renamed: point the extractor at the new shape rather than
// deleting the guard.

const content = readSrc('content.js');

function extractBlock(startRe, endStr) {
  const m = startRe.exec(content);
  assert.ok(m, 'marker not found in content.js: ' + startRe);
  const from = m.index + m[0].length;
  const to = content.indexOf(endStr, from);
  assert.ok(to > from, 'end marker not found for: ' + startRe);
  return content.slice(from, to);
}

test('content.js EMPTY_DETAIL_PHRASES matches lib/capture-readiness.js', () => {
  const inner = extractBlock(/const EMPTY_DETAIL_PHRASES = \[/, '];');
  const copy = new Function('return [' + inner + ']')();
  assert.deepStrictEqual(copy, readiness.EMPTY_DETAIL_PHRASES);
});

test('content.js NON_PERSON_TYPES matches lib/people-harvest.js', () => {
  const inner = extractBlock(/const NON_PERSON_TYPES = new Set\(\[/, ']);');
  const copy = new Function('return [' + inner + ']')();
  assert.deepStrictEqual(
    [...copy].sort(),
    [...harvest.NON_PERSON_TYPES].sort()
  );
});

test('content.js IIIF_IMAGE_RE matches lib/iiif.js', () => {
  const inner = extractBlock(/const IIIF_IMAGE_RE = new RegExp\(/, '\n  );');
  const copy = new Function('return new RegExp(' + inner + ')')();
  assert.strictEqual(copy.source, iiif.IIIF_IMAGE_RE.source);
  assert.strictEqual(copy.flags, iiif.IIIF_IMAGE_RE.flags);
});

test('content.js srcset parser matches lib/srcset.js', () => {
  // Not a literal comparison but a behavioural one: the copy is a block of
  // function declarations between explicit sync markers, so it can be evaluated
  // on its own and driven through the same battery as the canonical module. A
  // drift in either direction fails here rather than in a saved snapshot months
  // later, which is the only place it would otherwise show up.
  const block = extractBlock(/\/\/ FHA-SYNC-BEGIN srcset\n/, '// FHA-SYNC-END srcset');
  const copy = new Function(
    block + '\nreturn { parseSrcset, serializeSrcset, rewriteSrcset, srcsetUrls };'
  )();

  const battery = [
    'small.png 1x, large.png 2x',
    'photo.jpg',
    'data:image/svg+xml;utf8,%3Csvg%20viewBox%3D%220,0,10,10%22%3E 1x, real.png 2x',
    'data:image/gif;base64,R0lGODlhAQABAAAAACw= 1x',
    'https://cdn.example.org/c_fill,w_600/scan.jpg 600w, https://cdn.example.org/c_fill,w_1200/scan.jpg 1200w',
    'a.png,b.png 2x',
    'a.png, b.png 2x',
    'a.png 100w (min-width:10px,max-width:20px), b.png',
    '\n  a.png   1x ,\t\n b.png\t2x\n',
    '',
    ' , , ',
    null,
  ];
  for (const value of battery) {
    assert.deepStrictEqual(copy.parseSrcset(value), srcset.parseSrcset(value),
      'parseSrcset(' + JSON.stringify(value) + ')');
    assert.deepStrictEqual(copy.srcsetUrls(value), srcset.srcsetUrls(value),
      'srcsetUrls(' + JSON.stringify(value) + ')');
    const abs = (u) => (u.startsWith('data:') ? null : 'https://site.test/' + u);
    assert.strictEqual(copy.rewriteSrcset(value, abs),
      srcset.rewriteSrcset(value, abs),
      'rewriteSrcset(' + JSON.stringify(value) + ')');
  }
  assert.strictEqual(
    copy.serializeSrcset([{ url: 'a.png', descriptor: '1x' }, { url: '', descriptor: '' }]),
    srcset.serializeSrcset([{ url: 'a.png', descriptor: '1x' }, { url: '', descriptor: '' }])
  );
});

test('content.js rewrites to the same IIIF full-image candidates as the lib', () => {
  // The candidate suffixes are two string literals; their presence pins the
  // content.js copy of iiifFullImageCandidates to the lib's outputs.
  assert.ok(content.includes("'/full/full/0/default.jpg'"));
  assert.ok(content.includes("'/full/max/0/default.jpg'"));
  const seed = 'https://tile.example.org/iiif/id123/full/pct:25/0/default.jpg';
  assert.deepStrictEqual(iiif.iiifFullImageCandidates(seed), [
    'https://tile.example.org/iiif/id123/full/full/0/default.jpg',
    'https://tile.example.org/iiif/id123/full/max/0/default.jpg',
  ]);
});

test('content.js Newspapers.com parsers are a verbatim copy of lib/newspapers-page-data.js', () => {
  // The whole block between the sync markers, compared as text (content.js
  // indents it two spaces inside its IIFE). A literal match is stronger than a
  // behavioural battery here: test-newspapers.js already drives the lib, so an
  // identical copy is proven by construction.
  const lib = fs.readFileSync(
    path.join(__dirname, '..', 'src', 'lib', 'newspapers-page-data.js'), 'utf8');
  const begin = '// FHA-SYNC-BEGIN newspapers\n';
  const end = '// FHA-SYNC-END newspapers';
  const canon = lib.slice(lib.indexOf(begin) + begin.length, lib.indexOf(end));
  assert.ok(canon.length > 1000, 'lib sync markers not found');
  const copy = extractBlock(/\/\/ FHA-SYNC-BEGIN newspapers\n/, '  ' + end)
    .split('\n').map((l) => l.replace(/^ {2}/, '')).join('\n');
  assert.strictEqual(copy, canon);
});

test('content.js takes a login out of addresses by a verbatim copy of lib/login-values.js', () => {
  const lib = fs.readFileSync(path.join(__dirname, '..', 'src', 'lib', 'login-values.js'), 'utf8');
  const begin = '// FHA-SYNC-BEGIN login-values\n';
  const end = '// FHA-SYNC-END login-values';
  const canon = lib.slice(lib.indexOf(begin) + begin.length, lib.indexOf(end));
  assert.ok(canon.includes('function stripLoginValues'), 'lib sync markers not found');
  const copy = extractBlock(/\/\/ FHA-SYNC-BEGIN login-values\n/, '  ' + end)
    .split('\n').map((l) => l.replace(/^ {2}/, '')).join('\n');
  assert.strictEqual(copy, canon);
});

test('content.js FamilySearch readers are a verbatim copy of lib/familysearch-record.js', () => {
  // Including the login rule (fsAuthHeaders): a drift there is the one that
  // would send a researcher's session where it must not go.
  const lib = fs.readFileSync(
    path.join(__dirname, '..', 'src', 'lib', 'familysearch-record.js'), 'utf8');
  const begin = '// FHA-SYNC-BEGIN familysearch\n';
  const end = '// FHA-SYNC-END familysearch';
  const canon = lib.slice(lib.indexOf(begin) + begin.length, lib.indexOf(end));
  assert.ok(canon.length > 1000 && canon.includes('function fsAuthHeaders'), 'lib sync markers not found');
  const copy = extractBlock(/\/\/ FHA-SYNC-BEGIN familysearch\n/, '  ' + end)
    .split('\n').map((l) => l.replace(/^ {2}/, '')).join('\n');
  assert.strictEqual(copy, canon);
});

test('content.js Ancestry record readers are a verbatim copy of lib/ancestry-record.js', () => {
  // Same literal comparison as the Newspapers.com block above; test-ancestry.js
  // drives the lib, so an identical copy is proven by construction.
  const lib = fs.readFileSync(
    path.join(__dirname, '..', 'src', 'lib', 'ancestry-record.js'), 'utf8');
  const begin = '// FHA-SYNC-BEGIN ancestry\n';
  const end = '// FHA-SYNC-END ancestry';
  const canon = lib.slice(lib.indexOf(begin) + begin.length, lib.indexOf(end));
  assert.ok(canon.length > 1000, 'lib sync markers not found');
  // The shared-photo readers too - the "Saved by" rule above all, whose drift
  // would let other members' names into a photo's notes, and the Details-box
  // scoping, whose drift would date a photo from a relative's card (PR #258).
  for (const name of ['function ancMediaDetails', 'function ancMediaDetailsBoxes', 'const ANC_MEDIA_SAVED_HEADING_RE',
    'function ancMediaImageUrl', 'function ancParseMediaPage',
    // ...and a shared PDF's file, from the page's own requests (#901).
    'function ancMediaPdfUrl', 'function ancMediaPdfFromInfo',
    // Ancestry's own Details panel, and what in it is never read (#261).
    'function ancMediaPanelDetails', 'const ANC_MEDIA_PANEL_NEVER', 'const ANC_MEDIA_PANEL_FIELDS',
    // ...and which items it files as documents, not photos.
    'function ancMediaKind',
    // ...and the check that the panel describes the item in the address.
    'function ancMediaPanelIsFor']) {
    assert.ok(canon.includes(name), name + ' is outside the synced block');
  }
  const copy = extractBlock(/\/\/ FHA-SYNC-BEGIN ancestry\n/, '  ' + end)
    .split('\n').map((l) => l.replace(/^ {2}/, '')).join('\n');
  assert.strictEqual(copy, canon);
});

test('content.js Find a Grave readers are a verbatim copy of lib/findagrave-record.js', () => {
  // Including the photo-host rule (fagPhotoUrlOk) and the cookie-free
  // gallery walk (fagGallery): a drift there is the one that would fetch
  // from a host it must not.
  const lib = fs.readFileSync(
    path.join(__dirname, '..', 'src', 'lib', 'findagrave-record.js'), 'utf8');
  const begin = '// FHA-SYNC-BEGIN findagrave\n';
  const end = '// FHA-SYNC-END findagrave';
  const canon = lib.slice(lib.indexOf(begin) + begin.length, lib.indexOf(end));
  assert.ok(canon.length > 1000 && canon.includes('function fagPhotoUrlOk'), 'lib sync markers not found');
  const copy = extractBlock(/\/\/ FHA-SYNC-BEGIN findagrave\n/, '  ' + end)
    .split('\n').map((l) => l.replace(/^ {2}/, '')).join('\n');
  assert.strictEqual(copy, canon);
});

test('content.js West Virginia Archives readers are a verbatim copy of lib/wvculture-record.js', () => {
  // The image-host rule (wvImageUrl) decides what is fetched: a drift there
  // could send the tab's reader to a host it must not.
  const lib = fs.readFileSync(
    path.join(__dirname, '..', 'src', 'lib', 'wvculture-record.js'), 'utf8');
  const begin = '// FHA-SYNC-BEGIN wvculture\n';
  const end = '// FHA-SYNC-END wvculture';
  const canon = lib.slice(lib.indexOf(begin) + begin.length, lib.indexOf(end));
  assert.ok(canon.length > 500 && canon.includes('function wvImageUrl'), 'lib sync markers not found');
  const copy = extractBlock(/\/\/ FHA-SYNC-BEGIN wvculture\n/, '  ' + end)
    .split('\n').map((l) => l.replace(/^ {2}/, '')).join('\n');
  assert.strictEqual(copy, canon);
});

test('content.js Internet Archive page reader is a verbatim copy of lib/archiveorg-record.js', () => {
  const lib = fs.readFileSync(
    path.join(__dirname, '..', 'src', 'lib', 'archiveorg-record.js'), 'utf8');
  const begin = '// FHA-SYNC-BEGIN archiveorg\n';
  const end = '// FHA-SYNC-END archiveorg';
  const canon = lib.slice(lib.indexOf(begin) + begin.length, lib.indexOf(end));
  assert.ok(canon.length > 1000 && canon.includes('function iaParsePage'), 'lib sync markers not found');
  const copy = extractBlock(/\/\/ FHA-SYNC-BEGIN archiveorg\n/, '  ' + end)
    .split('\n').map((l) => l.replace(/^ {2}/, '')).join('\n');
  assert.strictEqual(copy, canon);
});

test('content.js WikiTree readers are a verbatim copy of lib/wikitree-record.js', () => {
  // The file rule (wtOriginalUrlOk) and the no-login API request decide what
  // is fetched: a drift there could send the tab's reader somewhere it must not.
  const lib = fs.readFileSync(
    path.join(__dirname, '..', 'src', 'lib', 'wikitree-record.js'), 'utf8');
  const begin = '// FHA-SYNC-BEGIN wikitree\n';
  const end = '// FHA-SYNC-END wikitree';
  const canon = lib.slice(lib.indexOf(begin) + begin.length, lib.indexOf(end));
  assert.ok(canon.length > 500 && canon.includes('function wtOriginalUrlOk'), 'lib sync markers not found');
  const copy = extractBlock(/\/\/ FHA-SYNC-BEGIN wikitree\n/, '  ' + end)
    .split('\n').map((l) => l.replace(/^ {2}/, '')).join('\n');
  assert.strictEqual(copy, canon);
});

test('lib/findagrave.js (the panel) takes photos only from the hosts lib/findagrave-record.js allows', () => {
  // The panel downloads the photos; the page lists them. One rule, two
  // copies (the panel is a classic script), so drive both through one battery.
  const fagRecord = require('../src/lib/findagrave-record.js');
  const w = {};
  new Function('window', readSrc('lib/findagrave.js'))(w);
  const panel = w.FHA.findagrave;
  assert.strictEqual(panel.PHOTO_HOST, fagRecord.FAG_PHOTO_HOST);
  for (const u of [
    'https://images.findagrave.com/photos/2020/45/900000001_aaaa1111.jpeg',
    'https://IMAGES.FINDAGRAVE.COM/photos/x.jpg',
    'http://images.findagrave.com/photos/x.jpg',
    'https://images.findagrave.com.evil.example/photos/x.jpg',
    'https://evil.example/photos/x.jpg?images.findagrave.com',
    'https://www.findagrave.com/photos/x.jpg',
    'https://images.findagrave.com/photos250/photos/x.jpg',
    'https://a:b@images.findagrave.com/photos/x.jpg',
    'https://images.findagrave.com:8443/photos/x.jpg',
    'data:image/png;base64,AAAA', 'javascript:alert(1)', '/photos/x.jpg', '', null, undefined,
  ]) {
    assert.strictEqual(panel.photoUrlOk(u), fagRecord.fagPhotoUrlOk(u), String(u));
  }
});

test('lib/wvculture.js (the panel) downloads only the images lib/wvculture-record.js reads off the page', () => {
  // The page says which image it shows; the panel downloads it (the image host
  // refuses a fetch made from the page). One rule, two copies: one battery.
  const wvRecord = require('../src/lib/wvculture-record.js');
  const w = {};
  new Function('window', readSrc('lib/wvculture.js'))(w);
  const panel = w.FHA.wvculture;
  for (const u of [
    'https://images.wvculture.org/1984148/0002530.gif',
    'http://images.wvculture.org/1984148/0002530.gif',
    'https://IMAGES.WVCULTURE.ORG/12345/00042.JPG',
    'https://images.wvculture.org/12345/00042.jpeg',
    'https://images.wvculture.org/vrr/1984148/0002530.gif',
    'https://images.wvculture.org/1984148/0002530.png',
    'https://images.wvculture.org.evil.example/1/2.gif',
    'https://evil.example/1984148/0002530.gif',
    'https://a:b@images.wvculture.org/1/2.gif',
    'https://images.wvculture.org:8443/1/2.gif',
    'ftp://images.wvculture.org/1/2.gif', 'data:image/gif;base64,AAAA', '/1/2.gif', '',
  ]) {
    const read = wvRecord.wvImageUrl([u]);
    if (read) assert.ok(panel.imageUrlOk(read), 'the panel refuses what the page reads: ' + u);
    if (/^https:/i.test(u)) assert.strictEqual(panel.imageUrlOk(u), read !== null, u);
  }
  assert.strictEqual(panel.imageUrlOk('http://images.wvculture.org/1/2.gif'), false, 'https only');
});

test('lib/wvculture.js (the panel) follows a FamilySearch badge only to the pages lib/wvculture-record.js names', () => {
  // The content script turns the badge's address into a page (wvPartnerPage);
  // the panel fetches it. One rule, two copies: one battery. And the picture
  // the panel reads off the page is the one the page reader would read.
  const wvRecord = require('../src/lib/wvculture-record.js');
  const miniDom = require('./mini-dom.js');
  const w = {};
  new Function('window', readSrc('lib/wvculture.js'))(w);
  const panel = w.FHA.wvculture;
  for (const u of [
    'https://archive.wvculture.org/vrr/va_view2.aspx?FilmNumber=1984148&ImageNumber=2530',
    'http://archive.wvculture.org/vrr/va_view2.aspx?FilmNumber=1984148&ImageNumber=2530',
    'https://ARCHIVE.WVCULTURE.ORG/VRR/VA_VIEW2.ASPX?filmnumber=1&imagenumber=2',
    'https://archive.wvculture.org:8443/vrr/va_view2.aspx?FilmNumber=1&ImageNumber=2',
    'https://a:b@archive.wvculture.org/vrr/va_view2.aspx?FilmNumber=1&ImageNumber=2',
    'https://archive.wvculture.org.evil.example/vrr/va_view2.aspx?FilmNumber=1&ImageNumber=2',
    'https://archive.wvculture.org/vrr/other.aspx?FilmNumber=1&ImageNumber=2',
    'https://images.wvculture.org/vrr/va_view2.aspx?FilmNumber=1&ImageNumber=2',
    'ftp://archive.wvculture.org/vrr/va_view2.aspx?FilmNumber=1&ImageNumber=2', '',
  ]) {
    const page = wvRecord.wvPartnerPage(u);
    if (page) assert.ok(panel.pageUrlOk(page.pageUrl), 'the panel refuses a page the reader names: ' + u);
    if (/^https:/i.test(u)) assert.strictEqual(panel.pageUrlOk(u), page !== null, u);
  }
  const parse = (html) => {
    const root = miniDom.parse(html);
    const imgs = [];
    const walk = (n) => (n.childNodes || []).forEach((c) => { if (c.tagName === 'IMG') imgs.push(c); if (c.nodeType === 1) walk(c); });
    walk(root);
    return { querySelectorAll: () => imgs };
  };
  const view = 'https://archive.wvculture.org/vrr/va_view2.aspx?FilmNumber=1984148&ImageNumber=2530';
  for (const name of ['wvculture-view.html', 'wvculture-view-live.html']) {
    const html = fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures', 'capture-samples', name), 'utf8');
    const srcs = parse(html).querySelectorAll('img').map((i) => new URL(i.getAttribute('src'), view).href);
    const read = wvRecord.wvImageUrl(srcs);
    assert.ok(read, name);
    assert.strictEqual(panel.viewPageImage(html, view, parse), read, name);
  }
  assert.strictEqual(panel.viewPageImage('<img src="https://evil.example/1/2.gif">', view, parse), null);
});

test('content.js batch-download readers are a verbatim copy of lib/batch-sources.js', () => {
  // Including the FamilySearch person reader, which sends the login: a drift
  // there would be the one that sends a researcher's session elsewhere.
  const lib = fs.readFileSync(
    path.join(__dirname, '..', 'src', 'lib', 'batch-sources.js'), 'utf8');
  const begin = '// FHA-SYNC-BEGIN batch-sources\n';
  const end = '// FHA-SYNC-END batch-sources';
  const canon = lib.slice(lib.indexOf(begin) + begin.length, lib.indexOf(end));
  assert.ok(canon.length > 1000, 'lib sync markers not found');
  const copy = extractBlock(/\/\/ FHA-SYNC-BEGIN batch-sources\n/, '  ' + end)
    .split('\n').map((l) => l.replace(/^ {2}/, '')).join('\n');
  assert.strictEqual(copy, canon);
});
