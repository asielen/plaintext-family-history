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

  // The item drawn open on the page: { title, stored, changing }, null when none
  // is. `title` is the pop-up's own label, used only to notice that another item
  // has been opened. `changing`: pieces of two pictures, one giving way to the other.
  function drawnItem(doc) {
    const tiles = (el) => [...new Set([...el.querySelectorAll('img')].map((i) => storageName(i.getAttribute('src'), 'tile')).filter(Boolean))];
    const details = (el) => !!el.querySelector('aside[aria-label="Details"]');
    const box = [...doc.querySelectorAll('[role="dialog"]')].find((d) => details(d) || tiles(d).length);
    if (!box && !details(doc) && !tiles(doc).length) return null;
    const stored = tiles(box || doc);
    return {
      title: box ? String(box.getAttribute('aria-label') || '').trim() : '',
      stored: stored.length === 1 ? stored[0] : null,
      changing: stored.length > 1,
    };
  }

  // The item number a request of the page's own is about, or null.
  function askedAbout(url) {
    const m = /^https:\/\/[^/]*familysearch\.org\/service\/memories\/manager\/artifacts\/(\d+)\/(?:tags|comments|albums|visits)(?:\?|$)/i
      .exec(String(url || ''));
    return m ? m[1] : null;
  }

  // Follows which item is open. The newest number the page asked about is the
  // open item only when it was asked as that item opened: between pressing Next
  // and the page's questions about the next item, the newest number is still the
  // last item's. Times are the page's own clock (performance.now()).
  //   request(name, startTime, now)   a request the browser lists
  //   look(path, drawn, now)          what is drawn now (drawnItem), about once a second
  //   open(now)                       the open item's number, or null when not sure
  const SLACK_MS = 2000;   // a page may ask first and draw a moment later
  const SETTLE_MS = 1000;  // ... or draw first and ask a moment later
  function createTracker() {
    let asked = null;      // { id, at, heard }
    let path = null;
    let page = null;       // the number in the address
    let item = null;       // what is known of the item drawn: { title, stored }
    let moved = false;     // another item than the address's own has been opened
    let seenAt = 0;        // when `item` was last drawn
    let before = 0;        // when something else, or nothing, was last drawn
    let since = 0;         // when `item` was first drawn
    const differ = (a, b) => !!a && !!b && a !== b;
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
            item = null;
            before = now;
          }
          return;
        }
        if (drawn.changing) {
          since = now;
          return;
        }
        if (item && (differ(item.title, drawn.title) || differ(item.stored, drawn.stored))) {
          before = seenAt;
          item = null;
          moved = true;
        }
        if (!item) {
          item = { title: '', stored: null };
          since = now;
        }
        if (drawn.title || drawn.stored) seenAt = now;
        item.title = drawn.title || item.title;
        item.stored = drawn.stored || item.stored;
      },
      open(now) {
        if (page && !moved && (!asked || asked.id === page)) return page;
        if (!item || !asked || asked.at < before - SLACK_MS) return null;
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
