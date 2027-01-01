// A saved page never keeps your sign-in. Some sites put a value tied to the
// login in the addresses of their pictures (`&session=…`, a signed address);
// this checks it is in no file of a bundle, and that ordinary addresses, which a
// citation needs, come through untouched.
//
//   node --test browser-companion/tests/test-login-values.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const { openPanel } = require('./panel-harness.js');
const { parse } = require('./mini-dom.js');
const { comments } = require('./familysearch-pages.js');
const { stripLoginValues } = require('../src/lib/login-values.js');

const X = 'HARTLEY-LOGIN-0001';
const SAMPLES = path.join(__dirname, '..', '..', 'tests', 'fixtures', 'capture-samples');
const sample = (n) => fs.readFileSync(path.join(SAMPLES, n), 'utf8');

test('a login value is taken out of an address, and the rest of the address stays', () => {
  for (const [from, to] of [
    ['a?ctx=1&session=' + X + '&_v=1', 'a?ctx=1&_v=1'],
    ['a?session=' + X + '&_v=1', 'a?_v=1'],
    ['a?session=' + X, 'a'],
    ['a?session=X&token=Y&id=7#p', 'a?id=7#p'],
    ['src="a?session=' + X + '&amp;_v=1"', 'src="a?_v=1"'],
    ['src="a?ctx=1&amp;session=' + X + '"', 'src="a?ctx=1"'],
    ['srcset="a?session=' + X + ' 1x, b?w=2&amp;session=' + X + ', c 3x"', 'srcset="a 1x, b?w=2, c 3x"'],
    ['style="background:url(&quot;a?w=1&amp;session=' + X + '&quot;)"', 'style="background:url(&quot;a?w=1&quot;)"'],
    ['url(a?session=' + X + ')', 'url(a)'],
    ['{"u":"https:\\/\\/s\\/a?w=1\\u0026session=' + X + '"}', '{"u":"https:\\/\\/s\\/a?w=1"}'],
    ['{"u":"a?access_token=ab\\/cd\\/ef&w=1"}', '{"u":"a?w=1"}'],
    ['go?to=https%3A%2F%2Fs%2Fa%3Fw%3D1%26session%3D' + X + '%26p%3D2&b=1', 'go?to=https%3A%2F%2Fs%2Fa%3Fw%3D1%26p%3D2&b=1'],
    ['a;jsessionid=' + X + '?id=1', 'a?id=1'],
    ['a#access_token=' + X + '&state=1', 'a#state=1'],
    ['a?SessionId=' + X + '&id_token=x&refresh_token=x&auth=abc&securityToken=x&AWSAccessKeyId=x', 'a'],
    ['p.jpg?X-Amz-Algorithm=A&X-Amz-Credential=k%2F1&X-Amz-Date=1&X-Amz-Security-Token=t%2Fa%3D&X-Amz-Signature=0f', 'p.jpg?X-Amz-Algorithm=A&X-Amz-Date=1'],
    ['p.jpg?X-Goog-Credential=k&X-Goog-Signature=0f&w=1', 'p.jpg?w=1'],
    ['p.jpg?sig=Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MA%3D%3D&w=1', 'p.jpg?w=1'],
    // An address inside another, not encoded or only partly.
    ['signin?returnUrl=https://x.org/a?session=' + X + '&amp;b=1', 'signin?returnUrl=https://x.org/a?b=1'],
    ['i?url=https://s3/x.jpg?X-Amz-Signature=0123456789abcdef0123&amp;w=1', 'i?url=https://s3/x.jpg?w=1'],
    ['a?to=b%3Fsession=' + X, 'a?to=b'],
    ['a?to=b%3Fid=7%26session=' + X + '&c=1', 'a?to=b%3Fid=7&c=1'],
    ['a?session_token=x&sessiontoken=x&access-token=x&sessid=x&CFTOKEN=x&w=1', 'a?w=1'],
    // Computed signatures: hex, Amazon's, CloudFront's (which uses - _ ~).
    ['p?signature=' + '9f86d081884c7d659a2feaa0c55ad015a3bf4f1b' + '&w=1', 'p?w=1'],
    ['p?Signature=abcdefghijklmnopqrstuvwxyzab%3D&w=1', 'p?w=1'],
    ['p?Signature=vjbyPxybdZaNmGa%2ByT272YEAiv4%3D&w=1', 'p?w=1'],
    ['p?Signature=nitfHRCrtziwO2HwPfWw~yYDhUF5EwRunQA-j19DzZrvDh6hQ73lDx~-ar3UocvvRQVw6EkC~GdpGQyyOSKQim-TxAnW7d8F5Kkai9HVx0FIu-5jcQb0UEmatEXAMPLE3ReXySpLSMj0yCd3ZAB4UcBCAqEijkytL6f3fVYNGQI6&w=1', 'p?w=1'],
    // Escaped twice (a page inside a page), or more.
    ['a?session=' + X + '&amp;amp;page=2', 'a?page=2'],
    ['a?page=2&amp;amp;session=' + X, 'a?page=2'],
    ['a?page=2&amp;amp;session=' + X + '&amp;amp;id=7', 'a?page=2&amp;amp;id=7'],
    ['a?page=2&amp;amp;amp;session=' + X + '&amp;amp;amp;id=7', 'a?page=2&amp;amp;amp;id=7'],
    ['a?page=2&amp;#38;session=' + X + '&amp;#38;id=7', 'a?page=2&amp;#38;id=7'],
    ['src=&amp;quot;a?w=1&amp;amp;session=' + X + '&amp;quot; id=&amp;quot;b&amp;quot;', 'src=&amp;quot;a?w=1&amp;quot; id=&amp;quot;b&amp;quot;'],
    ['{\\"u\\":\\"a?w=1\\\\u0026session=' + X + '\\\\u0026id=7\\"}', '{\\"u\\":\\"a?w=1\\\\u0026id=7\\"}'],
    ['go?to=a%253Fw%253D1%2526session%253D' + X + '%2526p%253D2&b=1', 'go?to=a%253Fw%253D1%2526p%253D2&b=1'],
    ['go?to=a%253Fsession%253D' + X + '%2526p%253D2', 'go?to=a%253Fp%253D2'],
    ['tile?id=5&iat=eyJhbGci.eyJzdWIi.c2ln&w=1', 'tile?id=5&w=1'],
  ]) assert.strictEqual(stripLoginValues(from), to, from);
});

test('an address a citation needs is left exactly as it is', () => {
  for (const s of [
    'https://www.ancestry.com/search/collections/7602/records/3303?tid=1&pid=2&ssrc=pt',
    'https://archive.wvculture.org/vrr/va_view2.aspx?FilmNumber=1&ImageNumber=2',
    'https://example.org/laws?session=1881&page=3', 'https://example.org/laws?session=1881-1882', 'https://example.org/a?auth=1&token=12',
    'https://example.org/find?signature=HO%20107%2F1234&sig=B-12', 'https://example.org/r?key=HRT1-REC1&sid=44&page_token=2&policy=open',
    'https://example.org/q?q=session&obsession=yes&mysession=abc', 'A letter: the session = long; token=none was said', '', 'a?b&c',
    // Shelf marks, however long: archive sites search by `signature=`.
    'a?signature=Landesarchiv+Berlin+Rep+100-12', 'a?signature=HO_107_1234_folio_12_page_4 cite HO_107_1234_folio_12_page_4',
    'a?signature=HStA_Marburg_Best_340_Nr_12a&sig=GLAK-229-Nr-104512-Bl-7', 'a?signature=12345678901234567890123', 'eyJust.a.word and eyJ.test.pass',
    'a?page=2&amp;amp;session=1881&amp;amp;id=7', 'go?to=a%253Fw%253D1%2526p%253D2', 'R&amp;amp;D a?x=1&amp;amp;y=2',
  ]) assert.strictEqual(stripLoginValues(s), s);
  assert.strictEqual(stripLoginValues(null), '');
});

test('the same login written elsewhere on the page goes too, but never a common word', () => {
  assert.strictEqual(stripLoginValues('<img src="a?session=' + X + '">{"login":"' + X + '"}'), '<img src="a">{"login":""}');
  assert.strictEqual(stripLoginValues('{"login":"' + X + '"}', X), '{"login":""}');
  assert.strictEqual(stripLoginValues('a?token=undefined undefined'), 'a undefined');
  assert.strictEqual(stripLoginValues('the TOKEN', 'TOKEN'), 'the TOKEN');
  const sig = '9f86d081884c7d659a2feaa0c55ad015a3bf4f1b';
  assert.strictEqual(stripLoginValues('a?sig=' + sig + ' cite ' + sig), 'a cite ' + sig, 'a signature is taken only from an address');
});

// A made-up signed pass of the shape Newspapers.com puts in its page data.
const PASS = 'eyJhbGciOiJIUzI1NiJ9.' + Buffer.from('{"p":987654,"u":7}').toString('base64url') + '.c2lnbmF0dXJl';

test('a signed pass goes wherever it is written, in an address or not', () => {
  for (const [from, to] of [
    ['<script>{"page_token":"' + PASS + '"}</script>', '<script>{"page_token":""}</script>'],
    ['<script>push([1,"{\\"iat\\":\\"' + PASS + '\\"}"])</script>', '<script>push([1,"{\\"iat\\":\\"\\"}"])</script>'],
    ['https://img.example.org/t/' + PASS + '/12.jpg', 'https://img.example.org/t//12.jpg'],
  ]) assert.strictEqual(stripLoginValues(from), to);
});

test('a page holding a megabyte of base64 is cleaned quickly, and a pass inside it still goes', () => {
  // Data that happens to hold the first letters of a pass every 270 or so.
  const block = ('eyJ' + 'QUJDREVGR0hJSktM'.repeat(17)).repeat(4000);
  assert.ok(block.length > 1e6);
  const t = process.hrtime.bigint();
  const out = stripLoginValues('{"data":"' + block + '","page_token":"' + PASS + '","more":"' + block + '/' + PASS + '"}');
  const ms = Number(process.hrtime.bigint() - t) / 1e6;
  assert.strictEqual(out, '{"data":"' + block + '","page_token":"","more":"' + block + '/"}');
  assert.ok(ms < 1000, 'took ' + Math.round(ms) + ' ms');
});

test('a saved Newspapers.com page keeps no page pass, and the capture can still read it from the open page', async () => {
  const flight = '1:{"user":{"id":7,"username":"MeMember"}}\n2:' + JSON.stringify({ clipping: { clipping_id: 123456, page_id: 987654,
    title: 'Obituary for Calvin Hartley', user_id: 7, rectangle: { x: 1, y: 2, width: 3, height: 4 }, page_width: 40, page_height: 50,
    page_token: PASS } });
  const html = '<html><head><title>x</title></head><body><script>self.__next_f.push([1,' + JSON.stringify(flight) + '])</script></body></html>';
  const ask = contentScript('https://www.newspapers.com/article/the-gazette-x/123456/', html);
  for (const action of ['pagehtml', 'singlefile']) {
    const r = await ask({ action });
    assert.ok(r.ok && r.html.includes('Obituary for Calvin Hartley'), action);
    assert.ok(!r.html.includes(PASS) && !r.html.includes('c2lnbmF0dXJl'), action);
  }
  const info = await ask({ action: 'newspapersInfo' });
  assert.ok(info.ok, info.error);
  assert.strictEqual(info.token, PASS);
});

const FIX = JSON.parse(sample('familysearch-gedcomx.json'));
const PAGES = {
  'a tree person': ['https://www.familysearch.org/en/tree/person/details/KWCB-X7M', 'familysearch-tree-person.html'],
  'a record': ['https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN1', 'familysearch.html'],
  'a film image': ['https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG1', 'familysearch-film-image.html'],
  'a person\'s Collaborate page': ['https://www.familysearch.org/en/tree/person/collaborate/KWCB-X7M', 'familysearch-collaborate.html'],
  'a person\'s Memories list': ['https://www.familysearch.org/en/tree/person/memories/KWCB-X7M', 'familysearch-memory-open.html'],
  'any other page': ['https://luna.example.org/detail/1', 'open-archive-luna.html'],
};

// The sample page with one picture's address in each of the ways a page writes it.
function withLogin(html) {
  const a = 'https://sg30p0.familysearch.org/service/records/storage/deepzoomcloud/dz/v1/3:1:HRT1-IMG1/image_files/12/0_0.jpg?ctx=A';
  const extra = '<img src="' + a + '&amp;session=' + X + '" srcset="' + a + '&amp;session=' + X + ' 2x"><div style="background:url(' + a +
    '&amp;session=' + X + ')"></div><script type="application/json">{"u":"' + a + '\\u0026session=' + X + '"}</script>' +
    // A page inside the page: its addresses are escaped twice.
    '<iframe srcdoc="<img src=&quot;' + a + '&amp;amp;session=' + X + '&amp;amp;page=2&quot;><img src=&quot;https://x.example.org/i?session=' + X + '&amp;amp;page=3&quot;>"></iframe>';
  return html.includes('</body>') ? html.replace('</body>', () => extra + '</body>') : html + extra;
}

// The whole content.js on the page, as Chrome runs it.
function contentScript(url, html) {
  const listeners = [];
  const tree = parse(html);
  comments(tree, [[{ day: '16 March 2019', author: 'colecousin', time: '2:05 PM', text: 'See the deed.' }]]);
  const document = { title: tree.title, cookie: 'fssessionid=' + X, doctype: null, body: { innerText: '', textContent: '' }, baseURI: url,
    documentElement: { cloneNode: () => ({ querySelector: () => null, querySelectorAll: () => [], getAttributeNames: () => [], outerHTML: html }) },
    scripts: [...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].map((m) => ({ textContent: m[1] })), images: [], querySelector: () => null, querySelectorAll: () => [], getElementById: () => null, childNodes: tree.childNodes };
  const fetch = async (u) => {
    const m = /\/ark:\/61903\/(1:1|3:1):([A-Z0-9-]+)$/.exec(String(u));
    const j = m && (m[1] === '1:1' ? FIX.records : FIX.images)[m[2]];
    if (j) return { ok: true, status: 200, text: async () => JSON.stringify(j) };
    if (/dist\.jpg$/.test(u)) return { ok: true, status: 200, blob: async () => new Blob([Buffer.alloc(40960)], { type: 'image/jpeg' }) };
    return { ok: false, status: 404, text: async () => '' };
  };
  const box = { document, location: new URL(url), navigator: { userAgent: 'test' }, URL, Blob, TextDecoder, setTimeout, clearTimeout,
    console, fetch, getComputedStyle: () => ({ display: 'block', visibility: 'visible' }),
    FileReader: class { readAsDataURL() { this.result = 'data:image/jpeg;base64,QUJD'; setTimeout(() => this.onload(), 0); } },
    chrome: { runtime: { getManifest: () => ({ version: '9.9.9' }), onMessage: { addListener: (f) => listeners.push(f) } } } };
  box.window = box;
  box.self = box;
  vm.createContext(box);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'src', 'content.js'), 'utf8'), box);
  return (msg) => new Promise((resolve) => {
    let said = false;
    const later = listeners[0](msg, {}, (r) => { said = true; resolve(JSON.parse(JSON.stringify(r))); });
    if (later !== true && !said) resolve(undefined);
  });
}

async function filesOf(b) {
  const files = { 'the folder name': b.bundleName, 'page.html': b.pageHtml, 'capture.json': JSON.stringify(b.captureJson) };
  for (const a of b.assets) files[a.filename] = await a.blob.text();
  return files;
}

for (const [what, [url, file]] of Object.entries(PAGES)) {
  test('no file saved from ' + what + ' holds the login in the page\'s picture addresses', async () => {
    const html = withLogin(sample(file));
    const ask = contentScript(url, html);
    for (const action of ['pagehtml', 'singlefile']) {
      const r = await ask({ action });
      assert.ok(r.ok && !r.html.includes(X), action);
      assert.strictEqual(r.html.split('0_0.jpg?ctx=A').length, html.split('0_0.jpg?ctx=A').length, 'the pictures keep the rest of their addresses');
      assert.ok(r.html.includes('0_0.jpg?ctx=A&amp;amp;page=2&quot;') && r.html.includes('/i?page=3&quot;'), 'so do those of a page inside it');
    }
    const p = await openPanel({ url, respond: (msg) => ask(msg) });
    if (/any other|tree person|Memories/.test(what)) p.doc.radios.forEach((r) => { r.checked = r.value === 'none'; });
    await p.capture();
    assert.strictEqual(p.written.length, 1, p.result());
    const files = await filesOf(p.written[0]);
    assert.ok(files['page-snapshot.html'], 'the page copy is saved');
    for (const [name, text] of Object.entries(files)) assert.ok(!text.includes(X), name);
  });
}

test('a login in the page\'s own address, or in anything a reader hands over, is in no file', async () => {
  const url = 'https://records.example.org/view?id=7&session=' + X;
  const html = '<html><head><title>x</title></head><body>' + X + '<a href="' + url + '">x</a></body></html>';
  const p = await openPanel({ url, respond: async (msg) => {
    if (msg.action === 'prefill') return { ok: true, prefill: { url, title: '', people: [], repository: 'records.example.org' } };
    if (msg.action === 'pagehtml' || msg.action === 'singlefile') return { ok: true, html };
    return undefined;
  } });
  p.doc.radios.forEach((r) => { r.checked = r.value === 'none'; });
  p.$('f-notes').value = 'Seen at ' + url;
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const files = await filesOf(p.written[0]);
  for (const [name, text] of Object.entries(files)) assert.ok(!text.toLowerCase().includes(X.toLowerCase()), name + ': ' + text);
  assert.strictEqual(JSON.parse(files['capture.json']).url, 'https://records.example.org/view?id=7');
});

// A record fetched from a page, in the encoding its archive wrote it in. Every
// one names an address with a login in it, which is the record's own text.
const ORIGINALS = {
  'Latin-1': ['text/plain; charset=ISO-8859-1', Buffer.from('Nom: Andr\u00e9 Hartley, n\u00e9 \u00e0 Orl\u00e9ans a?session=' + X, 'latin1')],
  // Windows-1250: "Żółkiewski, Łódź; Dvořák, Plzeň, Šárka", then an address.
  'Windows-1250': ['text/html; charset=windows-1250', Buffer.concat([
    Buffer.from('af f3 b3 6b 69 65 77 73 6b 69 2c 20 a3 f3 64 9f 3b 20 44 76 6f f8 e1 6b 2c 20 50 6c 7a 65 f2 2c 20 8a e1 72 6b 61'.replace(/ /g, ''), 'hex'),
    Buffer.from(' <a href="a?id=7&amp;session=' + X + '">x</a>', 'latin1')])],
  'UTF-8 with a byte-order mark': ['text/csv', Buffer.from('\ufeffname\r\nAndr\u00e9 a?session=' + X, 'utf8')],
  'JSON': ['application/json', Buffer.from('{"nom":"Andr\u00e9","u":"a?session=' + X + '"}', 'latin1')],
};
for (const [what, [contentType, bytes]] of Object.entries(ORIGINALS)) {
  test('a fetched original in ' + what + ' is saved byte for byte', async () => {
    const url = 'https://records.example.org/view?id=7';
    const p = await openPanel({ url, realBytes: true, respond: async (msg) => {
      if (msg.action === 'prefill') return { ok: true, prefill: { url, title: 'A record', people: [], repository: 'records.example.org' } };
      if (msg.action === 'pagehtml' || msg.action === 'singlefile') return { ok: true, html: '<p>x</p>' };
      if (msg.action === 'fetchAsset') return { ok: true, base64: bytes.toString('base64'), ext: 'txt', contentType };
      return undefined;
    } });
    p.doc.radios.forEach((r) => { r.checked = r.value !== 'none'; });
    p.$('f-asset-url').value = 'https://records.example.org/file/7';
    await p.capture();
    assert.strictEqual(p.written.length, 1, p.result());
    const record = p.written[0].assets.find((a) => /^record\./.test(a.filename));
    assert.ok(record, 'the original is saved');
    assert.strictEqual(Buffer.from(await record.blob.arrayBuffer()).toString('hex'), bytes.toString('hex'));
  });
}

test('every file the panel writes itself is marked as its own, so its addresses are cleaned', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'src', 'panel.js'), 'utf8');
  // One in the helper that marks them, one where the cleaned copy is made.
  assert.strictEqual(src.split('new Blob(').length - 1, 2, 'use writtenFile() for a file made here');
});
