// A FamilySearch person's Collaborate page: the notes and discussions other
// researchers wrote about one tree person. The reader runs on a hand-made page
// with the structure of a saved one (invented people and ids), alone, inside
// the whole content.js, and through the panel to the staged bundle.
//
// What it guards, in the human's terms:
//   - each note and discussion is saved in its writer's words, with who wrote
//     it and when, and says it is a statement and not evidence;
//   - the people who wrote them are never offered as family;
//   - the comments under a discussion are opened and saved with their writers;
//     those that do not open, and parts the page did not show, are said;
//   - a person with no notes at all has nothing to save, and is told so;
//   - a page still showing another person saves nothing;
//   - a page the archive already holds is said before Capture.
//
//   node --test browser-companion/tests/test-panel-familysearch-collaborate.js

'use strict';

const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const { openPanel, settle } = require('./panel-harness.js');
const { parse } = require('./mini-dom.js');
const { contentScript } = require('./familysearch-pages.js');
const fsr = require('../src/lib/familysearch-record.js');

const HTML = fs.readFileSync(path.join(__dirname, '..', '..', 'tests', 'fixtures', 'capture-samples',
  'familysearch-collaborate.html'), 'utf8');
const URL_EN = 'https://www.familysearch.org/en/tree/person/collaborate/KWCB-X7M';
const PLAIN = 'https://www.familysearch.org/tree/person/collaborate/KWCB-X7M';
const read = (html, href) => fsr.fsCollaborateFrom(parse(html || HTML), href || URL_EN);

test('only a tree person\'s Collaborate address is one', () => {
  assert.deepStrictEqual(fsr.fsParseCollaboratePage(URL_EN + '?x=1#y'), { pid: 'KWCB-X7M', url: PLAIN });
  for (const u of ['https://www.familysearch.org/en/tree/person/details/KWCB-X7M',
    'https://www.familysearch.org/en/tree/person/memories/KWCB-X7M',
    'https://familysearch.org.example.com/tree/person/collaborate/KWCB-X7M', 'nonsense', '']) {
    assert.strictEqual(fsr.fsParseCollaboratePage(u), null, u);
  }
});

test('each note and discussion is read with its writer, its day and its full text', () => {
  const r = read();
  assert.strictEqual(r.ok, true, r.error);
  assert.deepStrictEqual(r.record, { pid: 'KWCB-X7M', name: 'Calvin Hartley', url: PLAIN });
  assert.deepStrictEqual(r.missing, []);
  assert.deepStrictEqual(r.notes, [
    { id: '11111111-aaaa-4aaa-8aaa-000000000001', title: 'MARRIAGE: Calvin Hartley and Ethel Cole',
      text: 'MARRIAGE: Calvin Hartley and Ethel Cole, Fairview church register, 1866, p. 12. The clerk wrote "Hartly" & no parents.',
      author: 'Fairview Researcher', lastChanged: '4 May 2016' },
    { id: '11111111-aaaa-4aaa-8aaa-000000000002', title: 'Middle name',
      text: 'No record gives him a middle name. <!-- private --> Ask the county clerk.',
      author: 'HartleyKin7', lastChanged: 'August 30, 2014' },
  ]);
  assert.deepStrictEqual(r.discussions, [
    { title: 'Questions about the farm', text: 'Did he buy the Fairview farm before or after the wedding?',
      author: 'Hartley Helper', date: 'March 9, 2009', commentCount: 1, comments: [] },
    { title: 'Which birth year is right?', text: 'The census says 1842; the gravestone says 1843.',
      author: 'colecousin', date: 'January 22, 2017', commentCount: 0, comments: [] },
  ]);
});

test('a page still showing another person, or not drawn yet, is not read', () => {
  assert.match(read(HTML, URL_EN.replace('KWCB-X7M', 'KWCB-X7N')).error, /has not finished showing/);
  assert.match(read('<html><body><main></main></body></html>').error, /has not finished showing/);
});

// One whole item cut out of a list, as when the list is still being drawn.
const FIRST_NOTE = HTML.slice(HTML.indexOf('<div data-testid="notes-list">') + 30, HTML.indexOf('\n<div><div align-x', HTML.indexOf('data-testid="notes-list"') + 40));

test('a list only partly drawn is not saved as if it were all of it', () => {
  const partial = HTML.replace(FIRST_NOTE, '');
  assert.notStrictEqual(partial, HTML);
  const r = read(partial);
  assert.strictEqual(r.ok, false);
  assert.match(r.error, /has not finished loading: its Collaborate tab counts 4 notes and discussions, and 3 are shown/);
  assert.match(r.error, /try again/);
});

test('another person\'s notes left on the page are not saved under this person', () => {
  const url = URL_EN.replace('KWCB-X7M', 'KWCB-X7N');
  // The heading has changed to the new person; the tab and the lists have not.
  const heading = HTML.replace('data-gray-chip="">KWCB-X7M<', 'data-gray-chip="">KWCB-X7N<');
  assert.match(read(heading, url).error, /has not finished showing/);
  // The tab has changed too, and counts the new person's; the lists have not.
  const tab = heading.replace('collaborate/KWCB-X7M">Collaborate (4)', 'collaborate/KWCB-X7N">Collaborate (9)');
  assert.match(read(tab, url).error, /counts 9 notes and discussions, and 4 are shown/);
  // The tab has no number yet.
  assert.match(read(heading.replace('collaborate/KWCB-X7M">Collaborate (4)', 'collaborate/KWCB-X7N">Collaborate'), url).error,
    /has not finished loading/);
});

test('a closed or absent part stops the save; an entry it could not read is said', () => {
  const noDiscussions = HTML.replace('data-testid="discussions-list"', 'data-testid="other"');
  assert.match(read(noDiscussions).error, /4 notes and discussions, and 2 are shown/);
  const closed = noDiscussions.replace('aria-controls="sec-discussions" aria-expanded="true"',
    'aria-controls="sec-discussions" aria-expanded="false"');
  assert.match(read(closed).error, /The Discussions part of the page is closed: open it/);
  const odd = HTML.replace('data-testid="notes-list">', 'data-testid="notes-list"><div>A new kind of entry</div>')
    .replace('Collaborate (4)', 'Collaborate (5)');
  assert.deepStrictEqual([read(odd).ok, read(odd).missing], [true, ['1 of the 3 notes']]);
  const none = noDiscussions.replace('data-testid="notes-list"', 'data-testid="other2"').replace('(4)', '(0)');
  assert.match(read(none.replace('(0)', '')).error, /shows no notes or discussions/);
});

test('the text says whose words they are, and nothing in them can hide a part of the file', () => {
  const t = fsr.fsCollaborateText(read(), '2026-12-30');
  assert.match(t, /^# Calvin Hartley \(FamilySearch KWCB-X7M\): notes and discussions\n/);
  assert.match(t, /other people’s statements, not evidence/);
  assert.match(t, /### Note 1\n\nFairview Researcher, last changed 4 May 2016\n\nMARRIAGE: /);
  assert.match(t, /### Note 2: Middle name\n\nHartleyKin7, last changed August 30, 2014\n/);
  assert.match(t, /### Discussion 1: Questions about the farm\n\nHartley Helper, March 9, 2009\n[\s\S]*\(1 comment on FamilySearch, not saved here\.\)/);
  assert.ok(!t.includes('<!--') && t.includes('&lt;!-- private --&gt;'));
});

// Two discussions: the first counts one comment, the second none.
const FARM = [{ day: '16 March 2019', author: 'colecousin', time: '2:05 PM', text: 'After it: see the deed.\nBook 4, page 9.' }];

function open(opts = {}) {
  const pages = [];
  const p = openPanel(Object.assign({ url: URL_EN, respond: async (msg, tab) => {
    if (msg.action === 'pagehtml' || msg.action === 'singlefile') return { ok: true, html: HTML };
    const ask = contentScript(tab.url, { html: opts.html || HTML, comments: opts.comments, onPress: opts.onPress });
    pages.push(ask);
    return ask(msg);
  } }, opts));
  return p.then((panel) => Object.assign(panel, { presses: () => pages.flatMap((x) => x.presses) }));
}
const fileText = (b, name) => b.assets.find((a) => a.filename === name).blob.text();

test('Capture saves one bundle: the text, the data and the page copy, with no writer offered as family', async () => {
  const p = await open();
  assert.match(p.$('asset-status').textContent, /notes and discussions on this page as text/);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const b = p.written[0];
  const cap = p.capJson(b);
  assert.strictEqual(cap.title, 'Calvin Hartley (KWCB-X7M) - FamilySearch notes and discussions');
  assert.strictEqual(cap.url, PLAIN);
  assert.strictEqual(cap.source_type, 'website');
  assert.strictEqual(cap.source_class, 'derivative');
  assert.strictEqual(cap.repository, 'FamilySearch');
  assert.ok(!cap.source_date);
  assert.deepStrictEqual([...cap.people], ['Calvin Hartley']);
  assert.match(cap.citation, /^FamilySearch Family Tree, "Calvin Hartley \(KWCB-X7M\)," notes and discussions written by FamilySearch users \(https:.*KWCB-X7M : accessed \d{4}-\d\d-\d\d\)\.$/);
  assert.deepStrictEqual(cap.assets.map((a) => [a.file, a.role, !!a.is_primary]), [
    ['page-snapshot.html', 'webpage', false], ['collaborate.md', 'transcript', true], ['record-data.json', 'site-data', false]]);
  assert.match(cap.notes, /\(2 notes and 2 discussions\)\. These are other people’s statements, not evidence/);
  assert.match(cap.notes, /1 comment under the discussions is not in the saved text/);
  const data = JSON.parse(await b.assets.find((a) => a.filename === 'record-data.json').blob.text());
  assert.strictEqual(data.collaborate.pid, 'KWCB-X7M');
  assert.strictEqual(data.notes.length + data.discussions.length, 4);
});

test('a page the archive already holds is said before Capture, and can be captured again', async () => {
  const p = await open({ seenIt: { 'fscollab:KWCB-X7M': 'filed' } });
  await settle();
  assert.match(p.$('asset-status').textContent, /The archive already has this page/);
  assert.match(p.$('asset-status').textContent, /a later capture is filed as a separate source/);
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  const q = await open({ seenIt: {} });
  await settle();
  assert.ok(!/already has/.test(q.$('asset-status').textContent));
});

test('a page still loading its notes stages nothing', async () => {
  const p = await open({ html: HTML.replace(FIRST_NOTE, '') });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /has not finished loading/);
});

test('when the page shows another person, nothing is staged and the panel says to wait', async () => {
  const p = await open({ html: HTML.replace(/KWCB-X7M/g, 'KWCB-X7N') });
  assert.strictEqual(p.$('people-list').children.length, 0);
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /has not finished showing this person’s notes/);
});

test('the comments a discussion counts are opened, and saved with who wrote each and when', async () => {
  const p = await open({ comments: [FARM] });
  await p.capture();
  assert.strictEqual(p.written.length, 1, p.result());
  assert.deepStrictEqual(p.presses(), [0], 'only the discussion that counts a comment is opened');
  const text = await fileText(p.written[0], 'collaborate.md');
  assert.match(text, /\n#### Comment 1\n\ncolecousin, 16 March 2019, 2:05 PM\n\nAfter it: see the deed\.\n\nBook 4, page 9\.\n/);
  assert.ok(!/not saved here|Report Abuse/.test(text));
  const data = JSON.parse(await fileText(p.written[0], 'record-data.json'));
  assert.deepStrictEqual(data.discussions.map((d) => [d.commentCount, d.comments]), [
    [1, [{ text: 'After it: see the deed.\n\nBook 4, page 9.', author: 'colecousin', date: '16 March 2019, 2:05 PM' }]], [0, []]]);
  const notes = p.capJson(p.written[0]).notes;
  assert.match(notes, /\(2 notes, 2 discussions and 1 comment\)/);
  assert.ok(!/not in the saved text/.test(notes + p.result()));
  assert.deepStrictEqual([...p.capJson(p.written[0]).people], ['Calvin Hartley']);
});

test('a day written once stands for every comment under it; comments that did not all come are counted', async () => {
  const html = HTML.replace('View Comments (1)', 'View Comments (3)');
  const two = [FARM[0], { author: 'HartleyKin7', time: '9:40 AM', text: 'Thank you.' }];
  const p = await open({ html, comments: [two] });
  await p.capture();
  const text = await fileText(p.written[0], 'collaborate.md');
  assert.match(text, /#### Comment 2\n\nHartleyKin7, 16 March 2019, 9:40 AM\n\nThank you\.\n\n\(1 comment on FamilySearch, not saved here\.\)/);
  assert.match(p.capJson(p.written[0]).notes, /1 comment under the discussions is not in the saved text/);
});

test('comments already open are read without pressing anything', async () => {
  const ask = contentScript(URL_EN, { html: HTML, comments: [FARM] });
  for (const msg of [1, 2]) assert.strictEqual((await ask({ action: 'familysearchCollaborateInfo', accessed: '2026-12-31' })).discussions[0].comments.length, 1, msg);
  assert.deepStrictEqual(ask.presses, [0]);
});

test('a "slow down" while the comments open stops the capture: no more are opened and nothing is saved', async () => {
  const html = HTML.replace('View Comments (0)', 'View Comments (2)');
  const p = await open({ html, onPress: (n, entries) => entries.push({ startTime: 200, responseStatus: 429,
    name: 'https://www.familysearch.org/service/discussions' }) });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.deepStrictEqual(p.presses(), [0]);
  assert.match(p.result(), /asked us to slow down \(HTTP 429\)/);
});

test('a person with no notes or discussions has nothing to save, and Capture says so', async () => {
  const cut = (html, a, b) => html.slice(0, html.indexOf(a)) + html.slice(html.indexOf(b));
  const html = cut(HTML, '<div data-testid="section-card-notes"', '</main>').replace('Collaborate (4)', 'Collaborate (0)');
  const p = await open({ html });
  await p.capture();
  assert.strictEqual(p.written.length, 0);
  assert.match(p.result(), /there is nothing to save for this person/);
  assert.ok(!/closed|loading/.test(p.result()));
});
