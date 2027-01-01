// fsmemories.js - which item of FamilySearch Memories is which, and what a
// person's Collaborate tab counts.
//
// An item (a photo, document or story someone shared) has a number, in its own
// address: /memories/memory/{N} (key fsmem:{N}). Opened over a person's Memories
// list it has no address of its own, and the list names no numbers. Two things
// tell it all the same, without asking FamilySearch anything:
//   - its picture. Every address of a picture holds FamilySearch's storage name
//     for it, the same for the thumbnail and for the pieces the open picture is
//     drawn in. A capture keeps that name, so a held picture is known anywhere.
//   - the number in the questions the page itself asks when an item opens, as
//     the browser lists them (createTracker).
// A title is never used to say an item is held: two may both be "Obituary".
//
// Classic script (window.SeenItFsMemories before content-familysearch.js) and
// CommonJS (tests).

(function (root) {
  // The item an address path is, or null.
  function memoryIdFromPath(path) {
    const m = /^\/(?:[a-z]{2}\/)?memories\/memory\/(\d+)\/?$/i.exec(String(path || ''));
    return m ? m[1] : null;
  }

  // A tree person's Memories tab, where items open over the list.
  function isMemoriesList(path) {
    return /^\/(?:[a-z]{2}\/)?tree\/person\/memories\/[A-Z0-9]{4}-[A-Z0-9]{2,4}\/?$/i.test(String(path || ''));
  }

  // FamilySearch's storage name for the picture at this address, or null: of a
  // stored file (`part` 'file': a thumbnail) or of a piece of the open picture
  // (`part` 'tile').
  const STORED = {
    file: /^https:\/\/(?:[a-z0-9-]+\.)*familysearch\.org\/service\/records\/storage\/dascloud\/patron\/v\d+\/([\w.-]+)\/[^/]+$/i,
    tile: /^https:\/\/(?:[a-z0-9-]+\.)*familysearch\.org\/service\/records\/storage\/deepzoomcloud\/dzpatron\/v\d+\/([\w.-]+)\/image_files\//i,
  };
  function storageName(src, part) {
    const m = STORED[part].exec(String(src || '').split(/[?#]/)[0]);
    return m ? m[1] : null;
  }

  // The letters and numbers of the text beside an open item's panel: a story's own
  // words. The panel, buttons and headings are left out, and so is a text too
  // short to be a story ("Loading...").
  function wordsBeside(box, panel) {
    const out = [];
    const walk = (n) => {
      if (n.nodeType === 3) out.push(n.nodeValue || '');
      else if (n.nodeType === 1 && n !== panel && !/^(?:SCRIPT|STYLE|HEADER|NAV|BUTTON|H[1-6])$/i.test(n.tagName) &&
        n.getAttribute('role') !== 'button') for (const c of n.childNodes || []) walk(c);
    };
    for (const c of box.childNodes || []) walk(c);
    const letters = out.join('').replace(/[^\p{L}\p{N}]+/gu, '');
    return letters.length >= 40 ? letters : '';
  }

  // The name under "Upload File Name" in an open item's panel, or ''.
  function fileNameIn(panel) {
    const parts = panel ? [...panel.querySelectorAll('strong, p')] : [];
    const i = parts.findIndex((e) => /^strong$/i.test(e.tagName) && String(e.textContent).trim() === 'Upload File Name');
    const p = i < 0 ? null : parts.slice(i + 1).find((e) => /^p$/i.test(e.tagName));
    return p ? String(p.textContent || '').trim() : '';
  }

  // The item drawn open on the page: { title, stored, words, file, changing },
  // null when none is. `title` (the pop-up's own label), `words` and `file` are
  // used only to notice that another item has been opened. `changing`: pieces of
  // two pictures, one giving way to the other.
  function drawnItem(doc) {
    const tiles = (el) => [...new Set([...el.querySelectorAll('img')].map((i) => storageName(i.getAttribute('src'), 'tile')).filter(Boolean))];
    const details = (el) => el.querySelector('aside[aria-label="Details"]');
    const box = [...doc.querySelectorAll('[role="dialog"]')].find((d) => details(d) || tiles(d).length);
    const panel = details(box || doc);
    const stored = tiles(box || doc);
    if (!box && !panel && !stored.length) return null;
    return {
      title: box ? String(box.getAttribute('aria-label') || '').trim() : '',
      stored: stored.length === 1 ? stored[0] : null,
      words: box && !stored.length ? wordsBeside(box, panel) : '',
      file: fileNameIn(panel),
      changing: stored.length > 1,
    };
  }

  // The item number a request of the page's own is about, or null.
  function askedAbout(url) {
    const m = /^https:\/\/[^/]*familysearch\.org\/service\/memories\/manager\/artifacts\/(\d+)\/(?:tags|comments|albums|visits)(?:\?|$)/i
      .exec(String(url || ''));
    return m ? m[1] : null;
  }

  // Follows which item is open. A number is the open item's only when the page
  // asked about it after the last item was gone: between pressing Next and the
  // page's questions about the next item, the newest number is still the last
  // item's. Where it cannot be told, nothing is said: a wrong "In archive" would
  // make him skip an item he does not have. Times are the page's own clock
  // (performance.now()).
  //   request(name, startTime, now)   a request the browser lists
  //   look(path, drawn, now)          what is drawn now (drawnItem), at every change
  //   turn(now)                       Next or Previous was pressed
  //   open(now)                       the open item's number, or null when not sure
  const SETTLE_MS = 1000;
  const SIGNS = ['stored', 'words', 'title', 'file'];
  function createTracker() {
    let asked = null;      // { id, at, heard }
    let path = null;
    let page = null;       // the number in the address
    let item = null;       // what is known of the item drawn, by SIGNS
    let moved = false;     // another item than the address's own has been opened
    let seenAt = 0;        // when `item` was last drawn whole
    let before = 0;        // when something else, or nothing, was last drawn
    let since = 0;         // when `item` was first drawn
    // Is another item drawn? The picture decides, else a story's words (a text
    // still being drawn grows). The panel's words can change after the picture,
    // so they decide only when there is neither.
    const another = (was, now) => {
      if (was.stored && now.stored) return was.stored !== now.stored;
      if (was.words && now.words) return !was.words.startsWith(now.words) && !now.words.startsWith(was.words);
      if ((was.stored && now.words) || (was.words && now.stored)) return true;
      return ['title', 'file'].some((s) => was[s] && now[s] && was[s] !== now[s]);
    };
    return {
      request(name, startTime, now) {
        const id = askedAbout(name);
        if (!id || (asked && startTime < asked.at)) return;
        asked = { id, at: startTime, heard: asked && asked.id === id ? asked.heard : now };
      },
      look(where, drawn, now) {
        if (where !== path) {
          path = where;
          page = memoryIdFromPath(where);
          item = null;
          moved = false;
          before = since = now;
        }
        if (!drawn) {
          if (!page) {
            if (item) before = now; // when the last item went, not every look since
            item = null;
          }
          return;
        }
        if (drawn.changing) {
          since = now;
          return;
        }
        if (item && another(item, drawn)) {
          before = seenAt;
          item = null;
          moved = true;
        }
        if (!item) {
          item = {};
          since = now;
        }
        // Half gone (its picture or its words already away) is not drawn whole:
        // the page may have asked about the next item by then.
        if (['stored', 'words'].every((s) => !item[s] || drawn[s])) seenAt = now;
        for (const s of SIGNS) item[s] = drawn[s] || item[s];
      },
      turn(now) {
        before = since = now;
        item = null;
        moved = true;
      },
      open(now) {
        if (page && !moved && (!asked || asked.id === page)) return page;
        // With only a title, another item of that title could not be noticed.
        if (!item || !(item.stored || item.words || item.file)) return null;
        if (!asked || asked.at < before) return null;
        return now - Math.max(since, asked.heard) >= SETTLE_MS ? asked.id : null;
      },
    };
  }

  // How many notes and discussions a person's Collaborate tab counts,
  // "Collaborate (1,204)", or null: not drawn yet, or the tab is another person's
  // (FamilySearch goes from person to person without a new page).
  function collaborateCount(doc, pid) {
    for (const tab of doc.querySelectorAll('[data-testid="collaborate-tab"]')) {
      const whose = /\/collaborate\/([A-Z0-9]{4}-[A-Z0-9]{2,4})\/?(?:[?#]|$)/i.exec(String(tab.getAttribute('href') || ''));
      if (!whose || whose[1].toUpperCase() !== pid) continue;
      const m = /\((\d+)\)\s*$/.exec(String(tab.textContent || '').replace(/(\d)[,.\s](?=\d{3})/g, '$1'));
      if (m) return Number(m[1]);
    }
    return null;
  }

  const api = { memoryIdFromPath, isMemoriesList, storageName, drawnItem, createTracker, collaborateCount };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.SeenItFsMemories = api;
})(typeof window !== 'undefined' ? window : null);
