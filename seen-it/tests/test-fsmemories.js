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
  querySelector: (s) => (/aside/.test(s) ? { querySelectorAll: () => [] } : null),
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
  assert.deepStrictEqual(M.drawnItem(pageWith(dialog('The barn', 'TH-1', 'TH-1'))), { title: 'The barn', stored: 'TH-1', words: '', file: '', changing: false });
  assert.deepStrictEqual(M.drawnItem(pageWith(dialog('The barn', 'TH-1', 'TH-2'))), { title: 'The barn', stored: null, words: '', file: '', changing: true });
});

const at = (title, stored = null, more = {}) => ({ title, stored, words: '', file: stored ? 'scan.jpg' : 'story.txt', changing: false, ...more });
// Two stories both called "Obituary", told apart by their words alone.
const STORY = 'Calvin raised the barn at Fairview in 1874 with every neighbour on the ropes';
const OTHER = 'Ethel kept the school at Fairview for thirty years and taught half the town';
const ask = (t, id, when, heard = when + 200) => t.request(API + id + '/tags', when, heard);

test('over the list, the number is the one the page asked about as the item opened', () => {
  const t = M.createTracker();
  t.look(LIST, null, 1000);
  assert.strictEqual(t.open(1000), null);
  t.look(LIST, at('A'), 5000);
  ask(t, 1, 4990);
  t.look(LIST, at('A'), 5300);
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
  t.look(LIST, { ...at('A'), changing: true }, 60500);
  t.look(LIST, at('A', 'TH-2'), 61000);
  assert.strictEqual(t.open(65000), null);
  ask(t, 2, 60400, 65100);
  t.look(LIST, at('A', 'TH-2'), 65100);
  assert.strictEqual(t.open(66200), '2');
});

test('two stories with the same title: the first one\'s number never shows for the second', () => {
  const t = M.createTracker();
  const story = (words) => at('Obituary', null, { words });
  t.look(LIST, null, 1000);
  t.look(LIST, story(STORY), 5000);
  ask(t, 1, 5002);
  t.look(LIST, story(STORY), 9000);
  assert.strictEqual(t.open(9000), '1');
  t.look(LIST, story(''), 9500); // the words go before the next ones come
  t.look(LIST, story(OTHER), 9600);
  for (const now of [9600, 11000, 30000]) assert.strictEqual(t.open(now), null);
  ask(t, 2, 9501, 30000);
  assert.strictEqual(t.open(31100), '2');
  // the same words growing as they are drawn are the same story
  t.look(LIST, story(OTHER + ' to read'), 32000);
  assert.strictEqual(t.open(32000), '2');
});

test('the page may ask, change something else, and only then draw the item', () => {
  const t = M.createTracker();
  t.look(LIST, null, 1000);
  ask(t, 1, 2000);
  t.look(LIST, null, 2100);
  t.look(LIST, at('A'), 2200);
  assert.strictEqual(t.open(3400), '1');
});

test('paging quickly, or closing and opening another, never brings the last number along', () => {
  const t = M.createTracker();
  t.look(LIST, null, 1000);
  t.look(LIST, at('A', 'TH-1'), 1100);
  ask(t, 1, 1102);
  t.look(LIST, at('A', 'TH-1'), 1150);
  t.look(LIST, at('B', 'TH-2'), 1600);
  for (const now of [1700, 2700, 9000]) assert.strictEqual(t.open(now), null);
  t.look(LIST, at('B', 'TH-2'), 1650);
  t.look(LIST, null, 1900);
  t.look(LIST, at('C', 'TH-3'), 2000);
  ask(t, 2, 1601, 3500); // the answer about B comes while C is open
  assert.strictEqual(t.open(5000), null);
  ask(t, 1, 5100); // asked again: A is open after all
  assert.strictEqual(t.open(6400), '1');
});

test('from a photo to a story of the same title, or back, is a change', () => {
  const photo = at('The barn', 'TH-1', { file: '' });
  const story = at('The barn', null, { words: STORY, file: '' });
  for (const [first, second] of [[photo, story], [story, photo]]) {
    const t = M.createTracker();
    t.look(LIST, null, 1000);
    t.look(LIST, first, 5000);
    ask(t, 1, 5001);
    t.look(LIST, first, 7000);
    assert.strictEqual(t.open(7000), '1');
    t.look(LIST, second, 8000);
    assert.strictEqual(t.open(9500), null);
  }
});

test('the panel\'s words may change after the picture: still the same item', () => {
  const t = M.createTracker();
  t.look(LIST, null, 1000);
  t.look(LIST, at('A', 'TH-1'), 5000);
  ask(t, 1, 5001);
  t.look(LIST, at('A', 'TH-1'), 6000);
  t.look(LIST, at('A', null, { file: 'scan.jpg' }), 9000);
  ask(t, 2, 8999);
  t.look(LIST, at('A', 'TH-2'), 9300);
  t.look(LIST, at('B', 'TH-2', { file: 'barn.jpg' }), 9800);
  assert.strictEqual(t.open(10900), '2');
});

test('over the list, an item with nothing to notice a change by is never named', () => {
  const t = M.createTracker();
  t.look(LIST, null, 1000);
  t.look(LIST, at('Obituary', null, { file: '' }), 5000);
  ask(t, 1, 5001);
  assert.strictEqual(t.open(9000), null);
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
    await wait(requests.length ? 500 : 50); // an item is opened once the page is there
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
  const story = Object.assign(dialog('A story'), { childNodes: [{ nodeType: 3, nodeValue: STORY }] });
  r = await open(LIST, { known: { 'fsmem:55503': FILED }, dialogs: [story], requests: [55503], ms: 2400 });
  assert.deepStrictEqual(pillsOf(r.badge), ['📚 In archive · ' + SID]);
  r = await open(LIST, { known: { 'fsmem:55503': FILED }, dialogs: [story], ms: 2400 });
  assert.strictEqual(r.badge, null, 'no number: nothing is said');
});

test('pressing Next drops the number at once, before the page has changed', async () => {
  const button = { closest: () => ({ getAttribute: () => 'Next' }) };
  const page = loadContentScript('content-familysearch.js', {
    pathname: ITEM, origin: 'https://www.familysearch.org', storage: { settings: { advanced: true }, known: { 'fsmem:55501': FILED } },
    querySelectorAll: (s) => (/dialog/.test(s) ? [dialog('Obituary')] : []),
  });
  try {
    await wait(700);
    assert.ok(byId(page, 'nsi-anc-badge'));
    for (const fn of page.listeners.click || []) fn({ target: button });
    assert.strictEqual(byId(page, 'nsi-anc-badge'), null);
    await wait(1200);
    assert.strictEqual(byId(page, 'nsi-anc-badge'), null);
  } finally {
    page.stop();
  }
});

test('an item changed on the page loses the last one\'s badge at once', async () => {
  let drawn = [dialog('The barn', 'TH-1')];
  const page = loadContentScript('content-familysearch.js', {
    pathname: LIST, origin: 'https://www.familysearch.org', storage: { settings: { advanced: true }, known: { 'fsmem:55501': { ...FILED, picture: 'TH-1' } } },
    querySelectorAll: (s) => (/dialog/.test(s) ? drawn : []),
  });
  try {
    await wait(600);
    assert.ok(byId(page, 'nsi-anc-badge'));
    drawn = [dialog('The barn', 'TH-2')];
    page.fireMutation();
    assert.strictEqual(byId(page, 'nsi-anc-badge'), null);
  } finally {
    page.stop();
  }
});

test('the words and file name of the open item are read, without its panel, buttons and headings', () => {
  const text = (s) => ({ nodeType: 3, nodeValue: s });
  const el = (tagName, ...childNodes) => ({ nodeType: 1, tagName, childNodes, textContent: childNodes.map((c) => c.nodeValue || '').join(''), getAttribute: () => null });
  const d = dialog('Obituary');
  const aside = Object.assign(el('ASIDE', text('Contributed By colecousin')), {
    querySelectorAll: () => [el('STRONG', text('Title')), el('P', text('Obituary')), el('STRONG', text('Upload File Name')), el('P', text('story.txt'))] });
  d.querySelector = () => aside;
  d.childNodes = [el('HEADER', text('Obituary')), el('DIV', el('H2', text('Obituary')), el('P', text(STORY)), el('BUTTON', text('More'))), aside];
  const got = M.drawnItem(pageWith(d));
  assert.strictEqual(got.words, STORY.replace(/ /g, ''));
  assert.strictEqual(got.file, 'story.txt');
  d.childNodes = [el('P', text('Loading'))];
  assert.strictEqual(M.drawnItem(pageWith(d)).words, '', 'a few words are no sign of a story');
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
  assert.deepStrictEqual(await on({ ...held, newestNotFiled: true }, 'Collaborate (31)'), [saved + ', newest copy not filed']);
  const r = await open('/en/tree/person/details/KWCB-X7M', { known: { 'fscollab:KWCB-X7M': { ...held, newestNotFiled: true } } });
  assert.strictEqual(r.person.children[0].children[0].title, 'The newest copy of the notes and discussions on this person\'s Collaborate tab ' +
    'is captured into the inbox, waiting to be filed. An earlier copy is in the family archive as ' + SID + '.');
  // held, but known only by its address: no day and no numbers are claimed
  assert.deepStrictEqual(await on(FILED, 'Collaborate (34)'), ['📚 Collaborate saved']);
  assert.strictEqual((await open('/en/tree/person/details/KWCB-X7N', { known: { 'fscollab:KWCB-X7M': held } })).person, null);
});
