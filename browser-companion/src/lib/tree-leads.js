// tree-leads.js: the list of links on her tree's people that a batch could not
// save.
//
// What it is for: a person's sources hold links the batch has no way to save (a
// county history site, a record page it cannot open, a record that failed). They
// used to be counted and forgotten. They are kept in one list instead, with the
// person, the title the tree shows, the reason and the day, so she can come back,
// open one and save it herself. A citation with no link (a book, a family
// Bible) is kept too, in the tree's own words, for her to look up.
//
// The list is two things put together each time it is written:
//   - the links a page read could not queue, kept in the add-on's storage under
//     STORAGE_KEY and changed only by the service worker (lib/batch-store.js),
//     with the entries taken off it, so reading the person again does not bring
//     one back;
//   - the set-aside records in the batch ledgers that name a person, read as they
//     stand, so one saved later leaves the list by itself.
// It is written in the download folder, beside the captures, under a name with
// the day the list was started (fileName). The name is kept with the list, so an
// add-on loaded afresh starts a file of its own and leaves the older one whole.
// `fha capture --ingest` leaves these files alone.
//
// No sign-in may reach the list: every address and text goes through
// lib/login-values.js, given here as `strip`.
//
// Classic script (FHA.treeLeads, in the panel, the list page and the service
// worker) and CommonJS module (tests/test-capture-batch.js, tests/test-panel-batch.js).
//
// Code map:
//   personPage      the tree person's own page an address belongs to
//   leadsFromPage   what a page read could not queue, as entries for the list
//   pageKey         one page, however its address is spelled
//   repair / add / drop / remove   the stored half of the list
//   setAsideLeads   the ledgers' half
//   whole / fileBody      both halves, and the file
//   writeJson       a file in the download folder, and whether it was written
//   save            a change to the stored half, then the file (the panel, and
//                   the list page's Remove)

(function (root) {
  const STORAGE_KEY = 'treeLeads';
  const FILE_RE = /^_tree-leads-\d{4}-\d{2}-\d{2}\.json$/;
  // What tells one entry from another.
  const FIELDS = ['person', 'personPage', 'link', 'title', 'citation'];
  const SITE_NAMES = [
    [/(^|\.)ancestry\.[a-z.]+$/i, 'Ancestry'],
    [/(^|\.)familysearch\.org$/i, 'FamilySearch'],
    [/(^|\.)findagrave\.com$/i, 'Find a Grave'],
    [/(^|\.)newspapers\.com$/i, 'Newspapers.com'],
  ];

  const text = (v) => (v == null ? '' : String(v)).trim();

  function parse(raw) {
    try {
      const u = new URL(String(raw || ''));
      return /^https?:$/.test(u.protocol) ? u : null;
    } catch (e) {
      return null;
    }
  }

  // A web address with no sign-in in it, or null when it is no web address.
  function cleanLink(raw, strip) {
    const u = parse(raw);
    if (!u) return null;
    u.username = '';
    u.password = '';
    return strip(u.href);
  }

  // The page an address opens, whichever way it is spelled: http or https, with
  // or without www. and a last slash. What follows `?` or `#` can say which page
  // of a book it is, so it counts.
  function pageKey(link) {
    const u = parse(link);
    return u ? u.host.replace(/^www\./, '') + u.pathname.replace(/\/+$/, '') + u.search + u.hash : '';
  }

  const plain = (v) => text(v).replace(/\s+/g, ' ').toLowerCase();

  function personPage(href) {
    const u = parse(href);
    if (!u) return '';
    const anc = /^\/family-tree\/person\/tree\/\d+\/person\/\d+/i.exec(u.pathname);
    if (anc && SITE_NAMES[0][0].test(u.hostname)) return u.origin + anc[0] + '/facts';
    const fs = /\/tree\/person\/(?:[a-z-]+\/)?([A-Z0-9]{4}-[A-Z0-9]{2,4})(?![A-Z0-9])/i.exec(u.pathname);
    if (fs && SITE_NAMES[1][0].test(u.hostname)) {
      return 'https://www.familysearch.org/tree/person/details/' + fs[1].toUpperCase();
    }
    return '';
  }

  function whyNot(link) {
    const host = parse(link).hostname;
    const known = SITE_NAMES.find((s) => s[0].test(host));
    return known ? 'this ' + known[1] + ' page is not a record the batch can save'
      : 'the batch cannot save pages from ' + host.replace(/^www\./, '');
  }

  function dayOf(when) {
    const d = when == null ? null : new Date(when);
    if (!d || isNaN(d)) return null;
    const two = (n) => String(n).padStart(2, '0');
    return d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate());
  }

  const fileName = (now) => '_tree-leads-' + dayOf(now) + '.json';

  // `r` is a page reader's answer (its `unsaved`: [{ link, title }], and its
  // `citations`: [{ title, citation }]), read on `href`.
  function leadsFromPage(r, href, strip) {
    const out = [];
    for (const x of (r && r.unsaved) || []) {
      const link = cleanLink(x.link, strip);
      if (!link) continue;
      const lead = { person: strip(text(r.person)), personPage: personPage(href), link, title: strip(text(x.title)), why: whyNot(link) };
      // A picture and a line of text often link the same page: the text is the title.
      const had = out.find((y) => same(lead, y));
      if (!had) out.push(lead);
      else if (!had.title) had.title = lead.title;
    }
    for (const x of (r && r.citations) || []) {
      const lead = { person: strip(text(r.person)), personPage: personPage(href), link: '', title: strip(text(x.title)),
        citation: strip(text(x.citation)), why: 'the tree gives no link for it' };
      if (!out.some((y) => same(lead, y))) out.push(lead);
    }
    return out;
  }

  // { links, gone, listed, file }: `gone` is what was taken off the list;
  // `listed` how many entries the file held when it was last written, so a list
  // that empties is written once more, empty, or -1 when the last write failed
  // and the file is behind; `file` its name, '' until the first write.
  function repair(S) {
    const entries = (v) => (Array.isArray(v) ? v.filter((x) => x && typeof x === 'object') : []);
    return {
      links: entries(S && S.links),
      gone: entries(S && S.gone),
      listed: (S && Number(S.listed)) || 0,
      file: S && FILE_RE.test(S.file) ? S.file : '',
    };
  }

  // The same link for the same person is one entry. Two sources may share an
  // address and differ in title (two pages of one register), so the title
  // counts too, unless one of them has none. A citation with no link is the same
  // only when all its words are.
  function same(a, b) {
    return pageKey(a.link) === pageKey(b.link) && (a.personPage || a.person) === (b.personPage || b.person) &&
      (a.link ? a.title === b.title || !a.title || !b.title
        : a.title === b.title && text(a.citation) === text(b.citation));
  }

  function add(S, leads, now) {
    for (const x of Array.isArray(leads) ? leads : []) {
      if (S.gone.some((y) => same(x, y))) continue;
      const had = S.links.find((y) => same(x, y));
      if (!had) {
        S.links.push(Object.assign({}, x, { day: dayOf(now) }));
        continue;
      }
      if (!had.title) had.title = x.title;
      if (!had.person) had.person = x.person;
    }
  }

  function takeOff(S, entries) {
    S.links = S.links.filter((x) => entries.indexOf(x) < 0);
    S.gone.push(...entries.map((x) => Object.fromEntries(FIELDS.map((k) => [k, text(x[k])]))));
  }

  // Pages dealt with (saved by hand, or found in the archive), as { link, title },
  // leave the list. When entries with different titles share the address, only the
  // one with that title does: the others are still to be looked at. Titles already
  // taken off count, so the same page dropped twice never takes the last one left.
  function drop(S, pages) {
    for (const d of Array.isArray(pages) ? pages : []) {
      const key = pageKey(d && d.link);
      if (!key) continue;
      const here = S.links.filter((x) => pageKey(x.link) === key);
      const titles = new Set(here.concat(S.gone.filter((x) => pageKey(x.link) === key)).map((x) => plain(x.title)).filter(Boolean));
      takeOff(S, titles.size > 1 ? here.filter((x) => plain(x.title) === plain(d.title)) : here);
    }
  }

  // One entry he took off himself, on the page of records still to save.
  function remove(S, entry) {
    if (entry) takeOff(S, S.links.filter((x) => FIELDS.every((k) => text(x[k]) === text(entry[k]))));
  }

  function setAsideLeads(CB, ledgers, strip) {
    const out = [];
    for (const site of Object.keys(ledgers)) {
      const L = ledgers[site];
      for (const key of (L && L.order) || []) {
        const it = L.items[key];
        if (!it || it.state !== 'failed') continue;
        const people = [...new Set([].concat(it.foundFor || [], it.persons || []).map(text).filter(Boolean))];
        const link = people.length ? cleanLink(CB.SITES[site].urlOf(Object.assign({}, it, { key })), strip) : null;
        if (!link) continue;
        out.push({ person: strip(people.join(', ')), personPage: '', link, title: strip(text(it.title)),
          why: strip(text(it.lastError)), day: dayOf(it.setAsideAt) });
      }
    }
    return out;
  }

  const whole = (CB, stored, ledgers, strip) => repair({ links: stored }).links.concat(setAsideLeads(CB, ledgers, strip));

  function fileBody(links, now) {
    return {
      note: 'Links on the people in your tree that a batch download could not save, each with the reason. To save one, ' +
        'open it and press Capture. An entry with no link is a citation to look up yourself. ' +
        'The capture add-on writes this file again when the list changes, so anything you ' +
        'type here is lost.',
      written: new Date(now || Date.now()).toISOString(),
      count: links.length,
      links,
    };
  }

  // `body` as a JSON file at the top of the download folder, over the last one of
  // that name. Answers { file } once the browser has taken it, or { file: '', error }.
  function writeJson(folder, name, body) {
    return new Promise((resolve) => {
      const failed = (why) => resolve({ file: '', error: text(why).replace(/\.$/, '') || 'the browser gave no reason' });
      try {
        const file = String(folder || 'fha-inbox').replace(/\/+$/, '') + '/' + name;
        const url = URL.createObjectURL(new Blob([JSON.stringify(body, null, 2) + '\n'], { type: 'application/json' }));
        chrome.downloads.download({ url, filename: file, conflictAction: 'overwrite', saveAs: false }, (id) => {
          const err = chrome.runtime.lastError;
          setTimeout(() => URL.revokeObjectURL(url), 30000);
          if (err || id == null) return failed(err && err.message);
          // Keep the downloads list readable: forget the entry (never the file).
          if (chrome.downloads.erase) {
            setTimeout(() => chrome.downloads.erase({ id }, () => void chrome.runtime.lastError), 5000);
          }
          resolve({ file });
        });
      } catch (e) {
        failed(e.message);
      }
    });
  }

  // Make `change` ({ add, drop }) to the stored half, then write the file. Unless
  // `always`, only when the list has grown or shrunk since the file was written, or
  // the file is behind. `d`: { CB, strip, folder, send(change) -> the stored half,
  // ledgers() -> { site: ledger } }. Answers the stored links, where the file is
  // ('' when it was not written) and why it could not be.
  async function save(d, change, always) {
    const r = await d.send(change);
    const links = whole(d.CB, r.links, await d.ledgers(), d.strip);
    if (!(links.length || r.listed) || !(always || links.length !== r.listed)) return { links: r.links, file: '' };
    const name = r.file || (await d.send({ start: true })).file;
    const out = await writeJson(d.folder, name, fileBody(links));
    const listed = out.file ? links.length : -1;
    if (listed !== r.listed) await d.send({ listed });
    return { links: r.links, file: out.file, error: out.error };
  }

  const api = { STORAGE_KEY, fileName, cleanLink, pageKey, personPage, leadsFromPage, same, repair, add, drop, remove, setAsideLeads, whole, fileBody,
    writeJson, save };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) {
    root.FHA = root.FHA || {};
    root.FHA.treeLeads = api;
  }
})(typeof window !== 'undefined' ? window : (typeof self !== 'undefined' ? self : null));
