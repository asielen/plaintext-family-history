// test-fsmemories.js - FamilySearch Memories and Collaborate: which item is
// open, which pictures in the list are held, and what the Collaborate tab says.
// Invented people and numbers; the page's shape is that of saved pages.
const test = require('node:test');
const assert = require('node:assert');
const { loadContentScript, fakeElement } = require('./contentharness.js');
const M = require('../fsmemories.js');

const SID = 's-aaaaaaaaa1';
const LIST = '/en/tree/person/memories/KWCB-X7M';
const ITEM = '/memories/memory/55501';
const API = 'https://www.familysearch.org/service/memories/manager/artifacts/';
const STORE = 'https://sg30p0.familysearch.org/service/records/storage/';
const thumbUrl = (name) => STORE + 'dascloud/patron/v2/' + name + '/thumbMobile.jpg?ctx=ArtCtxPublic';
const tileUrl = (name) => STORE + 'deepzoomcloud/dzpatron/v1/' + name + '/image_files/9/0_0.jpg?ctx=ArtCtxPublic';
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const img = (src) => Object.assign(fakeElement('img'), { getAttribute: (n) => (n === 'src' ? src : null) });
// An item open over the page: a dialog with its details and the pieces of its picture.
const dialog = (title, ...names) => Object.assign(fakeElement('div'), {
  getAttribute: (n) => (n === 'aria-label' ? title : null),
  querySelector: (s) => (/aside/.test(s) ? {} : null),
  querySelectorAll: (s) => (s === 'img' ? names.map((n) => img(tileUrl(n))) : []),
});
const pageWith = (...dialogs) => ({ querySelector: () => null, querySelectorAll: (s) => (/dialog/.test(s) ? dialogs : []) });

test('an item address and a Memories list are told from other pages', () => {
  for (const p of [ITEM, '/en' + ITEM, ITEM + '/']) assert.strictEqual(M.memoryIdFromPath(p), '55501');
  for (const p of [LIST, '/memories/memory/', '/photos/memories/memory/5']) assert.strictEqual(M.memoryIdFromPath(p), null);
  assert.ok(M.isMemoriesList(LIST) && M.isMemoriesList('/tree/person/memories/KWCB-X7M'));
  assert.ok(!M.isMemoriesList(LIST.replace('memories', 'details')) && !M.isMemoriesList(ITEM));
});

test('a thumbnail and the open picture name the same stored file, on FamilySearch only', () => {
  assert.strictEqual(M.storageName(thumbUrl('TH-1-2-3-4'), 'file'), 'TH-1-2-3-4');
  assert.strictEqual(M.storageName(tileUrl('TH-1-2-3-4'), 'tile'), 'TH-1-2-3-4');
  assert.strictEqual(M.storageName(thumbUrl('TH-1-2-3-4').replace('familysearch.org', 'familysearch.org.example.com'), 'file'), null);
  for (const s of ['', null, 'data:image/png;base64,AAAA', 'https://www.familysearch.org/icons/pdf.svg']) assert.strictEqual(M.storageName(s, 'file'), null);
});

test('what is drawn: nothing, one picture, or two while it changes', () => {
  assert.strictEqual(M.drawnItem(pageWith()), null);
  assert.deepStrictEqual(M.drawnItem(pageWith(dialog('The barn', 'TH-1', 'TH-1'))), { title: 'The barn', stored: 'TH-1', changing: false });
  assert.deepStrictEqual(M.drawnItem(pageWith(dialog('The barn', 'TH-1', 'TH-2'))), { title: 'The barn', stored: null, changing: true });
});

const at = (title, stored = null) => ({ title, stored, changing: false });
const ask = (t, id, when, heard = when + 200) => t.request(API + id + '/tags', when, heard);

test('over the list, the number is the one the page asked about as the item opened', () => {
  const t = M.createTracker();
  t.look(LIST, null, 1000);
  assert.strictEqual(t.open(1000), null);
  t.look(LIST, at('A'), 5000);
  ask(t, 1, 4990);
  assert.strictEqual(t.open(5300), null, 'not before it has settled');
  assert.strictEqual(t.open(6300), '1');
  // closed: nothing is open
  t.look(LIST, null, 20000);
  assert.strictEqual(t.open(20000), null);
  // another is opened and the page has not asked yet, or never does: never the last item's number
  t.look(LIST, at('B'), 21000);
  for (const now of [21000, 23000, 90000]) assert.strictEqual(t.open(now), null);
  ask(t, 2, 90500);
  assert.strictEqual(t.open(92000), '2');
});

test('Next: the last item\'s number is not shown for the next item', () => {
  const t = M.createTracker();
  t.look(LIST, null, 1000);
  t.look(LIST, at('A', 'TH-1'), 5000);
  ask(t, 1, 4990);
  t.look(LIST, at('A', 'TH-1'), 60000);
  assert.strictEqual(t.open(60000), '1');
  t.look(LIST, { title: 'A', stored: null, changing: true }, 60500);
  t.look(LIST, at('A', 'TH-2'), 61000);
  assert.strictEqual(t.open(65000), null);
  ask(t, 2, 60400, 65100);
  assert.strictEqual(t.open(66200), '2');
});

test('at its own address an item is known at once, until Next shows another', () => {
  const t = M.createTracker();
  t.look(ITEM, null, 1000);
  assert.strictEqual(t.open(1000), '55501');
  t.look(ITEM, at('A', 'TH-1'), 2000);
  ask(t, 55501, 1500);
  t.look(ITEM, at('A', 'TH-1'), 50000);
  assert.strictEqual(t.open(50000), '55501');
  t.look(ITEM, null, 50500); // the viewer is empty for a moment
  t.look(ITEM, at('B', 'TH-2'), 51000);
  assert.strictEqual(t.open(53000), null);
});

test('only the page\'s own questions about an item count', () => {
  const t = M.createTracker();
  t.look(LIST, null, 0);
  t.look(LIST, at('A'), 100);
  for (const u of ['https://example.com/service/memories/manager/artifacts/9/tags', API + '9/other', thumbUrl('TH-9')]) t.request(u, 90, 100);
  assert.strictEqual(t.open(5000), null);
});

const tab = (text, pid = 'KWCB-X7M') => Object.assign(fakeElement('a'), {
  textContent: text, getAttribute: () => 'https://www.familysearch.org/en/tree/person/collaborate/' + pid });
const tabs = (...list) => ({ querySelectorAll: () => list });

test('the Collaborate tab\'s count is read only from this person\'s tab', () => {
  assert.strictEqual(M.collaborateCount(tabs(tab('Collaborate'), tab('Collaborate (34)')), 'KWCB-X7M'), 34);
  assert.strictEqual(M.collaborateCount(tabs(tab('Collaborate (1,204)')), 'KWCB-X7M'), 1204);
  assert.strictEqual(M.collaborateCount(tabs(tab('Collaborate (34)', 'KWCB-X7N')), 'KWCB-X7M'), null);
  assert.strictEqual(M.collaborateCount(tabs(tab('Collaborate')), 'KWCB-X7M'), null);
});

// ── the whole content script on a page ─────────────────────────────────────
const FILED = { state: 'filed', where: 'photos', sid: SID };
const pillsOf = (box) => (box ? box.children[0].children.map((p) => p.textContent) : null);
const byId = (page, id) => page.document.body.children.find((c) => c.id === id) || null;

async function open(pathname, { known = {}, advanced = true, dialogs = [], thumbs = [], collab = [], requests = [], ms = 700 } = {}) {
  const calls = [];
  const page = loadContentScript('content-familysearch.js', {
    pathname, origin: 'https://www.familysearch.org', storage: { settings: { advanced }, known },
    querySelectorAll: (s) => (/dialog/.test(s) ? dialogs : /media-image/.test(s) ? thumbs : /collaborate-tab/.test(s) ? collab : []),
    fetch: async (url) => { calls.push(url); return { ok: false, status: 403 }; },
  });
  try {
    await wait(50);
    page.fireRequests(requests.map((id) => ({ name: API + id + '/tags', startTime: Date.now() })));
    await wait(ms);
  } finally {
    page.stop();
  }
  return { page, calls, badge: byId(page, 'nsi-anc-badge'), person: byId(page, 'nsi-anc-person') };
}

test('at its own address an item says whether the archive holds it, and FamilySearch is asked nothing', async () => {
  let r = await open(ITEM, { known: { 'fsmem:55501': FILED } });
  assert.deepStrictEqual(pillsOf(r.badge), ['📚 In archive · ' + SID]);
  assert.strictEqual(r.badge.children.length, 1, 'no look count and no mark buttons');
  assert.deepStrictEqual(r.calls, []);
  assert.deepStrictEqual(r.page.sent, []);
  r = await open(ITEM, { known: { 'fsmem:55501': { state: 'captured', where: 'inbox' } } });
  assert.deepStrictEqual(pillsOf(r.badge), ['📥 Captured, not filed']);
  r = await open(ITEM, { known: { 'fsmem:55502': FILED } });
  assert.deepStrictEqual(pillsOf(r.badge), ['○ Not in archive']);
  r = await open(ITEM, { known: { 'fsmem:55501': FILED }, advanced: false });
  assert.strictEqual(r.badge, null);
});

test('over the list, a held picture is known by itself; a story by the page\'s own question', async () => {
  let r = await open(LIST, { known: { 'fsmem:55501': { ...FILED, picture: 'TH-1' } }, dialogs: [dialog('The barn', 'TH-1')] });
  assert.deepStrictEqual(pillsOf(r.badge), ['📚 In archive · ' + SID]);
  r = await open(LIST, { known: { 'fsmem:55503': FILED }, dialogs: [dialog('A story')], requests: [55503], ms: 2400 });
  assert.deepStrictEqual(pillsOf(r.badge), ['📚 In archive · ' + SID]);
  r = await open(LIST, { known: { 'fsmem:55503': FILED }, dialogs: [dialog('A story')], ms: 2400 });
  assert.strictEqual(r.badge, null, 'no number: nothing is said');
});

test('a number whose saved picture is another one is not the item open', async () => {
  const r = await open(LIST, { known: { 'fsmem:55501': { ...FILED, picture: 'TH-1' } }, dialogs: [dialog('The barn', 'TH-2')], requests: [55501], ms: 2400 });
  assert.strictEqual(r.badge, null);
});

test('in the list only held pictures are marked, and a tile given another picture loses its mark', async () => {
  const tile = (src) => {
    const i = img(src);
    const box = fakeElement('div');
    box.appendChild(i);
    i.parentElement = box;
    i.src = src;
    i.getAttribute = () => i.src;
    return i;
  };
  const marks = (i) => i.parentElement.children.filter((c) => /nsi-thumb/.test(c.className)).map((c) => c.children[0].textContent);
  const thumbs = [tile(thumbUrl('TH-1')), tile(thumbUrl('TH-2')), tile('')];
  const page = loadContentScript('content-familysearch.js', {
    pathname: LIST, origin: 'https://www.familysearch.org',
    storage: { settings: { advanced: true }, known: { 'fsmem:55501': { ...FILED, picture: 'TH-1' }, 'fsmem:55502': FILED } },
    querySelectorAll: (s) => (/media-image/.test(s) ? thumbs : []),
  });
  try {
    await wait(600);
    assert.deepStrictEqual(thumbs.map(marks), [['📚 In archive · ' + SID], [], []]);
    thumbs[0].src = thumbUrl('TH-3');
    thumbs[1].src = thumbUrl('TH-1');
    await wait(1100);
    assert.deepStrictEqual(thumbs.map(marks), [[], ['📚 In archive · ' + SID], []]);
    page.fireChange({ settings: { newValue: { advanced: false } } });
    await wait(1100);
    assert.deepStrictEqual(thumbs.map(marks), [[], [], []]);
  } finally {
    page.stop();
  }
});

test('a saved Collaborate page says when, how many, and how many more there are now', async () => {
  const held = { ...FILED, saved: '2026-12-31', entries: 31, counted: 31 };
  const day = new Date(2026, 11, 31, 12).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
  const saved = '📚 Collaborate saved ' + day + ', 31 entries';
  const on = async (known, text, where = 'details') =>
    pillsOf((await open('/en/tree/person/' + where + '/KWCB-X7M', { known: { 'fscollab:KWCB-X7M': known }, collab: [tab(text)] })).person);
  assert.deepStrictEqual(await on(held, 'Collaborate (34)'), [saved, '3 new since']);
  assert.deepStrictEqual(await on(held, 'Collaborate (34)', 'collaborate'), [saved, '3 new since']);
  for (const text of ['Collaborate (31)', 'Collaborate (30)', 'Collaborate']) assert.deepStrictEqual(await on(held, text), [saved]);
  // two entries the capture could not read were counted then: they are not new
  assert.deepStrictEqual(await on({ ...held, entries: 29 }, 'Collaborate (31)'), [saved.replace('31 entries', '29 entries')]);
  assert.deepStrictEqual(await on({ ...held, state: 'captured' }, 'Collaborate (31)'), [saved.replace('📚', '📥') + ', not filed']);
  // held, but known only by its address: no day and no numbers are claimed
  assert.deepStrictEqual(await on(FILED, 'Collaborate (34)'), ['📚 Collaborate saved']);
  assert.strictEqual((await open('/en/tree/person/details/KWCB-X7N', { known: { 'fscollab:KWCB-X7M': held } })).person, null);
});
