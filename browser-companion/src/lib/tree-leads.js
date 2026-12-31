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
//     STORAGE_KEY and changed only by the service worker (lib/batch-store.js);
//   - the set-aside records in the batch ledgers that name a person, read as they
//     stand, so one saved later leaves the list by itself.
// It is written as FILE in the download folder, beside the captures.
// `fha capture --ingest` leaves that file alone.
//
// No sign-in may reach the list: every address and text goes through
// lib/login-values.js, given here as `strip`.
//
// Classic script (FHA.treeLeads, in the panel, the list page and the service
// worker) and CommonJS module (tests/test-tree-leads.js).
//
// Code map:
//   personPage      the tree person's own page an address belongs to
//   leadsFromPage   what a page read could not queue, as entries for the list
//   repair / add / drop   the stored half of the list
//   setAsideLeads   the ledgers' half
//   whole / fileBody      both halves, and the file

(function (root) {
  const STORAGE_KEY = 'treeLeads';
  const FILE = '_tree-leads.json';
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

  // `r` is a page reader's answer (its `unsaved`: [{ link, title }], and its
  // `citations`: [{ title, citation }]), read on `href`.
  function leadsFromPage(r, href, strip) {
    const out = [];
    for (const x of (r && r.unsaved) || []) {
      const link = cleanLink(x.link, strip);
      if (!link) continue;
      const lead = { person: strip(text(r.person)), personPage: personPage(href), link, title: strip(text(x.title)), why: whyNot(link) };
      if (!out.some((y) => same(lead, y))) out.push(lead);
    }
    for (const x of (r && r.citations) || []) {
      const lead = { person: strip(text(r.person)), personPage: personPage(href), link: '', title: strip(text(x.title)),
        citation: strip(text(x.citation)), why: 'the tree gives no link for it' };
      if (!out.some((y) => same(lead, y))) out.push(lead);
    }
    return out;
  }

  // { links, listed }: `listed` is how many entries the file held when it was
  // last written, so a list that empties is written once more, empty.
  function repair(S) {
    return {
      links: S && Array.isArray(S.links) ? S.links.filter((x) => x && typeof x === 'object') : [],
      listed: (S && Number(S.listed)) || 0,
    };
  }

  // The same link for the same person is one entry. Two sources may share an
  // address and differ in title (two pages of one register), so the title
  // counts too, unless one of them has none. A citation with no link is the same
  // only when all its words are.
  function same(a, b) {
    return a.link === b.link && (a.personPage || a.person) === (b.personPage || b.person) &&
      (a.link ? a.title === b.title || !a.title || !b.title
        : a.title === b.title && text(a.citation) === text(b.citation));
  }

  function add(S, leads, now) {
    for (const x of Array.isArray(leads) ? leads : []) {
      const had = S.links.find((y) => same(x, y));
      if (!had) {
        S.links.push(Object.assign({}, x, { day: dayOf(now) }));
        continue;
      }
      if (!had.title) had.title = x.title;
      if (!had.person) had.person = x.person;
    }
  }

  // Links dealt with (saved by hand, or found in the archive) leave the list.
  function drop(S, links) {
    const gone = new Set((Array.isArray(links) ? links : []).filter(Boolean));
    S.links = S.links.filter((x) => !gone.has(x.link));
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
        'open it and press Capture. An entry with no link is a citation to look up yourself. The capture add-on writes this file again when the list changes, so anything you ' +
        'type here is lost.',
      written: new Date(now || Date.now()).toISOString(),
      count: links.length,
      links,
    };
  }

  const api = { STORAGE_KEY, FILE, cleanLink, personPage, leadsFromPage, repair, add, drop, setAsideLeads, whole, fileBody };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) {
    root.FHA = root.FHA || {};
    root.FHA.treeLeads = api;
  }
})(typeof window !== 'undefined' ? window : (typeof self !== 'undefined' ? self : null));
