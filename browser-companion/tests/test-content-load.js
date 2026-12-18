// content.js as Chrome runs it: the whole file loaded into a sandbox page and
// driven through its own message listener. The lib tests cover the copied
// blocks; this covers what only the whole file can show - that it loads at all
// (a block reading a constant declared further down fails here, as it would
// on every page in the browser), that its FamilySearch wiring passes the
// signed-in session only where the login rule says, and that Find a Grave is
// read without any login at all.
//
//   node --test browser-companion/tests/test-content-load.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'src', 'content.js'), 'utf8');
const FIX = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures',
  'capture-samples', 'familysearch-gedcomx.json'), 'utf8'));
const TOKEN = 'fs-session-SECRET-0000';
const { parse } = require('./mini-dom.js');
const SAMPLE = (name) => fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures',
  'capture-samples', name + '.html'), 'utf8');

// A page with nothing on it but what a test hands in: its address, its
// cookie, the links it shows, how the network answers, and (`tree`, a
// tests/mini-dom.js page) the elements the Find a Grave readers walk.
// `head` is the page's head tags by name - 'og:title', 'og:url', 'og:image',
// 'canonical', 'date' - each answering as that tag would.
// `storage` is what chrome.storage.local holds (the batch switch); without
// it the page has no storage to ask, as on an add-on that cannot read it.
// `scripts` are the page's script texts (Newspapers.com's page data).
// `clone` is what the page copy clones (a stand-in with the pictures to inline).
// `named` is what the people harvest's schema.org Person name query finds.
function loadPage({ url, cookie = '', links = [], fetch, canonical, tree, head = {}, title = 'A page', storage, scripts = [],
  clone, named = [], resources } = {}) {
  const listeners = [];
  const el = (tag) => ({ tagName: tag, textContent: '', innerText: '', getAttribute: () => null, closest: () => null });
  const headTag = (sel) => {
    const name = Object.keys(head).find((k) =>
      (k === 'canonical' ? /^link\[rel="canonical"\]/ : new RegExp('^meta\\[(property|name)="' + k + '"\\]')).test(sel));
    if (!name) return null;
    const v = head[name];
    return { href: new URL(v, url).href, getAttribute: (a) => (a === 'href' || a === 'content' ? v : null) };
  };
  const document = {
    title,
    cookie,
    doctype: null,
    body: el('BODY'),
    documentElement: { outerHTML: '<html></html>', cloneNode: () => clone || ({ querySelectorAll: () => [], outerHTML: '<html></html>' }) },
    scripts: scripts.map((t) => ({ textContent: t })),
    images: [],
    querySelector: (sel) => headTag(sel) || (canonical && /canonical|og:url/.test(sel)
      ? { getAttribute: (a) => (a === 'href' ? canonical : null) } : null),
    querySelectorAll: (sel) => (/3:1:/.test(sel) ? links : /schema\.org\/Person.*itemprop="name"/.test(sel) ? named : []),
    getElementById: () => null,
    childNodes: tree ? tree.childNodes : [],
  };
  if (tree) document.title = tree.title;
  const calls = [];
  const sandbox = {
    document,
    location: new URL(url),
    navigator: { userAgent: 'test' },
    chrome: {
      runtime: { getManifest: () => ({ version: '9.9.9' }), onMessage: { addListener: (f) => listeners.push(f) } },
      storage: storage === undefined ? undefined
        : { local: { get: (d, cb) => cb(Object.assign({}, d, JSON.parse(JSON.stringify(storage)))) } },
    },
    fetch: async (u, init) => {
      calls.push({ url: String(u), auth: !!(init && init.headers && init.headers.Authorization), init });
      return fetch(String(u), init);
    },
    getComputedStyle: () => ({ display: 'block', visibility: 'visible' }),
    DOMParser: class { parseFromString(html) { return parse(html); } },
    URL, Blob, TextDecoder, setTimeout, clearTimeout, console,
    FileReader: class {
      readAsDataURL(b) {
        b.arrayBuffer().then((buf) => {
          this.result = 'data:image/jpeg;base64,' + Buffer.from(buf).toString('base64');
          this.onload();
        });
      }
    },
  };
  // The page's own requests (its performance entries), when a test gives them.
  if (resources) {
    sandbox.performance = { getEntriesByType: (t) => (t === 'resource' ? resources.map((name) => ({ name })) : []) };
  }
  sandbox.window = sandbox;
  sandbox.self = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(SRC, sandbox, { filename: 'content.js' });
  assert.strictEqual(listeners.length, 1, 'content.js registers one listener');
  const ask = (msg) => new Promise((resolve) => {
    let sync;
    const r = listeners[0](msg, {}, (resp) => {
      sync = resp;
      resolve(JSON.parse(JSON.stringify(resp)));
    });
    if (r !== true && sync === undefined) resolve(undefined);
  });
  return { ask, calls };
}

// FamilySearch as the fixture answers it; `over` rewrites answers by address.
function familysearch(over = {}) {
  return async (url) => {
    const o = Object.keys(over).find((k) => url.indexOf(k) >= 0);
    if (o) return over[o];
    const j = (x) => ({ ok: true, status: 200, text: async () => JSON.stringify(x) });
    let m = /\/ark:\/61903\/1:1:([A-Z0-9-]+)$/.exec(url);
    if (m && FIX.records[m[1]]) return j(FIX.records[m[1]]);
    m = /\/ark:\/61903\/3:1:([A-Z0-9-]+)$/.exec(url);
    if (m && FIX.images[m[1]]) return j(FIX.images[m[1]]);
    if (/dist\.jpg$/.test(url)) {
      return { ok: true, status: 200, headers: { get: () => 'image/jpeg' },
        blob: async () => new Blob([Buffer.alloc(40 * 1024)], { type: 'image/jpeg' }) };
    }
    return { ok: false, status: 404, text: async () => '' };
  };
}

const REC = 'https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN1';
const VIEWER = 'https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG1';

test('content.js loads, and answers a prefill on an ordinary page', async () => {
  const page = loadPage({ url: 'https://example.org/records/1', fetch: familysearch() });
  const r = await page.ask({ action: 'prefill' });
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.prefill.familysearchRecord, false);
  assert.strictEqual(r.prefill.familysearchImageViewer, false);
});

test('prefill knows a FamilySearch record, the viewer opened from one, and a bare viewer', async () => {
  let r = await loadPage({ url: REC, fetch: familysearch() }).ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.familysearchRecord, true);
  assert.strictEqual(r.prefill.familysearchImageViewer, false);
  r = await loadPage({ url: VIEWER + '?view=index&personArk=%2Fark%3A%2F61903%2F1%3A1%3AHRT1-CEN1', fetch: familysearch() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.familysearchRecord, true, 'opened from a record: captured as that record');
  r = await loadPage({ url: VIEWER, fetch: familysearch() }).ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.familysearchRecord, false);
  assert.strictEqual(r.prefill.familysearchImageViewer, true);
  assert.strictEqual(r.prefill.familysearchImageId, 'HRT1-IMG1');
  assert.strictEqual(r.prefill.familysearchImagePage, true, 'a bare film image');
  r = await loadPage({ url: REC, fetch: familysearch() }).ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.familysearchImagePage, false);
});

test('a bare film image: Capture reads its film and image number the way FamilySearch\'s own viewer does', async () => {
  // Shapes recorded from a live film image (tests/fixtures/capture-samples/familysearch-film-images.json).
  const LIVE = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures', 'capture-samples',
    'familysearch-film-images.json'), 'utf8'));
  const id = '3Q9M-CSVG-HDJG';
  const fd = JSON.parse(JSON.stringify(LIVE.filmData['008129459']));
  fd.images = Array.from({ length: fd.imageCount }, (_, i) => fd.imagesKept[i] || 'https://familysearch.org/ark:/61903/3:1:T-' + i + '/image.xml');
  const asked = [];
  const fetch = async (url, init) => {
    asked.push({ url, auth: !!(init && init.headers && init.headers.Authorization), post: !!(init && init.method === 'POST') });
    const j = (x) => ({ ok: true, status: 200, text: async () => JSON.stringify(x) });
    if (url.endsWith('/search/filmdatainfo/image-data')) return j(LIVE.imageData[id]);
    if (url.endsWith('/search/filmdatainfo/film-data')) return j(fd);
    if (url.endsWith('3:1:' + id)) return j(LIVE.images[id]);
    return { ok: false, status: 404, text: async () => '' };
  };
  const page = loadPage({ url: 'https://www.familysearch.org/ark:/61903/3:1:' + id + '?lang=en&i=10',
    title: 'Deeds, 1785-1851; ark:/61903/3:1:' + id, cookie: 'fssessionid=' + encodeURIComponent(TOKEN), fetch });
  const check = await page.ask({ action: 'familysearchImageCheck' });
  assert.strictEqual(check.title, 'Deeds, 1785-1851');
  assert.ok(asked.every((a) => !a.post), 'before Capture, no film questions');
  const r = await page.ask({ action: 'familysearchImageInfo', accessed: '2026-11-22' });
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.warning, null);
  assert.strictEqual(r.title, 'Deeds, 1785-1851, image 11');
  assert.strictEqual(r.citation, '"Deeds, 1785-1851," images, FamilySearch (https://www.familysearch.org/ark:/61903/3:1:' + id +
    ' : accessed 2026-11-22); image 11 of 689; citing film 27833, DGS 8129459.');
  assert.ok(asked.filter((a) => a.post).every((a) => a.auth));
  assert.ok(!JSON.stringify(r).includes(TOKEN));
  // FamilySearch says slow down: still an answer, with the image's link, and why.
  const slow = loadPage({ url: 'https://www.familysearch.org/ark:/61903/3:1:' + id, title: 'Deeds, 1785-1851; ark:/61903/3:1:' + id,
    fetch: async () => ({ ok: false, status: 429, text: async () => '' }) });
  const s = await slow.ask({ action: 'familysearchImageInfo', accessed: '2026-11-22' });
  assert.strictEqual(s.ok, true);
  assert.strictEqual(s.slowDown, true);
  assert.match(s.warning, /^the film and image number were not saved: /);
  assert.strictEqual(s.citation, '"Deeds, 1785-1851," images, FamilySearch (https://www.familysearch.org/ark:/61903/3:1:' + id + ' : accessed 2026-11-22).');
});

test('a film viewer\'s image is the ONE image it links to; Seen It\'s badges are not its links', async () => {
  const link = (href, inSeenIt) => ({ getAttribute: (a) => (a === 'href' ? href : null), closest: () => (inSeenIt ? {} : null) });
  const film = 'https://www.familysearch.org/search/film/000000?cat=1&i=3';
  let r = await loadPage({ url: film, links: [link('/ark:/61903/3:1:HRT1-IMG1?i=3')], fetch: familysearch() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.familysearchImageId, 'HRT1-IMG1');
  r = await loadPage({ url: film, links: [link('/ark:/61903/3:1:HRT1-IMG1'), link('/ark:/61903/3:1:HRT1-IMG3')], fetch: familysearch() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.familysearchImageViewer, false, 'two images is not an identification');
  r = await loadPage({ url: film, links: [link('/ark:/61903/3:1:HRT1-IMG1'), link('/ark:/61903/3:1:HRT1-IMG3', true)], fetch: familysearch() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.familysearchImageId, 'HRT1-IMG1');
});

test('the record is read with the signed-in session, and the session is in nothing it returns', async () => {
  const page = loadPage({ url: REC, cookie: 'other=1; fssessionid=' + encodeURIComponent(TOKEN), fetch: familysearch() });
  const info = await page.ask({ action: 'familysearchRecordInfo' });
  assert.strictEqual(info.ok, true);
  assert.strictEqual(info.record.name, 'Calvin Hartley');
  assert.deepStrictEqual(page.calls.map((c) => [c.url, c.auth]), [[REC, true]]);
  assert.strictEqual(page.calls[0].init.headers.Authorization, 'Bearer ' + TOKEN);
  assert.ok(!JSON.stringify(info).includes(TOKEN));
  const check = await page.ask({ action: 'familysearchImageCheck' });
  assert.deepStrictEqual([check.ok, check.available, check.imageId, check.title],
    [true, true, 'HRT1-IMG1', 'Calvin Hartley - United States, Census, 1880']);
  const img = await page.ask({ action: 'familysearchImage', imageId: 'HRT1-IMG1' });
  assert.strictEqual(img.ok, true);
  assert.ok(!JSON.stringify([check, img]).includes(TOKEN));
});

test('a West Virginia index entry: the badge\'s page is named from the record\'s own data, and nothing more is asked', async () => {
  // The West Virginia readers sit in a block further down content.js than
  // FamilySearch's: this is where a block reading one not yet defined fails.
  const PARTNER = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures', 'capture-samples',
    'familysearch-gedcomx-partner.json'), 'utf8'));
  const url = 'https://www.familysearch.org/ark:/61903/1:1:HRT1-WVD1';
  const calls = [];
  const fetch = async (u) => {
    calls.push(u);
    return u.endsWith('1:1:HRT1-WVD1')
      ? { ok: true, status: 200, text: async () => JSON.stringify(PARTNER.records['HRT1-WVD1']) }
      : { ok: false, status: 404, text: async () => '' };
  };
  const page = loadPage({ url, cookie: 'fssessionid=' + TOKEN, fetch });
  const info = await page.ask({ action: 'familysearchRecordInfo' });
  assert.strictEqual(info.ok, true);
  assert.strictEqual(info.record.partnerImage.pageUrl,
    'https://archive.wvculture.org/vrr/va_view2.aspx?FilmNumber=1984148&ImageNumber=2530');
  const check = await page.ask({ action: 'familysearchImageCheck' });
  assert.strictEqual(check.partner, 'West Virginia Archives and History');
  assert.strictEqual(check.imageId, null);
  assert.ok(calls.every((u) => u === url), 'only the record itself, from FamilySearch');
});

test('an image FamilySearch points elsewhere is fetched without the session', async () => {
  const page = loadPage({ url: REC, cookie: 'fssessionid=' + TOKEN, fetch: familysearch() });
  await page.ask({ action: 'familysearchImage', imageId: 'HRT1-EVIL' });
  const away = page.calls.filter((c) => /evil\.com/.test(c.url));
  assert.strictEqual(away.length, 1);
  assert.strictEqual(away[0].auth, false);
  assert.ok(!JSON.stringify(away[0].init || {}).includes(TOKEN));
});

test('signed out: no session is sent, and the refusal says to sign in', async () => {
  const page = loadPage({ url: REC, cookie: '', fetch: familysearch({ '1:1:': { ok: false, status: 403, text: async () => '' } }) });
  const info = await page.ask({ action: 'familysearchRecordInfo' });
  assert.strictEqual(page.calls[0].auth, false);
  assert.match(info.error, /asked you to sign in \(HTTP 403\)/);
});

// ── PR #214 review ───────────────────────────────────────────────────────────

const oneLink = (href) => [{ getAttribute: (a) => (a === 'href' ? href : null), closest: () => null }];

test('a page elsewhere that links one FamilySearch image is not a FamilySearch viewer (Codex 4500422479)', async () => {
  // A blog, a forum, a tree site: it keeps its own file, and nothing is asked of FamilySearch.
  for (const url of ['https://blog.example.org/our-hartley-family', 'https://www.ancestry.com/boards/hartley/1']) {
    const page = loadPage({ url, links: oneLink('https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG1'), fetch: familysearch() });
    const r = await page.ask({ action: 'prefill' });
    assert.strictEqual(r.prefill.familysearchImageViewer, false, url);
    assert.strictEqual(r.prefill.familysearchImageId, null, url);
    assert.strictEqual(page.calls.length, 0, url);
  }
  // A FamilySearch page that is not a viewer (a search results page) is not one either.
  const search = loadPage({ url: 'https://www.familysearch.org/search/record/results?q.surname=Hartley',
    links: oneLink('/ark:/61903/3:1:HRT1-IMG1'), fetch: familysearch() });
  assert.strictEqual((await search.ask({ action: 'prefill' })).prefill.familysearchImageViewer, false);
  // The film viewer still finds its one image.
  const film = loadPage({ url: 'https://www.familysearch.org/search/film/000000?i=3',
    links: oneLink('/ark:/61903/3:1:HRT1-IMG1'), fetch: familysearch() });
  assert.strictEqual((await film.ask({ action: 'prefill' })).prefill.familysearchImageId, 'HRT1-IMG1');
});

test('an unparseable canonical or og:url never fails the whole prefill (audit #7)', async () => {
  const page = loadPage({ url: 'https://www.familysearch.org/search/film/000000?i=3',
    canonical: 'https://[not a host/', links: oneLink('/ark:/61903/3:1:HRT1-IMG1'), fetch: familysearch() });
  const r = await page.ask({ action: 'prefill' });
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.prefill.familysearchImageId, 'HRT1-IMG1');
});

test('an image request is never sent from a tab that has left the site (#214 sweep)', async () => {
  // A capture whose tab moved off FamilySearch (or Ancestry) mid-way asks the
  // content script there for the image: it refuses, and nothing goes to that host.
  let page = loadPage({ url: 'https://blog.example.org/x', cookie: 'fssessionid=' + TOKEN, fetch: familysearch() });
  let r = await page.ask({ action: 'familysearchImage', imageId: 'HRT1-IMG1' });
  assert.strictEqual(r.ok, false);
  assert.match(r.error, /no longer on FamilySearch/);
  assert.strictEqual(page.calls.length, 0);
  page = loadPage({ url: 'https://blog.example.org/x', fetch: familysearch() });
  r = await page.ask({ action: 'ancestryImage', dbId: '90001', imageId: '4000123_00045' });
  assert.strictEqual(r.ok, false);
  assert.match(r.error, /no longer on Ancestry/);
  assert.strictEqual(page.calls.length, 0);
});

// ── Find a Grave: no login ──────────────────────────────────────────────────

const MEMORIAL = 'https://www.findagrave.com/memorial/900000001/calvin-george-hartley';

// Find a Grave's gallery pages, as the fixture answers them.
function findagrave() {
  return async (url) => (/\/memorial\/900000001\/calvin-george-hartley\/photo$/.test(url)
    ? { ok: true, status: 200, text: async () => SAMPLE('findagrave-memorial-photos') }
    : { ok: false, status: 404, text: async () => '' });
}

test('prefill on a memorial starts from what the memorial says; its gallery page is not a memorial', async () => {
  const tree = parse(SAMPLE('findagrave-memorial'));
  let r = await loadPage({ url: MEMORIAL, tree, fetch: findagrave() }).ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.findagraveMemorial, true);
  assert.strictEqual(r.prefill.recipeHint, 'findagrave');
  assert.strictEqual(r.prefill.title, 'Calvin George Hartley (1842-1918) - Find a Grave memorial');
  assert.strictEqual(r.prefill.sourceDate, null); // a memorial is never dated by the death
  assert.strictEqual(r.prefill.sourceType, 'website');
  assert.strictEqual(r.prefill.repository, 'Find a Grave');
  assert.deepStrictEqual(r.prefill.people,
    ['Calvin George Hartley', 'Thomas Hartley', 'Harriet Frances Hartley', 'Warren Calvin Hartley']);
  for (const url of [MEMORIAL + '/photo', MEMORIAL + '/flower', 'https://www.findagrave.com/memorial/900000001/photo',
    'https://www.findagrave.com/cemetery/9990001/fairview-cemetery']) {
    r = await loadPage({ url, tree, fetch: findagrave() }).ask({ action: 'prefill' });
    assert.strictEqual(r.prefill.findagraveMemorial, false, url);
  }
  // a memorial page that will not read is still a memorial: Capture says why
  r = await loadPage({ url: MEMORIAL, fetch: findagrave() }).ask({ action: 'prefill' });
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.prefill.findagraveMemorial, true);
  assert.strictEqual(r.prefill.title, 'A page');
});

test('prefill on an Internet Archive book page: the book\'s own title, a book, and a hint for the recipe', async () => {
  const url = 'https://archive.org/details/historyofamadorc00maso/page/n20/mode/2up';
  let r = await loadPage({ url, title: 'History of Amador County, California : [Mason, Jesse D] [from old catalog] : ' +
    'Free Download, Borrow, and Streaming : Internet Archive' }).ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.archiveorgPage, true);
  assert.strictEqual(r.prefill.recipeHint, 'archiveorg');
  assert.strictEqual(r.prefill.title, 'History of Amador County, California');
  assert.strictEqual(r.prefill.sourceType, 'book');
  assert.strictEqual(r.prefill.repository, 'Internet Archive');
  r = await loadPage({ url, head: { mediatype: 'texts' } }).ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.archiveorgPage, true);
  // Codex 4662757865: a recording on archive.org is not filed as a book
  r = await loadPage({ url: 'https://archive.org/details/oral-history-interview-01', head: { mediatype: 'audio' } })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.archiveorgPage, false);
  assert.notStrictEqual(r.prefill.recipeHint, 'archiveorg');
  assert.notStrictEqual(r.prefill.sourceType, 'book');
  // a search or a collection page is not a book page
  r = await loadPage({ url: 'https://archive.org/search?query=hartley' }).ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.archiveorgPage, false);
  assert.notStrictEqual(r.prefill.recipeHint, 'archiveorg');
});

test('a memorial with Seen It running starts the form with clean names, never its badges (#357)', async () => {
  const tree = parse(SAMPLE('findagrave-memorial-seen-it'));
  const r = await loadPage({ url: MEMORIAL, tree, fetch: findagrave() }).ask({ action: 'prefill' });
  assert.deepStrictEqual(r.prefill.people,
    ['Calvin George Hartley', 'Thomas Hartley', 'Harriet Frances Hartley', 'Warren Calvin Hartley']);
});

// A page's every text, as the browser's textContent gives it: Seen It's too.
function withTextContent(el) {
  const all = (n) => (n.nodeType === 3 ? n.nodeValue : (n.childNodes || []).map(all).join(''));
  el.textContent = all(el);
  return el;
}

test('people named in schema.org Person markup are harvested without Seen It\'s badges (#357)', async () => {
  // Seen It puts its pills inside a linked name ("[itemprop=name]") on every
  // page it marks - a Find a Grave search, a cemetery's list of burials.
  const tree = parse('<div itemscope itemtype="https://schema.org/Person"><a href="/memorial/900000011/orrin-pell">' +
    '<h2 itemprop="name">Orrin Pell<span class="nsi-pills" data-nsi-for="fag:900000011">' +
    '<span class="nsi-pill nsi-seen">Seen 1× · last Nov 8</span></span></h2></a></div>' +
    '<div itemscope itemtype="https://schema.org/Person"><a href="/memorial/900000012/ada-pell">' +
    '<h2 itemprop="name">Ada Pell<span class="nsi-pills"><span class="nsi-pill nsi-captured">' +
    '📑 Index in archive · S-7k2m9x4q1p</span></span></h2></a></div>');
  const named = [];
  (function walk(n) {
    if (n.nodeType === 1 && n.getAttribute('itemprop') === 'name') named.push(withTextContent(n));
    (n.childNodes || []).forEach(walk);
  })(tree);
  const r = await loadPage({ url: 'https://www.findagrave.com/cemetery/9990001/memorial-search', named,
    fetch: findagrave() }).ask({ action: 'prefill' });
  assert.deepStrictEqual(r.prefill.people, ['Orrin Pell', 'Ada Pell']);
});

test('the memorial is read from the page, with its hints and title', async () => {
  const page = loadPage({ url: MEMORIAL, tree: parse(SAMPLE('findagrave-memorial')), fetch: findagrave() });
  const info = await page.ask({ action: 'findagraveMemorialInfo', today: '2026-11-06' });
  assert.strictEqual(info.ok, true);
  assert.strictEqual(info.record.name, 'Calvin George Hartley');
  assert.deepStrictEqual(info.hints, { sourceType: 'website', sourceDate: null, sourceClass: 'derivative' });
  assert.strictEqual(info.title, 'Calvin George Hartley (1842-1918) - Find a Grave memorial');
  assert.match(info.citation, /accessed 2026-11-06\)/);
  assert.strictEqual(page.calls.length, 0, 'reading the memorial asks nothing of the network');
});

test('the photo list is read from Find a Grave without cookies or a login, each photo with its role', async () => {
  const page = loadPage({ url: MEMORIAL, cookie: 'session=SECRET-FAG-COOKIE', fetch: findagrave() });
  const got = await page.ask({ action: 'findagraveGallery', memorialId: '900000001', slug: 'calvin-george-hartley' });
  assert.strictEqual(got.ok, true);
  assert.deepStrictEqual(got.photos.map((p) => [p.photoId, p.role]),
    [['990000101', 'grave-1'], ['990000102', 'person-1'], ['990000103', 'family-1']]);
  assert.deepStrictEqual(page.calls.map((c) => c.url), [MEMORIAL + '/photo']);
  for (const c of page.calls) {
    assert.strictEqual(JSON.stringify(c.init), JSON.stringify({ credentials: 'omit' })); // made in the page's realm
    assert.strictEqual(c.auth, false);
  }
});

test('the photo list is never asked for from a tab that has left Find a Grave, or for no memorial', async () => {
  let page = loadPage({ url: 'https://blog.example.org/x', fetch: findagrave() });
  let r = await page.ask({ action: 'findagraveGallery', memorialId: '900000001', slug: 'calvin-george-hartley' });
  assert.strictEqual(r.ok, false);
  assert.match(r.error, /no longer on Find a Grave/);
  assert.strictEqual(page.calls.length, 0);
  page = loadPage({ url: MEMORIAL, fetch: findagrave() });
  for (const msg of [{ memorialId: '../../account' }, { memorialId: '' }, { memorialId: '9/../1' }]) {
    r = await page.ask(Object.assign({ action: 'findagraveGallery' }, msg));
    assert.strictEqual(r.ok, false, JSON.stringify(msg));
  }
  assert.strictEqual(page.calls.length, 0);
  // an odd slug is made one path segment: the request stays under the memorial
  await page.ask({ action: 'findagraveGallery', memorialId: '900000001', slug: '../x?y' });
  assert.deepStrictEqual(page.calls.map((c) => c.url), ['https://www.findagrave.com/memorial/900000001/..%2Fx%3Fy/photo']);
});

test('F2/F4: a memorial whose slug has an accented letter or an apostrophe still gets its photo list', async () => {
  for (const [slug, path] of [
    ['j%C3%B3zefa-hartley', '/memorial/900000005/j%C3%B3zefa-hartley/photo'],
    ["mary-o'hartley", "/memorial/900000005/mary-o'hartley/photo"],
    ['mary-o%27hartley', "/memorial/900000005/mary-o'hartley/photo"],
  ]) {
    const page = loadPage({
      url: 'https://www.findagrave.com/memorial/900000005/' + slug,
      fetch: async () => ({ ok: true, status: 200, text: async () => SAMPLE('findagrave-memorial-photos') }),
    });
    const r = await page.ask({ action: 'findagraveGallery', memorialId: '900000005', slug });
    assert.strictEqual(r.ok, true, slug + ': ' + r.error);
    assert.strictEqual(r.photos.length, 3, slug);
    assert.deepStrictEqual(page.calls.map((c) => new URL(c.url).pathname), [path], slug);
  }
});

test('PR #221 sweep: a FamilySearch image id that is not one is refused before any request', async () => {
  const page = loadPage({ url: REC, cookie: 'fssessionid=' + TOKEN, fetch: familysearch() });
  for (const imageId of ['../../platform/users/current', 'HRT1-IMG1?x=1', 'a/b']) {
    const r = await page.ask({ action: 'familysearchImage', imageId });
    assert.strictEqual(r.ok, false, imageId);
    assert.match(r.error, /not a FamilySearch image/);
  }
  assert.strictEqual(page.calls.length, 0);
  const ok = await page.ask({ action: 'familysearchImage', imageId: 'HRT1-IMG1' });
  assert.strictEqual(ok.ok, true);
});

// ── the page's head on a single-page site ───────────────────────────────────

test('a head left over from the previous record does not title, date or picture this one', async () => {
  // FamilySearch moved from Calvin's record to Harriet's without reloading:
  // the address is Harriet's, the head still describes Calvin.
  const CALVIN = 'https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN1';
  const HARRIET = 'https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN2';
  const head = {
    'og:url': CALVIN,
    'og:title': 'Calvin Hartley, United States Census, 1880',
    'og:image': 'https://www.familysearch.org/img/calvin.jpg',
    'article:published_time': '1880-06-01',
    canonical: CALVIN,
  };
  let r = await loadPage({ url: HARRIET, head, title: 'Harriet Hartley • FamilySearch', fetch: familysearch() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.title, 'Harriet Hartley • FamilySearch');
  assert.strictEqual(r.prefill.canonical, null);
  assert.strictEqual(r.prefill.sourceDate, null);
  assert.notStrictEqual(r.prefill.imageUrl, 'https://www.familysearch.org/img/calvin.jpg');
  // Only the canonical left behind (og:url absent) is enough to tell.
  r = await loadPage({ url: HARRIET, head: { canonical: CALVIN, 'og:title': 'Calvin Hartley' }, fetch: familysearch() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.title, 'A page');
});

test('a head that describes this page is used, whatever its language prefix, slash or query', async () => {
  const url = 'https://www.familysearch.org/en/ark:/61903/1:1:HRT1-CEN1?lang=en';
  const r = await loadPage({ url, fetch: familysearch(), head: {
    'og:url': 'https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN1/',
    canonical: 'https://www.familysearch.org/ark:/61903/1:1:hrt1-cen1',
    'og:title': 'Calvin Hartley, United States Census, 1880',
    'og:image': 'https://www.familysearch.org/img/calvin.jpg',
  } }).ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.title, 'Calvin Hartley, United States Census, 1880');
  assert.strictEqual(r.prefill.canonical, 'https://www.familysearch.org/ark:/61903/1:1:hrt1-cen1');
  assert.strictEqual(r.prefill.imageUrl, 'https://www.familysearch.org/img/calvin.jpg');
  // An ordinary site with no og:url or canonical keeps its og:title.
  const plain = await loadPage({ url: 'https://example.org/records/1', head: { 'og:title': 'A will, 1901' },
    fetch: familysearch() }).ask({ action: 'prefill' });
  assert.strictEqual(plain.prefill.title, 'A will, 1901');
});

// ── the panel's retry of a refused FamilySearch address ─────────────────────

test('the retry fetches the image the refused address names, through FamilySearch only', async () => {
  const page = loadPage({ url: 'https://www.familysearch.org/records/images/image-details?rmsId=TH-0000-HRT1',
    cookie: 'fssessionid=' + TOKEN, fetch: familysearch() });
  const img = await page.ask({ action: 'familysearchImage',
    fromUrl: 'https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG1?i=3' });
  assert.strictEqual(img.ok, true);
  assert.deepStrictEqual(page.calls.map((c) => [c.url, c.auth]), [
    ['https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG1', true],
    ['https://www.familysearch.org/das/v2/HRT1-IMG1/dist.jpg', true],
  ]);
  assert.ok(!JSON.stringify(img).includes(TOKEN));
  // An address elsewhere names no FamilySearch image; this page is not a
  // viewer, so there is no image to retry with, and nothing is asked.
  const none = loadPage({ url: 'https://www.familysearch.org/tree/person/details/HRT1-PPL',
    cookie: 'fssessionid=' + TOKEN, links: oneLink('/ark:/61903/3:1:HRT1-IMG1'), fetch: familysearch() });
  const r = await none.ask({ action: 'familysearchImage', fromUrl: 'https://evil.example.com/ark:/61903/3:1:HRT1-IMG1' });
  assert.strictEqual(r.ok, false);
  assert.strictEqual(none.calls.length, 0);
  // And from a page off FamilySearch, nothing at all.
  const away = loadPage({ url: 'https://blog.example.org/x', cookie: 'fssessionid=' + TOKEN, fetch: familysearch() });
  assert.strictEqual((await away.ask({ action: 'familysearchImage',
    fromUrl: 'https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG1' })).ok, false);
  assert.strictEqual(away.calls.length, 0);
});

// ── PR #223 audit F5/F7: the second try reads FamilySearch's own addresses ──

test('F5: the second try finds the image in FamilySearch\'s tile and dist.jpg addresses', async () => {
  const pagesTried = ['https://www.familysearch.org/records/images/image-details?rmsId=TH-0000-HRT1&imageIndex=3',
    'https://www.familysearch.org/search/film/000000?cat=1&i=3'];
  const addresses = [
    'https://sg30p0.familysearch.org/service/records/storage/deepzoomcloud/dz/v1/3:1:HRT1-IMG1/image_files/12/0_0.jpg',
    'https://sg30p0.familysearch.org/service/records/storage/das/v2/3:1:HRT1-IMG1/dist.jpg',
    'https://sg30p0.familysearch.org/service/records/storage/das/v2/3%3A1%3AHRT1-IMG1/dist.jpg',
    'https://www.familysearch.org/das/v2/HRT1-IMG1/dist.jpg',
  ];
  for (const url of pagesTried) {
    for (const fromUrl of addresses) {
      const page = loadPage({ url, cookie: 'fssessionid=' + TOKEN, fetch: familysearch() });
      const img = await page.ask({ action: 'familysearchImage', fromUrl });
      assert.strictEqual(img.ok, true, url + ' <- ' + fromUrl);
      assert.strictEqual(page.calls[0].url, 'https://www.familysearch.org/ark:/61903/3:1:HRT1-IMG1', fromUrl);
      assert.ok(page.calls.every((c) => /^https:\/\/[^/]*familysearch\.org\//.test(c.url)));
    }
  }
});

test('F7: an address elsewhere, or not of an image, is not swapped for the image the viewer shows', async () => {
  const film = 'https://www.familysearch.org/search/film/000000?cat=1&i=3';
  for (const fromUrl of ['https://county.example.gov/records/hartley.pdf',
    'https://www.familysearch.org/tree/person/details/HRT1-PPL',
    'http://sg30p0.familysearch.org/service/records/storage/das/v2/3:1:HRT1-IMG1/dist.jpg']) {
    const page = loadPage({ url: film, cookie: 'fssessionid=' + TOKEN, links: oneLink('/ark:/61903/3:1:HRT1-IMG1'),
      fetch: familysearch() });
    const r = await page.ask({ action: 'familysearchImage', fromUrl });
    assert.strictEqual(r.ok, false, fromUrl);
    assert.match(r.error, /not of a FamilySearch image, so FamilySearch was not asked for it/);
    assert.strictEqual(page.calls.length, 0, fromUrl);
  }
  // Without an address, the viewer's own image is still the one (unchanged).
  const page = loadPage({ url: film, cookie: 'fssessionid=' + TOKEN, links: oneLink('/ark:/61903/3:1:HRT1-IMG1'),
    fetch: familysearch() });
  assert.strictEqual((await page.ask({ action: 'familysearchImage' })).ok, true);
});

// ── PR #223 audit F8: the stale-head comparison ─────────────────────────────

test('F8: a head for this page is used however its address is written', async () => {
  const ok = [
    // percent-encoded colon in the canonical, a plain one in the bar
    ['https://records.example.org/view/12:7884', { canonical: 'https://records.example.org/view/12%3A7884' }],
    // the bar carries extra query values (tracking) the tag does not
    ['https://records.example.org/item?itemId=5&utm_source=mail', { 'og:url': 'https://records.example.org/item?itemId=5' }],
    // the tag names a query value the bar leaves out
    ['https://records.example.org/item/5', { canonical: 'https://records.example.org/item/5?lang=en' }],
    // the same hash route
    ['https://records.example.org/app#/record/5', { 'og:url': 'https://records.example.org/app#/record/5' }],
  ];
  for (const [url, head] of ok) {
    const r = await loadPage({ url, head: Object.assign({ 'og:title': 'The right record' }, head), fetch: familysearch() })
      .ask({ action: 'prefill' });
    assert.strictEqual(r.prefill.title, 'The right record', url);
  }
});

test('F8: a head left from another record keyed in the query or a hash route is stale', async () => {
  const stale = [
    ['https://records.example.org/item?itemId=6', { 'og:url': 'https://records.example.org/item?itemId=5' }],
    ['https://records.example.org/app#/record/6', { canonical: 'https://records.example.org/app#/record/5' }],
  ];
  for (const [url, head] of stale) {
    const r = await loadPage({ url, head: Object.assign({ 'og:title': 'The previous record',
      'og:image': 'https://records.example.org/img/previous.jpg' }, head), fetch: familysearch() })
      .ask({ action: 'prefill' });
    assert.strictEqual(r.prefill.title, 'A page', url);
    assert.notStrictEqual(r.prefill.imageUrl, 'https://records.example.org/img/previous.jpg', url);
  }
});

// ── the owner's batch downloads: switched off unless told ───────────────────

const FS_PERSON = 'https://www.familysearch.org/tree/person/details/KWHR-T01';
const NP_LIST_PAGE = 'https://www.newspapers.com/clippings/my-clippings/';
const ANC_PERSON = 'https://www.ancestry.com/family-tree/person/tree/1/person/2/facts';
const ANC_GALLERY = 'https://www.ancestry.com/family-tree/person/tree/90000001/person/90000002/gallery?galleryPage=1&tab=gallery';
const BATCH_ON = { batchDownloads: true };

// Every network answer a batch question could want; each request recorded.
function anything() {
  return async (url) => {
    if (/\/platform\/tree\/persons\/KWHR-T01\/sources$/.test(url)) {
      return { ok: true, status: 200, text: async () => JSON.stringify({ sourceDescriptions: [
        { about: 'https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN1', titles: [{ value: 'Calvin Hartley, 1880' }] },
        { about: 'https://www.findagrave.com/memorial/900000001/calvin-george-hartley' },
      ] }) };
    }
    if (/\/platform\/tree\/persons\/KWHR-T01$/.test(url)) {
      return { ok: true, status: 200, text: async () => JSON.stringify({ persons: [{ display: { name: 'Calvin George Hartley' } }] }) };
    }
    if (/\/api\/clipping\/list\?/.test(url)) {
      return { ok: true, status: 200, json: async () => ({ clippings: [], more_results: false }) };
    }
    return { ok: false, status: 404, text: async () => '' };
  };
}

test('switched off, every batch question is answered "switched off" and nothing is read or sent', async () => {
  const asks = [
    [FS_PERSON, { action: 'familysearchPersonSources' }],
    [FS_PERSON, { action: 'findagraveLinks' }],
    [MEMORIAL, { action: 'findagraveLinks' }],
    [ANC_PERSON, { action: 'ancestryPersonSources' }],
    [ANC_GALLERY, { action: 'ancestryPersonGallery' }],
    [NP_LIST_PAGE, { action: 'newspapersList', cursor: 0, user: 'HartleyResearch' }],
  ];
  for (const storage of [undefined, {}, { batchDownloads: false }, { batchDownloads: 'true' }]) {
    for (const [url, msg] of asks) {
      const page = loadPage({ url, cookie: 'fssessionid=' + TOKEN, fetch: anything(), storage,
        tree: parse(SAMPLE('findagrave-memorial')) });
      const r = await page.ask(msg);
      assert.deepStrictEqual(r, { ok: false, off: true, error: 'batch downloads are switched off in this browser' },
        msg.action + ' with ' + JSON.stringify(storage));
      assert.strictEqual(page.calls.length, 0, msg.action + ' sent a request');
    }
  }
});

test('switched on: a tree person\'s FamilySearch sources, the session sent to FamilySearch only and returned nowhere', async () => {
  const page = loadPage({ url: FS_PERSON, cookie: 'fssessionid=' + encodeURIComponent(TOKEN), fetch: anything(), storage: BATCH_ON });
  const r = await page.ask({ action: 'familysearchPersonSources' });
  assert.strictEqual(r.ok, true, r.error);
  assert.strictEqual(r.person, 'Calvin George Hartley');
  assert.deepStrictEqual(r.sources, [{ fsId: 'HRT1-CEN1', title: 'Calvin Hartley, 1880' }]);
  assert.strictEqual(page.calls.length, 2);
  for (const c of page.calls) {
    assert.match(c.url, /^https:\/\/www\.familysearch\.org\//);
    assert.strictEqual(c.auth, true);
  }
  assert.ok(!JSON.stringify(r).includes(TOKEN));
  // ...and the memorials among them, the same way.
  const f = loadPage({ url: FS_PERSON, cookie: 'fssessionid=' + TOKEN, fetch: anything(), storage: BATCH_ON,
    tree: parse('<html><h1>Calvin George Hartley</h1></html>') });
  const links = await f.ask({ action: 'findagraveLinks' });
  assert.deepStrictEqual(links.sources.map((s) => s.memorialId), ['900000001']);
  assert.ok(f.calls.every((c) => /^https:\/\/www\.familysearch\.org\//.test(c.url)));
  // Asked from a tab that is not on FamilySearch: no request at all.
  const away = loadPage({ url: 'https://blog.example.org/tree/person/details/KWHR-T01', cookie: 'fssessionid=' + TOKEN,
    fetch: anything(), storage: BATCH_ON });
  assert.strictEqual((await away.ask({ action: 'familysearchPersonSources' })).ok, false);
  assert.strictEqual(away.calls.length, 0);
});

test('switched on: Find a Grave and Ancestry pages are read for what to queue without any request', async () => {
  const page = loadPage({ url: MEMORIAL, cookie: 'session=SECRET-FAG-COOKIE', fetch: anything(), storage: BATCH_ON,
    tree: parse(SAMPLE('findagrave-memorial')) });
  const r = await page.ask({ action: 'findagraveLinks' });
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.sources[0].memorialId, '900000001');
  assert.ok(r.sources.length > 1);
  assert.strictEqual(page.calls.length, 0);
  const anc = loadPage({ url: ANC_PERSON, fetch: anything(), storage: BATCH_ON, tree: parse('<html><h1>Calvin Hartley</h1>' +
    '<div id="sourcesSection"><a href="/search/collections/90001/records/1000001">1880 census</a></div></html>') });
  const a = await anc.ask({ action: 'ancestryPersonSources' });
  assert.deepStrictEqual(a.sources.map((s) => s.dbId + ':' + s.recordId), ['90001:1000001']);
  assert.strictEqual(anc.calls.length, 0);
  // Ancestry's reader answers on Ancestry only.
  const off = loadPage({ url: MEMORIAL, fetch: anything(), storage: BATCH_ON, tree: parse(SAMPLE('findagrave-memorial')) });
  assert.strictEqual((await off.ask({ action: 'ancestryPersonSources' })).ok, false);
  // A person's gallery: its tiles, read from the page, with no request.
  const gal = loadPage({ url: ANC_GALLERY, fetch: anything(), storage: BATCH_ON, tree: parse(SAMPLE('ancestry-person-gallery')) });
  const g = await gal.ask({ action: 'ancestryPersonGallery' });
  assert.strictEqual(g.ok, true, g.error);
  assert.deepStrictEqual(g.sources.map((s) => s.mediaId.slice(0, 8)), ['a1100000', 'b2200000', 'c3300000']);
  assert.strictEqual(g.more, true);
  assert.strictEqual(gal.calls.length, 0);
  const galOff = loadPage({ url: MEMORIAL, fetch: anything(), storage: BATCH_ON, tree: parse(SAMPLE('ancestry-person-gallery')) });
  assert.strictEqual((await galOff.ask({ action: 'ancestryPersonGallery' })).ok, false);
});

// The page data that names who is signed in, as Newspapers.com sends it.
const npSignedIn = (name) => 'self.__next_f.push([1,' +
  JSON.stringify('1:{"user":{"id":7,"username":"' + name + '"}}\n') + '])';

test('switched on: her clippings list is asked of Newspapers.com only, for whoever is signed in there', async () => {
  const page = loadPage({ url: NP_LIST_PAGE, fetch: anything(), storage: BATCH_ON, scripts: [npSignedIn('HartleyResearch')] });
  const r = await page.ask({ action: 'newspapersList', cursor: 0, user: null });
  assert.strictEqual(r.ok, true, r.error);
  assert.strictEqual(r.user, 'HartleyResearch');
  assert.strictEqual(page.calls.length, 1);
  assert.match(page.calls[0].url, /^https:\/\/www\.newspapers\.com\/api\/clipping\/list\?user=HartleyResearch&/);
  assert.strictEqual(page.calls[0].auth, false);
  // Another tab's site, nobody signed in, or another member signed in than
  // the list was started for: nothing is asked.
  for (const [url, scripts, user] of [
    ['https://blog.example.org/clippings/', [npSignedIn('HartleyResearch')], 'HartleyResearch'],
    [NP_LIST_PAGE, [], 'HartleyResearch'],
    [NP_LIST_PAGE, [npSignedIn('SomeoneElse')], 'HartleyResearch'],
  ]) {
    const away = loadPage({ url, fetch: anything(), storage: BATCH_ON, scripts });
    assert.strictEqual((await away.ask({ action: 'newspapersList', cursor: 0, user })).ok, false, url + ' ' + scripts);
    assert.strictEqual(away.calls.length, 0);
  }
});

test('Codex 4504508005: FamilySearch\'s image route says a body that broke off passes, never only the browser\'s words', async () => {
  const page = loadPage({ url: REC, cookie: 'fssessionid=' + TOKEN, fetch: familysearch({
    'dist.jpg': { ok: true, status: 200, headers: { get: () => 'image/jpeg' }, blob: async () => { throw new TypeError('Failed to fetch'); } },
  }) });
  const r = await page.ask({ action: 'familysearchImage', imageId: 'HRT1-IMG1' });
  assert.deepStrictEqual([r.ok, r.transient], [false, true]);
  assert.match(r.error, /broke off/);
});

test('second audit N3: a fault in the add-on while it reads is said as one, never as a connection that broke off', async () => {
  // A page element the reader trips over (a fault in the reader, not the site).
  const bad = { nodeType: 1, tagName: 'A', id: '', className: '', childNodes: [],
    getAttribute: () => { throw new TypeError('cannot read the link of this element'); } };
  const page = loadPage({ url: MEMORIAL, storage: BATCH_ON, tree: { title: 'A memorial', childNodes: [bad] } });
  const r = await page.ask({ action: 'findagraveLinks' });
  assert.strictEqual(r.ok, false);
  assert.ok(!r.transient, 'a code fault was called a passing cause');
  assert.match(r.error, /could not read this record \(TypeError: cannot read the link/);
  // A real network failure still is a cause that passes.
  const net = loadPage({ url: REC, cookie: 'fssessionid=' + TOKEN, fetch: familysearch({
    'dist.jpg': { ok: true, status: 200, headers: { get: () => 'image/jpeg' }, blob: async () => { throw new TypeError('Failed to fetch'); } },
  }) });
  const n = await net.ask({ action: 'familysearchImage', imageId: 'HRT1-IMG1' });
  assert.strictEqual(n.transient, true);
});

// ── PR #224 Codex 4504665602: secondary requests still say "slow down" ─────

const NP_CLIP = 'https://www.newspapers.com/article/the-fairview-gazette-obituary/101/';

test('Codex 4504665602: a clipping-text request refused with 429 says so, with its status', async () => {
  const page = loadPage({ url: NP_CLIP, fetch: async () => ({ ok: false, status: 429, text: async () => '' }) });
  const r = await page.ask({ action: 'newspapersClipText', url: 'https://www.newspapers.com/article/x/202/', clippingId: 202 });
  assert.deepStrictEqual([r.ok, r.status, r.slowDown], [false, 429, true]);
});

test('Codex 4504665602 sweep: a page re-read refused with 503 says "slow down", not only "could not re-read"', async () => {
  // The page's own data describes another clipping, so the page is read again.
  const other = 'self.__next_f.push([1,' + JSON.stringify('2:{"clipping":{"clipping_id":999}}\n') + '])';
  const page = loadPage({ url: NP_CLIP, scripts: [other], fetch: async () => ({ ok: false, status: 503, text: async () => '' }) });
  const r = await page.ask({ action: 'newspapersInfo' });
  assert.deepStrictEqual([r.ok, r.slowDown], [false, true]);
  assert.match(r.error, /slow down \(HTTP 503\)/);
});

test('Codex 4504665602 sweep: the page copy names the hosts that said slow down to its pictures', async () => {
  const img = { getAttribute: (a) => (a === 'src' ? 'https://images.findagrave.com/photos/2020/45/900000001_aaaa1111.jpeg' : null),
    getAttributeNames: () => ['src'], hasAttribute: (a) => a === 'src', setAttribute() {}, removeAttribute() {},
    parentElement: null, tagName: 'IMG' };
  const clone = { querySelectorAll: (sel) => (sel === 'img' ? [img] : []), querySelector: () => null, outerHTML: '<html></html>',
    getAttributeNames: () => [], getAttribute: () => null, setAttribute() {}, removeAttribute() {}, tagName: 'HTML' };
  const page = loadPage({ url: MEMORIAL, clone, fetch: async () => ({ ok: false, status: 429, text: async () => '' }) });
  const r = await page.ask({ action: 'singlefile' });
  assert.strictEqual(r.ok, true, r.error);
  assert.deepStrictEqual(r.slowHosts, ['images.findagrave.com']);
});

// ── a photo someone shared on Ancestry ───────────────────────────────────────

const MEDIA = '7c0ffee0-1234-4abc-8def-0123456789ab';
const SHARED = 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + MEDIA;
const SHARED_IMG = 'https://www.ancestry.com/api/media/retrieval/v2/image/namespaces/4242/media/' + MEDIA +
  '?client=trees-mediaservice&imageQuality=hq';
const SHARED_BYTES = Buffer.from('\xff\xd8\xff\xe0\x00\x10JFIF fictional shared photo\xff\xd9', 'latin1');

// Ancestry's media service as it answers a signed-in page; `over` by address.
function ancestryMedia(over = {}) {
  return async (url) => {
    if (over[url]) return over[url];
    if (url === SHARED_IMG) {
      return { ok: true, status: 200, headers: { get: () => 'image/jpeg' },
        blob: async () => new Blob([SHARED_BYTES], { type: 'image/jpeg' }) };
    }
    return { ok: false, status: 404, headers: { get: () => 'text/html' } };
  };
}

test('prefill knows a shared photo\'s viewer page, and only that page', async () => {
  const tree = parse(SAMPLE('ancestry-media-photo'));
  let r = await loadPage({ url: SHARED + '?destTreeId=90000003&hid=h1', tree, fetch: ancestryMedia() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.ancestryPhoto, true);
  assert.strictEqual(r.prefill.ancestryMediaId, MEDIA);
  assert.strictEqual(r.prefill.sourceType, 'photo');
  assert.strictEqual(r.prefill.ancestryRecord, false);
  r = await loadPage({ url: 'https://www.ancestry.com/family-trees/90000001/people/90000002/hints', tree,
    fetch: ancestryMedia() }).ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.ancestryPhoto, false);
  assert.strictEqual(r.prefill.sourceType, undefined);
});

test('the shared photo is read from the page and fetched from Ancestry\'s own site, in her session, as sent', async () => {
  const page = loadPage({ url: SHARED + '?hid=h1', tree: parse(SAMPLE('ancestry-media-photo')), fetch: ancestryMedia() });
  const info = await page.ask({ action: 'ancestryPhotoInfo' });
  assert.strictEqual(info.ok, true);
  assert.strictEqual(info.media.url, SHARED);
  assert.strictEqual(info.media.imageUrl, SHARED_IMG);
  assert.deepStrictEqual(info.hints, { sourceType: 'photo', sourceDate: '1925~', sourceClass: null });
  assert.ok(!JSON.stringify(info).includes('cousin_member'), 'the "Saved by" list was read');
  assert.strictEqual(page.calls.length, 0, 'reading the photo asks nothing of the network');
  const got = await page.ask({ action: 'ancestryPhoto', mediaId: MEDIA });
  assert.strictEqual(got.ok, true, got.error);
  assert.ok(Buffer.from(got.base64, 'base64').equals(SHARED_BYTES), 'the photo is kept byte for byte');
  assert.strictEqual(got.ext, 'jpg');
  assert.deepStrictEqual(page.calls.map((c) => [c.url, c.init.credentials]), [[SHARED_IMG, 'include']]);
});

test('the photo is never fetched for another photo, from another site, or as a page instead of an image', async () => {
  const tree = parse(SAMPLE('ancestry-media-photo'));
  let page = loadPage({ url: SHARED, tree, fetch: ancestryMedia() });
  let r = await page.ask({ action: 'ancestryPhoto', mediaId: '1badf00d-5678-4def-9abc-ba9876543210' });
  assert.strictEqual(r.ok, false);
  assert.match(r.error, /no longer shows this photo/);
  page = loadPage({ url: 'https://blog.example.org/mediaui-viewer/tree/1/person/2/media/' + MEDIA, tree,
    fetch: ancestryMedia() });
  r = await page.ask({ action: 'ancestryPhoto', mediaId: MEDIA });
  assert.match(r.error, /no longer on Ancestry/);
  assert.strictEqual(page.calls.length, 0);
  page = loadPage({ url: SHARED, tree, fetch: ancestryMedia({ [SHARED_IMG]: { ok: true, status: 200,
    headers: { get: () => 'text/html' }, blob: async () => new Blob(['<html>sign in</html>'], { type: 'text/html' }) } }) });
  r = await page.ask({ action: 'ancestryPhoto', mediaId: MEDIA });
  assert.strictEqual(r.ok, false);
  assert.match(r.error, /sent a page instead of the photo/);
  page = loadPage({ url: SHARED, tree, fetch: ancestryMedia({ [SHARED_IMG]: { ok: false, status: 403 } }) });
  r = await page.ask({ action: 'ancestryPhoto', mediaId: MEDIA });
  assert.match(r.error, /refused the photo \(HTTP 403\) - sign in/);
  // No picture of it on the page yet: nothing is fetched.
  page = loadPage({ url: SHARED, tree: parse('<p>loading</p>'), fetch: ancestryMedia() });
  r = await page.ask({ action: 'ancestryPhoto', mediaId: MEDIA });
  assert.match(r.error, /has not appeared on the page yet/);
  assert.strictEqual(page.calls.length, 0);
});

test('#261: a shared newspaper clipping, whose picture has an image id of its own, is read and fetched - not "has not appeared"', async () => {
  // tests/fixtures/capture-samples/ancestry-media-clipping.html: the viewer's
  // picture carries the photo's media id as its id; Ancestry serves the
  // picture only under its own image id, and says "not found" for the media id.
  const clip = '5eed0000-1234-4abc-8def-0123456789ab';
  const url = 'https://www.ancestry.com/mediaui-viewer/collection/90003/tree/90000001/person/90000002/media/' + clip;
  const image = 'https://www.ancestry.com/api/media/retrieval/v2/image/namespaces/4242/media/' +
    'a55e7000-1234-4abc-8def-0123456789ab?client=trees-mediaservice&imageQuality=hq';
  const fetch = ancestryMedia({ [image]: { ok: true, status: 200, headers: { get: () => 'image/jpeg' },
    blob: async () => new Blob([SHARED_BYTES], { type: 'image/jpeg' }) } });
  const page = loadPage({ url: url + '?hid=h1', tree: parse(SAMPLE('ancestry-media-clipping')), fetch });
  const pre = await page.ask({ action: 'prefill' });
  assert.deepStrictEqual(pre.prefill.ancestryNewspapersClip,
    { clippingId: 4321, url: 'https://www.newspapers.com/clip/4321/obituary-of-thomas-hartley/' });
  const info = await page.ask({ action: 'ancestryPhotoInfo' });
  assert.strictEqual(info.ok, true, info.error);
  assert.strictEqual(info.media.imageUrl, image);
  assert.strictEqual(info.media.fileStem, 'ancestry-' + clip + '-photo');
  assert.deepStrictEqual(info.details, {
    title: 'Obituary of Thomas Hartley', date: '4 Feb 1958', place: 'Fairview, Breton, Kansas, USA',
    category: 'Document / Certificate', originallyAddedBy: 'hartley_family_tree on 9 Sep 2021', linkedTo: ['Thomas Hartley'],
  });
  assert.strictEqual(info.hints.sourceDate, '1958-02-04');
  const got = await page.ask({ action: 'ancestryPhoto', mediaId: clip });
  assert.strictEqual(got.ok, true, got.error);
  assert.ok(Buffer.from(got.base64, 'base64').equals(SHARED_BYTES), 'the photo is kept byte for byte');
  assert.deepStrictEqual(page.calls.map((c) => c.url), [image]);
});

test('#261 audit B1: while Ancestry\'s Details still describe the photo before, the form takes nothing from them, and Capture waits', async () => {
  const B = '0b0b0b0b-1234-4abc-8def-0123456789ab';
  const url = 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + B;
  const stale = SAMPLE('ancestry-media-panel').replace('<div class="viewerStage">', '<div class="viewerStage"><img id="' + B +
    '" alt="Photo B" src="https://www.ancestry.com/api/media/retrieval/v2/image/namespaces/4242/media/' + B + '?client=x">');
  const page = loadPage({ url, tree: parse(stale), fetch: ancestryMedia() });
  const r = await page.ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.ancestryPhoto, true);
  assert.match(r.prefill.ancestryPhotoNotReady, /have not caught up with the picture yet/);
  assert.deepStrictEqual(r.prefill.people, []); // never photo A's, and never harvested from the page
  assert.ok(!/1919/.test(String(r.prefill.sourceDate || '')), 'no date of photo A');
  const info = await page.ask({ action: 'ancestryPhotoInfo' });
  assert.deepStrictEqual([info.ok, info.transient], [false, true]);
  assert.ok(!JSON.stringify(info).includes('Wedding'));
});

test('#261: the form\'s Kind starts from the item\'s Ancestry category - a document as a document, a photo as a photo', async () => {
  const clip = '5eed0000-1234-4abc-8def-0123456789ab';
  const url = 'https://www.ancestry.com/mediaui-viewer/collection/90003/tree/90000001/person/90000002/media/' + clip;
  let r = await loadPage({ url, tree: parse(SAMPLE('ancestry-media-clipping')), fetch: ancestryMedia() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.ancestryPhoto, true);
  assert.strictEqual(r.prefill.sourceType, 'newspaper');
  r = await loadPage({ url: SHARED, tree: parse(SAMPLE('ancestry-media-panel')), fetch: ancestryMedia() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.sourceType, 'photo');
  r = await loadPage({ url: SHARED, tree: parse(SAMPLE('ancestry-media-photo')), fetch: ancestryMedia() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.sourceType, 'photo');
});

test('PR #258 review: on a shared photo, the form starts from its Details - linked people as names to tick', async () => {
  const r = await loadPage({ url: SHARED + '?hid=h1', tree: parse(SAMPLE('ancestry-media-photo')), fetch: ancestryMedia() })
    .ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.title, 'Thomas and Margaret Hartley at the Fairview farm, about 1925');
  assert.strictEqual(r.prefill.sourceDate, '1925~');
  assert.deepStrictEqual(r.prefill.people, ['Thomas Hartley', 'Margaret Hartley']);
});

// ── a shared item whose file is a PDF (issue #901) ───────────────────────────
// tests/fixtures/capture-samples/ancestry-media-pdf.html: the viewer draws a
// scanned will on a <canvas>, with no <img> of it. The page fetched the PDF
// itself; its address is in the page's own requests (performance entries).

const PDF_ID = 'd0c5d0c5-1234-4abc-8def-0123456789ab';
const PDF_PAGE = 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/' + PDF_ID;
const PDF_STREAM = 'https://www.ancestry.com/api/media/retrieval/v2/stream/namespaces/4242/media/' + PDF_ID +
  '.pdf?client=trees-mediaservice&filename=will-page-1.pdf';
const PDF_INFO = 'https://www.ancestry.com/api/media/viewer/api/trees/90000001/media/' + PDF_ID;
const PDF_BYTES = Buffer.from('%PDF-1.4\n% fictional will of Thomas Hartley\n%%EOF\n', 'latin1');
const pdfAnswer = (bytes = PDF_BYTES, type = 'application/pdf') => ({ ok: true, status: 200, headers: { get: () => type },
  blob: async () => new Blob([bytes], { type }) });

test('#901: a shared PDF is read as a document and fetched as the PDF the page itself fetched', async () => {
  const page = loadPage({ url: PDF_PAGE + '?hid=h1', tree: parse(SAMPLE('ancestry-media-pdf')),
    resources: ['https://www.ancestry.com/cs/logo.svg', PDF_INFO, PDF_STREAM],
    fetch: ancestryMedia({ [PDF_STREAM]: pdfAnswer() }) });
  const pre = await page.ask({ action: 'prefill' });
  assert.strictEqual(pre.prefill.ancestryPhoto, true);
  assert.strictEqual(pre.prefill.sourceType, 'other', 'a PDF is filed as a document');
  assert.strictEqual(pre.prefill.ancestryPhotoNotReady, null);
  const info = await page.ask({ action: 'ancestryPhotoInfo' });
  assert.strictEqual(info.ok, true, info.error);
  assert.strictEqual(info.media.imageUrl, PDF_STREAM);
  assert.strictEqual(info.media.pdf, true);
  assert.strictEqual(page.calls.length, 0, 'reading the item asks nothing of the network');
  const got = await page.ask({ action: 'ancestryPhoto', mediaId: PDF_ID });
  assert.strictEqual(got.ok, true, got.error);
  assert.strictEqual(got.ext, 'pdf');
  assert.strictEqual(got.contentType, 'application/pdf');
  assert.strictEqual(got.pdf, true);
  assert.ok(Buffer.from(got.base64, 'base64').equals(PDF_BYTES), 'the PDF is kept byte for byte');
  assert.deepStrictEqual(page.calls.map((c) => [c.url, c.init.credentials]), [[PDF_STREAM, 'include']]);
  // Ancestry labels it only as bytes: the file's own start says it is a PDF.
  const octet = loadPage({ url: PDF_PAGE, tree: parse(SAMPLE('ancestry-media-pdf')), resources: [PDF_STREAM],
    fetch: ancestryMedia({ [PDF_STREAM]: pdfAnswer(PDF_BYTES, 'application/octet-stream') }) });
  assert.strictEqual((await octet.ask({ action: 'ancestryPhoto', mediaId: PDF_ID })).ext, 'pdf');
  // A sign-in page in its place is never saved as the document.
  const html = loadPage({ url: PDF_PAGE, tree: parse(SAMPLE('ancestry-media-pdf')), resources: [PDF_STREAM],
    fetch: ancestryMedia({ [PDF_STREAM]: pdfAnswer(Buffer.from('<html>sign in</html>'), 'text/html') }) });
  const r = await html.ask({ action: 'ancestryPhoto', mediaId: PDF_ID });
  assert.strictEqual(r.ok, false);
  assert.match(r.error, /sent a page instead of the document - sign in/);
});

test('#901: with no request of the PDF on record, the viewer\'s own media-info answer names it', async () => {
  const want = 'https://www.ancestry.com/api/media/retrieval/v2/stream/namespaces/4242/media/' + PDF_ID +
    '.pdf?client=trees-mediaservice';
  const page = loadPage({ url: PDF_PAGE, tree: parse(SAMPLE('ancestry-media-pdf')), resources: [],
    fetch: ancestryMedia({
      [PDF_INFO]: { ok: true, status: 200, headers: { get: () => 'application/json' },
        text: async () => JSON.stringify({ id: PDF_ID, namespace: 4242, mimeType: 'application/pdf' }) },
      [want]: pdfAnswer(),
    }) });
  const got = await page.ask({ action: 'ancestryPhoto', mediaId: PDF_ID });
  assert.strictEqual(got.ok, true, got.error);
  assert.strictEqual(got.ext, 'pdf');
  assert.deepStrictEqual(page.calls.map((c) => [c.url, c.init.credentials]), [[PDF_INFO, 'include'], [want, 'include']]);
});

test('#901: a document the page draws whose file cannot be found says so - never "wait until it shows"', async () => {
  // No performance entries at all (an older browser), and the media-info call answers nothing useful.
  for (const resources of [undefined, []]) {
    const page = loadPage({ url: PDF_PAGE, tree: parse(SAMPLE('ancestry-media-pdf')), resources, fetch: ancestryMedia() });
    const r = await page.ask({ action: 'ancestryPhoto', mediaId: PDF_ID });
    assert.strictEqual(r.ok, false);
    assert.strictEqual(r.transient, undefined, 'waiting does not help');
    assert.strictEqual(r.document, true);
    assert.match(r.error, /is a document/);
    assert.match(r.error, /its file could not be found on the page/);
    assert.doesNotMatch(r.error, /has not appeared|wait until/);
    // Only Ancestry's own site was asked.
    assert.ok(page.calls.every((c) => c.url.startsWith('https://www.ancestry.com/api/media/viewer/')), page.calls);
  }
});

test('PR #919 review: when Ancestry asks to slow down, is busy, or signs her out during the PDF lookup, the capture says so', async () => {
  const PDF_INFO_V2 = 'https://www.ancestry.com/api/media/viewer/v2/trees/90000001/media?id=' + PDF_ID;
  const ask = async (answer) => {
    const page = loadPage({ url: PDF_PAGE, tree: parse(SAMPLE('ancestry-media-pdf')), resources: [],
      fetch: async (url) => {
        if (url === PDF_INFO) return answer();
        if (url === PDF_INFO_V2) return { ok: true, status: 200, headers: { get: () => 'application/json' },
          text: async () => '{}' };
        return { ok: false, status: 404, headers: { get: () => 'text/html' } };
      } });
    return { r: await page.ask({ action: 'ancestryPhoto', mediaId: PDF_ID }), page };
  };
  // Slow down: said as the image fetch says it, and nothing more is asked.
  let { r, page } = await ask(() => ({ ok: false, status: 429, headers: { get: () => 'text/html' } }));
  assert.deepStrictEqual([r.ok, r.status, r.slowDown, r.transient], [false, 429, true, true]);
  assert.match(r.error, /would not hand over the document \(HTTP 429\)/);
  assert.strictEqual(r.document, undefined);
  assert.deepStrictEqual(page.calls.map((c) => c.url), [PDF_INFO], 'no second request after a 429');
  ({ r, page } = await ask(() => ({ ok: false, status: 503, headers: { get: () => 'text/html' } })));
  assert.deepStrictEqual([r.status, r.slowDown, r.transient], [503, true, true]);
  assert.match(r.error, /HTTP 503/);
  assert.deepStrictEqual(page.calls.map((c) => c.url), [PDF_INFO]);
  // Signed out: the sign-in words the batch stops on.
  ({ r, page } = await ask(() => ({ ok: false, status: 401, headers: { get: () => 'text/html' } })));
  assert.deepStrictEqual([r.status, r.slowDown, r.transient], [401, false, true]);
  assert.match(r.error, /refused the document \(HTTP 401\) - sign in/);
  assert.deepStrictEqual(page.calls.map((c) => c.url), [PDF_INFO]);
  // The connection broke off.
  ({ r, page } = await ask(() => { throw new TypeError('Failed to fetch'); }));
  assert.strictEqual(r.transient, true);
  assert.match(r.error, /connection broke off/);
  assert.doesNotMatch(r.error, /could not be found/);
  // Both answered, neither names a PDF: only then is the file "not found".
  ({ r, page } = await ask(() => ({ ok: true, status: 200, headers: { get: () => 'application/json' },
    text: async () => JSON.stringify({ id: PDF_ID }) })));
  assert.strictEqual(r.document, true);
  assert.match(r.error, /its file could not be found on the page/);
  assert.deepStrictEqual(page.calls.map((c) => c.url), [PDF_INFO, PDF_INFO_V2]);
});

test('#901 audit: a photo still loading on a page with a small canvas in its header is a photo on its way', async () => {
  const raw = SAMPLE('ancestry-media-photo').replace(new RegExp('<img[^>]*' + MEDIA + '[^>]*>', 'g'), '')
    .replace('<nav>', '<nav><canvas width="1" height="1"></canvas>');
  const page = loadPage({ url: SHARED, tree: parse(raw), resources: [], fetch: ancestryMedia() });
  const pre = await page.ask({ action: 'prefill' });
  assert.strictEqual(pre.prefill.sourceType, 'photo');
  const info = await page.ask({ action: 'ancestryPhotoInfo' });
  assert.strictEqual(info.media.pdf, undefined);
  const r = await page.ask({ action: 'ancestryPhoto', mediaId: MEDIA });
  assert.strictEqual(r.transient, true);
  assert.match(r.error, /has not appeared on the page yet/);
  assert.strictEqual(page.calls.length, 0, 'no media-info call for a photo');
});

// ── WikiTree ──────────────────────────────────────────────────────────────────
const WT_API = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures',
  'capture-samples', 'wikitree-api.json'), 'utf8'));
const WT_PROFILE = 'https://www.wikitree.com/wiki/Hartley-6084';

// WikiTree as the fixtures answer it: `profile` is the getProfile answer for
// the page, `files` the held files' own pages by address.
function wikitree({ profile = WT_API.profile, photos = WT_API.photos, files = {}, apiDown = false } = {}) {
  return async (url) => {
    const j = (x) => ({ ok: true, status: 200, text: async () => JSON.stringify(x) });
    if (url.startsWith('https://api.wikitree.com/')) {
      if (apiDown) throw new TypeError('Failed to fetch');
      const q = new URL(url).searchParams;
      if (q.get('action') === 'getPhotos') return j(photos);
      if (/^Space:/.test(q.get('key'))) return j(WT_API.space);
      return j(profile);
    }
    if (files[url]) return { ok: true, status: 200, text: async () => files[url] };
    return { ok: false, status: 404, text: async () => '' };
  };
}

test('a WikiTree profile is read from WikiTree\'s public data service, once, with no login', async () => {
  const page = loadPage({ url: WT_PROFILE, cookie: 'wikitree_session=SECRET-WT', tree: parse(SAMPLE('wikitree-profile')),
    fetch: wikitree() });
  const r = await page.ask({ action: 'prefill' });
  assert.strictEqual(r.prefill.wikitreePage, true);
  assert.strictEqual(r.prefill.recipeHint, 'wikitree');
  const info = await page.ask({ action: 'wikitreeInfo', today: '2026-11-24' });
  assert.strictEqual(info.ok, true, info.error);
  assert.strictEqual(info.via, 'api');
  assert.strictEqual(info.record.wikitreeId, 'Hartley-6084');
  assert.strictEqual(info.sources.length, 4);
  assert.strictEqual(info.citation, 'WikiTree, "Calvin Hartley (Hartley-6084)," (' + WT_PROFILE +
    ' : last edited 2023-05-26; accessed 2026-11-24).');
  // The page shows no photos (data-photo-total="0"), so they are not asked for.
  assert.deepStrictEqual(page.calls.map((c) => new URL(c.url).searchParams.get('action')), ['getProfile']);
  for (const c of page.calls) {
    assert.strictEqual(c.init.credentials, 'omit');
    assert.strictEqual(c.auth, false);
  }
});

test('when WikiTree\'s data service does not answer, or refuses, the page itself is read', async () => {
  const page = loadPage({ url: WT_PROFILE, tree: parse(SAMPLE('wikitree-profile')), fetch: wikitree({ apiDown: true }) });
  const info = await page.ask({ action: 'wikitreeInfo', today: '2026-11-24' });
  assert.strictEqual(info.ok, true, info.error);
  assert.strictEqual(info.via, 'page');
  assert.match(info.apiError, /did not answer/);
  assert.strictEqual(info.record.name, 'Calvin Hartley');
  assert.deepStrictEqual(info.record.spouses.map((s) => s.wikitreeId), ['Cole-1234', 'Reed-12']);
  assert.strictEqual(info.sources.length, 4);
  const refused = await loadPage({ url: WT_PROFILE, tree: parse(SAMPLE('wikitree-profile')),
    fetch: wikitree({ profile: WT_API.refused }) }).ask({ action: 'wikitreeInfo', today: '2026-11-24' });
  assert.strictEqual(refused.via, 'page');
  assert.match(refused.apiError, /Permission denied/);
});

test('each file WikiTree holds for a cited source: its own page read once, a Space page by the API, nothing off-site', async () => {
  const profile = JSON.parse(JSON.stringify(WT_API.profile));
  profile[0].profile.bio = [
    '== Sources ==',
    '* Marriage: [https://www.wikitree.com/photo/jpg/Hartley-6084-2 image]',
    '* Bible: [[Space:Hartley_Family_Bible]]',
    '* Probate: https://www.ancestry.com/discoveryui-content/view/123:9071',
    '* Deed: https://www.wikitree.com/photo/pdf/Hartley-Deed-1',
  ].join('\n');
  const page = loadPage({ url: WT_PROFILE, tree: parse(SAMPLE('wikitree-profile')),
    fetch: wikitree({ profile, files: { 'https://www.wikitree.com/photo/jpg/Hartley-6084-2': SAMPLE('wikitree-photo-page') } }) });
  const info = await page.ask({ action: 'wikitreeInfo', today: '2026-11-24' });
  assert.strictEqual(info.ok, true, info.error);
  assert.deepStrictEqual(info.hosted.map((h) => [h.n, h.kind, h.caption, h.originalUrl, h.error || null]), [
    [1, 'file', 'Hartley-Cole marriage record, Fairview', 'https://www.wikitree.com/photo.php/7/7a/Hartley-6084-2.jpg', null],
    [2, 'space', 'Hartley Family Bible', null, null],
    [3, 'file', null, null, 'WikiTree did not show the file’s page (HTTP 404)'],
  ]);
  assert.match(info.hosted[1].text, /Calvin Hartley born 12 March 1842/);
  const asked = page.calls.map((c) => c.url);
  assert.ok(!asked.some((u) => /ancestry\.com/.test(u)), 'a source on another site is never fetched');
  assert.deepStrictEqual(asked.filter((u) => /www\.wikitree\.com/.test(u)), [
    'https://www.wikitree.com/photo/jpg/Hartley-6084-2', 'https://www.wikitree.com/photo/pdf/Hartley-Deed-1']);
  for (const c of page.calls) assert.strictEqual(c.init.credentials, 'omit');
});

test('more than 10 files WikiTree holds: only the first 10 are read, and the total is said', async () => {
  const profile = JSON.parse(JSON.stringify(WT_API.profile));
  profile[0].profile.bio = '== Sources ==\n' + Array.from({ length: 13 }, (_, i) =>
    '* https://www.wikitree.com/photo/jpg/Hartley-Ledger-' + (i + 1)).join('\n');
  const page = loadPage({ url: WT_PROFILE, tree: parse(SAMPLE('wikitree-profile')), fetch: wikitree({ profile }) });
  const info = await page.ask({ action: 'wikitreeInfo', today: '2026-11-24' });
  assert.strictEqual(info.hosted.length, 10);
  assert.strictEqual(info.hostedTotal, 13);
  assert.strictEqual(page.calls.filter((c) => /\/photo\/jpg\//.test(c.url)).length, 10);
});

test('a WikiTree page that is not a profile or free-space page is refused before any request', async () => {
  const page = loadPage({ url: 'https://www.wikitree.com/wiki/Category:Fairview', fetch: wikitree() });
  const info = await page.ask({ action: 'wikitreeInfo', today: '2026-11-24' });
  assert.strictEqual(info.ok, false);
  assert.strictEqual(page.calls.length, 0);
});

// Review of #512: when WikiTree says "slow down" on one cited file's page, the
// rest are not asked for, and the panel is told so it backs off too.
test('a "slow down" from WikiTree on a cited file stops the rest and is passed on', async () => {
  const profile = JSON.parse(JSON.stringify(WT_API.profile));
  profile[0].profile.bio = '== Sources ==\n' + Array.from({ length: 5 }, (_, i) =>
    '* https://www.wikitree.com/photo/jpg/Hartley-Ledger-' + (i + 1)).join('\n');
  const inner = wikitree({ profile });
  const busy = { ok: false, status: 429, text: async () => '' };
  const page = loadPage({ url: WT_PROFILE, tree: parse(SAMPLE('wikitree-profile')),
    fetch: async (url, init) => (/\/photo\/jpg\//.test(url) ? busy : inner(url, init)) });
  const info = await page.ask({ action: 'wikitreeInfo', today: '2026-11-24' });
  assert.strictEqual(info.ok, true, info.error);
  assert.strictEqual(info.slowDown, true);
  assert.strictEqual(page.calls.filter((c) => /\/photo\/jpg\//.test(c.url)).length, 1);
  assert.strictEqual(info.hosted.length, 5);
  assert.match(info.hosted[0].error, /HTTP 429/);
  assert.ok(info.hosted.slice(1).every((h) => /slow down/.test(h.error)), JSON.stringify(info.hosted));
});

test('a "slow down" on the profile itself: the page is read instead, nothing more is asked, and the panel is told', async () => {
  const page = loadPage({ url: WT_PROFILE, tree: parse(SAMPLE('wikitree-profile')),
    fetch: async () => ({ ok: false, status: 429, text: async () => '' }) });
  const info = await page.ask({ action: 'wikitreeInfo', today: '2026-11-24' });
  assert.strictEqual(info.ok, true, info.error);
  assert.strictEqual(info.via, 'page');
  assert.strictEqual(info.slowDown, true);
  assert.strictEqual(page.calls.length, 1);
});
