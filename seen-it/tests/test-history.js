// test-history.js - the browser-history import: the records he opened on
// Newspapers.com, Ancestry, FamilySearch and Find a Grave before Seen It was
// installed count as seen, under the very key a live visit records, and never
// twice. Fictional Hartley family data only.
const test = require('node:test');
const assert = require('node:assert');
const { load } = require('./harness.js');
const { loadContentScript } = require('./contentharness.js');
const SeenItKeys = require('../sitekeys.js');

const MIN = 60 * 1000;
const DAY = 24 * 60 * MIN;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

// One record page on each site, as the address bar shows it.
const PAGES = [
  { url: 'https://www.ancestry.com/search/collections/6742/records/4321?tid=111', key: 'rec:6742:4321' },
  { url: 'https://www.ancestry.com/discoveryui-content/view/4322:6742?ssrc=pt', key: 'rec:6742:4322' },
  { url: 'https://www.ancestry.com/interactive/1001/img_0042/4323', key: 'rec:1001:4323' },
  { url: 'https://www.ancestry.com/imageviewer/collections/6742/images/4313611_00123', key: 'img:6742:4313611_00123' },
  { url: 'https://www.ancestry.com/mediaui-viewer/tree/333/person/444/media/ABCDEF01-2222-4333-8444-ABCDEFABCDEF',
    key: 'med:abcdef01-2222-4333-8444-abcdefabcdef' },
  { url: 'https://www.familysearch.org/ark:/61903/1:1:abcd-123?lang=en', key: 'fsrec:ABCD-123' },
  { url: 'https://www.familysearch.org/ark:/61903/3:1:3q9m-csq1-9s1d', key: 'fsimg:3Q9M-CSQ1-9S1D' },
  { url: 'https://www.findagrave.com/memorial/5505/thomas-hartley', key: 'fag:5505' },
  { url: 'https://www.findagrave.com/memorial/5505/thomas-hartley/photo', key: 'fag:5505' },
];

// Addresses on those sites, or near them, that are not a record Seen It counts.
const OTHERS = [
  'https://www.ancestry.com/family-trees/111/people/222/hints',
  'https://www.ancestry.com/search/?name=Thomas_Hartley',
  'http://www.findagrave.com/memorial/5506/margaret-hartley',
  'https://www.findagrave.com/cemetery/77/hartley-family-cemetery',
  'https://www.familysearch.org/tree/person/details/ABCD-12X',
  'https://www.ancestry.co.uk/search/collections/6742/records/4399',
  'https://example.org/findagrave.com/memorial/5507',
  'not an address',
];

// A pretend history: the search returns every address containing the text
// (Chrome's own search is looser, so the import must filter anyway).
function fakeHistory(h, visitsByUrl) {
  const searched = [];
  const visited = [];
  h.chrome.history.search = async ({ text }) => {
    searched.push(text);
    return Object.keys(visitsByUrl).filter((u) => u.includes(text) || u === 'not an address').map((url) => ({ url }));
  };
  h.chrome.history.getVisits = async ({ url }) => {
    visited.push(url);
    return (visitsByUrl[url] || []).map((visitTime) => ({ visitTime }));
  };
  return { searched, visited };
}

test('each site: a history address gives the key a live visit to that page records', async () => {
  const sites = [
    { file: 'content-ancestry.js', origin: 'https://www.ancestry.com', paths: ['/search/collections/6742/records/4321', '/discoveryui-content/view/4322:6742', '/imageviewer/collections/6742/images/4313611_00123'] },
    { file: 'content-familysearch.js', origin: 'https://www.familysearch.org', paths: ['/ark:/61903/1:1:ABCD-123', '/ark:/61903/3:1:3Q9M-CSQ1-9S1D'] },
    { file: 'content-findagrave.js', origin: 'https://www.findagrave.com', paths: ['/memorial/5505/thomas-hartley'] },
  ];
  const runs = [];
  for (const s of sites) {
    for (const pathname of s.paths) {
      runs.push((async () => {
        const page = loadContentScript(s.file, { pathname, origin: s.origin });
        try {
          await wait(1700); // the content scripts send the look 1.5 s after the page settles
          const live = page.sent.filter((m) => m.type === 'ancLook').map((m) => m.key);
          assert.deepStrictEqual(live, [SeenItKeys.keyFromUrl(s.origin + pathname)], s.origin + pathname);
        } finally {
          page.stop();
        }
      })());
    }
  }
  await Promise.all(runs);
});

test('history addresses map to their records; anything else is ignored', () => {
  for (const p of PAGES) assert.strictEqual(SeenItKeys.keyFromUrl(p.url), p.key, p.url);
  for (const u of OTHERS) assert.strictEqual(SeenItKeys.keyFromUrl(u), null, u);
});

test('the import marks each site\'s records seen, reads only their addresses, and a re-import adds nothing', async () => {
  const h = load();
  const t0 = Date.now() - 10 * DAY;
  const visits = {};
  PAGES.forEach((p, i) => { visits[p.url] = [t0 + i * DAY, t0 + i * DAY + 5 * MIN]; }); // one sitting each
  for (const u of OTHERS) visits[u] = [t0];
  visits['https://www.newspapers.com/image/101/'] = [t0, t0 + 2 * DAY];
  const seen = fakeHistory(h, visits);

  const r = await h.send({ type: 'importHistory' });
  assert.ok(r.ok, JSON.stringify(r));
  assert.strictEqual(r.pages, 1);
  assert.strictEqual(r.records, new Set(PAGES.map((p) => p.key)).size);

  // only record-page searches, and no other address's visits were read
  for (const text of seen.searched) {
    assert.ok(text === 'newspapers.com/image/' || SeenItKeys.HISTORY_SEARCHES.includes(text), text);
  }
  for (const u of OTHERS) assert.ok(!seen.visited.includes(u), 'read the visits of ' + u);

  const { anc, views } = await h.local.get(['anc', 'views']);
  assert.deepStrictEqual(Object.keys(anc).sort(), [...new Set(PAGES.map((p) => p.key))].sort());
  assert.strictEqual(anc['rec:6742:4321'].t.length, 1, 'two visits in one sitting counted twice');
  // the memorial's main page and its photo page, on different days: two looks
  assert.strictEqual(anc['fag:5505'].t.length, 2);
  assert.strictEqual(views['101'].t.length, 2);

  const again = await h.send({ type: 'importHistory' });
  assert.ok(again.ok);
  const after = await h.local.get(['anc', 'views']);
  assert.deepStrictEqual(after.anc, anc, 'a second import changed the counts');
  assert.deepStrictEqual(after.views, views);
});

test('a visit already counted live is not counted again from history', async () => {
  const h = load();
  const when = Date.now() - 2 * DAY;
  // he opened the memorial with Seen It running: the live look lands 1.5 s
  // after the page, which is the time history keeps for the visit
  await h.context.recordAncLook('fag:5505', when + 1500, { name: 'Thomas Hartley' });
  await h.context.recordAncLook('rec:6742:4321', when + 1500, null);
  fakeHistory(h, {
    'https://www.findagrave.com/memorial/5505/thomas-hartley': [when],
    'https://www.ancestry.com/search/collections/6742/records/4321': [when, when + 3 * DAY / 2],
  });
  assert.ok((await h.send({ type: 'importHistory' })).ok);
  const { anc } = await h.local.get('anc');
  assert.strictEqual(anc['fag:5505'].t.length, 1, 'the live look and its history visit counted as two');
  assert.strictEqual(anc['fag:5505'].name, 'Thomas Hartley', 'the import dropped what the live look learned');
  // a second, later sitting that only history knows of is one more look
  assert.strictEqual(anc['rec:6742:4321'].t.length, 2);
  // and a live look after the import, in the same sitting as the last visit, adds nothing
  await h.context.recordAncLook('rec:6742:4321', when + 3 * DAY / 2 + 2 * MIN, null);
  assert.strictEqual((await h.local.get('anc')).anc['rec:6742:4321'].t.length, 2);
});
