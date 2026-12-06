// sitekeys.js - which record a page address is, on Ancestry, FamilySearch
// and Find a Grave.
//
// One look at a record must count as one look however Seen It hears of it:
// live, when he opens the page (the content scripts), or later, from his
// browser history (background.js importHistory). Both read the address with
// these same rules, so a visit already counted live is never counted again
// from history.
//
// Classic script (window.SeenItKeys before each content script, self.SeenItKeys
// in the background service worker) and CommonJS (tests).

(function (root) {
  // An Ancestry record, scan or shared photo, from the page's path.
  function ancestryKey(path) {
    const p = String(path || '');
    let m = /\/search\/collections\/(\d+)\/records\/(\d+)/.exec(p);
    if (m) return 'rec:' + m[1] + ':' + m[2];
    m = /\/discoveryui-content\/view\/(\d+):(\d+)/.exec(p);
    if (m) return 'rec:' + m[2] + ':' + m[1];
    // A source that opens straight into the image: /interactive/{dbId}/{imageId}/{recordId}
    // (image-only collections such as state voter registers).
    m = /\/interactive\/(\d+)\/[^/?#]+\/(\d+)/.exec(p);
    if (m) return 'rec:' + m[1] + ':' + m[2];
    m = /\/imageviewer\/collections\/(\d+)\/images\/([^/?#]+)/.exec(p);
    if (m) return 'img:' + m[1] + ':' + m[2];
    // A shared photo or story: the media id is the same in every tree that
    // saved it, so the tree and person in front of it are not part of the key.
    m = /\/mediaui-viewer\/(?:[^?#]*\/)?media\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/i.exec(p);
    if (m) return 'med:' + m[1].toLowerCase();
    return null;
  }

  // A FamilySearch record or film image, from the page's path.
  function familysearchKey(path) {
    const p = String(path || '');
    let m = /\/ark:\/61903\/1:1:([A-Z0-9-]+)/i.exec(p);
    if (m) return 'fsrec:' + m[1].toUpperCase();
    m = /\/ark:\/61903\/3:1:([A-Z0-9-]+)/i.exec(p);
    if (m) return 'fsimg:' + m[1].toUpperCase();
    return null;
  }

  // A Find a Grave memorial (its photo pages are the same memorial).
  function findagraveKey(path) {
    const m = /^\/memorial\/(\d+)/.exec(String(path || ''));
    return m ? 'fag:' + m[1] : null;
  }

  // The sites the content scripts run on (manifest.json content_scripts),
  // by host, with the rule each reads its paths by.
  const BY_HOST = {
    'www.ancestry.com': ancestryKey,
    'www.familysearch.org': familysearchKey,
    'www.findagrave.com': findagraveKey,
  };

  // The record a full address from browser history is, or null. Only the
  // pages the content scripts would have counted: an https address on the
  // very host they run on.
  function keyFromUrl(url) {
    let u;
    try {
      u = new URL(String(url || ''));
    } catch (e) {
      return null;
    }
    if (u.protocol !== 'https:') return null;
    const read = BY_HOST[u.hostname.toLowerCase()];
    return read ? read(u.pathname) : null;
  }

  // What importHistory asks the browser's history for: one search per kind of
  // record page, so the rest of the history is never read.
  const HISTORY_SEARCHES = [
    'ancestry.com/search/collections/',
    'ancestry.com/discoveryui-content/view/',
    'ancestry.com/interactive/',
    'ancestry.com/imageviewer/collections/',
    'ancestry.com/mediaui-viewer/',
    'familysearch.org/ark:/61903/',
    'findagrave.com/memorial/',
  ];

  const api = { ancestryKey, familysearchKey, findagraveKey, keyFromUrl, HISTORY_SEARCHES };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.SeenItKeys = api;
  // window in a content script, self in the background service worker
})(typeof window !== 'undefined' ? window : typeof self !== 'undefined' ? self : null);
