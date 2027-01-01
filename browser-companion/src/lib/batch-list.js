// batch-list.js: the list of records a batch still has to save, the pure
// half of the page src/batch-list.html shows.
//
// What it is for: the owner queues hundreds of records for a batch download
// and wants to see, in one place, which ones it has not saved yet and which
// it gave up on, each with a link that opens the record's own page so she can
// look at it or save it by hand. This page changes no ledger, downloads no record
// and asks no site anything. The links open only when she clicks one. The one
// change she can make here is to take a kept link off its list, in the add-on
// and in the file beside her captures.
//
// Batch downloads are switched off unless this browser has been told
// otherwise (src/batch.js says how). With the switch off the page reads no
// ledger and says so; the panel shows no button that opens it.
//
// The ledgers are the ones in chrome.storage.local, read as stored (never the
// reading copy beside the bundles), and made whole by lib/capture-batch.js
// repair, as the service worker reads them.
//
// Every record's link is built here from its checked id with the site's own
// urlOf (lib/capture-batch.js SITES), never taken from the address stored
// with it, the same rule src/batch.js follows before it moves the tab. A
// record whose id does not check out is listed without a link.
//
// Every word that comes from a ledger (a title read off a web page, a name, a
// reason) is put on the page as text, never as markup.
//
// Classic script (window.FHA.batchList) and CommonJS module
// (tests/test-batch-list.js).
//
// Code map:
//   GROUPS        the four groups, in the order shown, with their headings
//   linkOf        a record's own address, rebuilt from its checked id
//   rowOf         one record as the page shows it
//   siteList      one site's ledger, grouped; done ones apart
//   totals        the counts over every site
//   render        the page, built with createElement and textContent only
//   renderLeads   the links on her tree's people that no batch can save, and
//                 the citations with no link (lib/tree-leads.js), after the four sites

(function (root) {
  // `waiting` holds the ledger's `queued` and `retry` (tried once, tried
  // again at the end of the queue); `setAside` its `failed`.
  const GROUPS = [
    { id: 'waiting', heading: 'Still waiting to be saved' },
    { id: 'setAside', heading: 'Set aside (the batch could not save these)' },
    { id: 'partial', heading: 'Saved in part (a picture or photo is still missing)' },
    { id: 'done', heading: 'Already saved' },
  ];

  function groupOf(state) {
    if (state === 'done') return 'done';
    if (state === 'failed') return 'setAside';
    if (state === 'partial') return 'partial';
    return 'waiting';
  }

  // The record's own page, from its checked id, or null. Only when the id
  // names the very entry it is filed under: a link that opened another record
  // than the line says would be worse than none.
  function linkOf(CB, siteName, key, it) {
    const site = CB.SITES[siteName];
    const rec = Object.assign({}, it, { key });
    let k = null;
    try {
      k = site.keyOf(rec);
    } catch (e) {
      return null;
    }
    if (!k || k !== key) return null;
    let url = null;
    try {
      url = site.urlOf(rec);
    } catch (e) {
      return null;
    }
    return typeof url === 'string' && /^https:\/\//.test(url) ? url : null;
  }

  const text = (v) => (v == null ? '' : String(v));
  const names = (v) => (Array.isArray(v) ? v.map(text).filter(Boolean) : []);

  // What kind of thing a record is, for a line with no title.
  function kindOf(siteName, it) {
    if (siteName === 'newspapers') return 'Newspapers.com clipping';
    if (siteName === 'findagrave') return 'Find a Grave memorial';
    if (siteName === 'ancestry') return it && it.mediaId ? 'Ancestry photo or document' : 'Ancestry record';
    if (it && it.memoryId) return 'FamilySearch Memories item';
    if (it && it.collabPid) return 'FamilySearch notes and discussions';
    return isFilmImage(siteName, it) ? 'FamilySearch film image' : 'FamilySearch record';
  }
  const isFilmImage = (siteName, it) => siteName === 'familysearch' && !!(it && it.imageId);

  function rowOf(CB, siteName, key, it) {
    const people = names(it.foundFor);
    for (const p of names(it.persons)) if (people.indexOf(p) < 0) people.push(p);
    return {
      key,
      group: groupOf(it.state),
      title: text(it.title).trim() || kindOf(siteName, it) + ' ' + (isFilmImage(siteName, it) ? it.imageId : it.memoryId || it.collabPid || key),
      // Said under a titled film image: its title ("Deed book, 1871") does not
      // tell her there is only a picture to read, no index of who is in it.
      kind: isFilmImage(siteName, it) && text(it.title).trim() ? kindOf(siteName, it) : '',
      url: linkOf(CB, siteName, key, it),
      people,
      tries: Number(it.tries) > 0 ? Number(it.tries) : 0,
      lastError: text(it.lastError),
      setAsideBefore: text(it.setAsideBefore),
      note: text(it.note),
    };
  }

  // One site's ledger as the page lists it: { site, name, counts, groups },
  // where groups maps each GROUPS id to its rows, in the queue's order. An
  // empty or missing ledger gives empty groups.
  function siteList(CB, siteName, ledger) {
    const L = CB.repair(ledger && typeof ledger === 'object' ? JSON.parse(JSON.stringify(ledger)) : null);
    const groups = {};
    for (const g of GROUPS) groups[g.id] = [];
    for (const key of (L && L.order) || []) {
      const it = L.items[key];
      if (!it || typeof it !== 'object') continue;
      const row = rowOf(CB, siteName, key, it);
      groups[row.group].push(row);
    }
    return {
      site: siteName,
      name: CB.SITES[siteName].name,
      counts: {
        waiting: groups.waiting.length,
        setAside: groups.setAside.length,
        partial: groups.partial.length,
        done: groups.done.length,
      },
      groups,
    };
  }

  function totals(lists) {
    const t = { waiting: 0, setAside: 0, partial: 0, done: 0 };
    for (const s of lists) for (const k of Object.keys(t)) t[k] += s.counts[k];
    return t;
  }

  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);

  function countsLine(c) {
    return plural(c.waiting, 'record', 'records') + ' waiting, ' + c.setAside + ' set aside, ' +
      c.partial + ' saved in part. ' + c.done + ' already saved.';
  }

  // ── the page ───────────────────────────────────────────────────────────────

  function el(doc, tag, props, parent) {
    const e = doc.createElement(tag);
    for (const k of Object.keys(props || {})) e[k] = props[k];
    if (parent) parent.appendChild(e);
    return e;
  }

  function clear(node) {
    while (node.lastChild) node.removeChild(node.lastChild);
  }

  function renderRow(doc, row, ul) {
    const li = el(doc, 'li', { className: 'row' }, ul);
    const head = el(doc, 'div', { className: 'title' }, li);
    if (row.url) {
      el(doc, 'a', { href: row.url, target: '_blank', rel: 'noopener noreferrer', textContent: row.title }, head);
    } else {
      el(doc, 'span', { textContent: row.title }, head);
      el(doc, 'div', { className: 'detail', textContent: 'No link: its record number is not one the add-on can open.' }, li);
    }
    if (row.kind) el(doc, 'div', { className: 'detail', textContent: row.kind }, li);
    if (row.people.length) el(doc, 'div', { className: 'detail', textContent: 'Queued for: ' + row.people.join(', ') }, li);
    if (row.tries) el(doc, 'div', { className: 'detail', textContent: 'Tried ' + plural(row.tries, 'time', 'times') }, li);
    if (row.lastError) {
      el(doc, 'div', { className: 'detail why', textContent: (row.group === 'setAside' ? 'Why: ' : 'Last time: ') +
        row.lastError }, li);
    }
    if (row.setAsideBefore && row.group !== 'setAside') {
      el(doc, 'div', { className: 'detail', textContent: 'Set aside before: ' + row.setAsideBefore }, li);
    }
    if (row.note && (row.group === 'partial' || row.group === 'done')) {
      el(doc, 'div', { className: 'detail', textContent: (row.group === 'partial' ? 'What is missing: ' : 'Note: ') +
        row.note }, li);
    }
  }

  // Build the page into `rootEl` from `lists` (siteList answers). `showDone`
  // adds the records already saved. `onRemove(entry, failed)` takes a kept link
  // off its list. Text only: nothing from a ledger is ever read as markup.
  const LEADS_KEY = 'treeLeads';
  function renderLeads(doc, rootEl, stored, onRemove) {
    const links = ((stored && Array.isArray(stored.links) && stored.links) || []).filter(
      (x) => x && (text(x.link) ? /^https?:\/\//i.test(text(x.link)) : text(x.title) || text(x.citation)));
    if (!links.length) return;
    const sec = el(doc, 'section', { className: 'site' }, rootEl);
    el(doc, 'h2', { textContent: 'Other sources of your tree’s people' }, sec);
    el(doc, 'p', { className: 'counts', textContent: plural(links.length, 'source', 'sources') + ' the batch cannot save. ' +
      'Open a link and press Capture there to save it; it then leaves this list. One with no link is a citation to look up yourself.' }, sec);
    const ul = el(doc, 'ul', { className: 'rows leads' }, sec);
    for (const x of links) {
      const li = el(doc, 'li', { className: 'row' }, ul);
      const head = el(doc, 'div', { className: 'title' }, li);
      if (text(x.link)) el(doc, 'a', { href: x.link, target: '_blank', rel: 'noopener noreferrer', textContent: text(x.title) || x.link }, head);
      else el(doc, 'span', { textContent: text(x.title) || text(x.citation) }, head);
      if (text(x.title) && text(x.citation)) el(doc, 'div', { className: 'detail', textContent: text(x.citation) }, li);
      if (text(x.person)) el(doc, 'div', { className: 'detail', textContent: 'On: ' + x.person }, li);
      el(doc, 'div', { className: 'detail', textContent: 'Why: ' + text(x.why) + ' (' + text(x.day) + ')' }, li);
      const btn = el(doc, 'button', { type: 'button', textContent: 'Remove',
        ariaLabel: 'Remove ' + (text(x.title) || text(x.citation) || x.link) + ' from this list' }, li);
      btn.addEventListener('click', () => onRemove(x, () => {
        el(doc, 'div', { className: 'detail why', textContent: 'Could not remove it. Close this tab, open the list again and ' +
          'press Remove again.' }, li);
      }));
    }
  }

  function render(doc, rootEl, lists, showDone, leads, onRemove) {
    clear(rootEl);
    const all = totals(lists);
    const outstanding = all.waiting + all.setAside + all.partial;
    el(doc, 'p', { className: 'summary', textContent: outstanding
      ? 'Still to save: ' + countsLine(all)
      : all.done ? 'Nothing waiting. Every record queued has been saved (' + plural(all.done, 'record', 'records') + ').'
        : 'Nothing waiting. No records are queued.' }, rootEl);
    for (const s of lists) {
      const sec = el(doc, 'section', { className: 'site' }, rootEl);
      el(doc, 'h2', { textContent: s.name }, sec);
      const left = s.counts.waiting + s.counts.setAside + s.counts.partial;
      el(doc, 'p', { className: 'counts', textContent: left || s.counts.done
        ? countsLine(s.counts) : 'Nothing waiting.' }, sec);
      for (const g of GROUPS) {
        const rows = s.groups[g.id];
        if (!rows.length || (g.id === 'done' && !showDone)) continue;
        el(doc, 'h3', { textContent: g.heading + ' (' + rows.length + ')' }, sec);
        const ul = el(doc, 'ul', { className: 'rows ' + g.id }, sec);
        for (const row of rows) renderRow(doc, row, ul);
      }
    }
    renderLeads(doc, rootEl, leads, onRemove);
  }

  const api = { GROUPS, groupOf, linkOf, rowOf, siteList, totals, countsLine, render, LEADS_KEY };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) {
    root.FHA = root.FHA || {};
    root.FHA.batchList = api;
  }
})(typeof window !== 'undefined' ? window : (typeof self !== 'undefined' ? self : null));
