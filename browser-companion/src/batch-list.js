// batch-list.js: the page that lists the records a batch download still has
// to save (src/batch-list.html), opened from the panel's Batch downloads box.
// What it shows and why is in lib/batch-list.js.
//
// It reads the add-on's own storage and nothing else: the switch, then each
// site's ledger and the kept links as stored. It writes nothing itself and makes
// no request. "Remove" beside a kept link asks the service worker, the one writer,
// to take it off. With the switch off the page reads no ledger at all.
//
// Classic script, loaded after lib/capture-batch.js and lib/batch-list.js.

(function () {
  const FHA = window.FHA || {};
  const CB = FHA.captureBatch;
  const BL = FHA.batchList;
  const SITE_ORDER = ['newspapers', 'ancestry', 'familysearch', 'findagrave'];

  const rootEl = document.getElementById('batch-list');
  const showDone = document.getElementById('show-done');
  let lists = [];
  let leads = null;

  function say(words) {
    while (rootEl.lastChild) rootEl.removeChild(rootEl.lastChild);
    const p = document.createElement('p');
    p.className = 'summary';
    p.textContent = words;
    rootEl.appendChild(p);
  }

  function get(keys) {
    return new Promise((resolve) => {
      chrome.storage.local.get(keys, (o) => resolve(chrome.runtime.lastError ? null : o || {}));
    });
  }

  function draw() {
    BL.render(document, rootEl, lists, !!(showDone && showDone.checked), leads, remove);
  }

  // The page is drawn again when the change reaches storage (onChanged below).
  function remove(lead, failed) {
    chrome.runtime.sendMessage({ type: 'fha-batch-leads', remove: lead }, (r) => {
      if (chrome.runtime.lastError || !r || !r.ok) failed();
    });
  }

  async function load() {
    const sw = await get({ batchDownloads: false });
    if (!sw) {
      say('The browser would not give back the batch’s progress. Close this tab and open the list again.');
      return;
    }
    if (sw.batchDownloads !== true) {
      say('Batch downloads are switched off in this browser, so there is no list to show.');
      if (showDone) showDone.disabled = true;
      return;
    }
    if (showDone) showDone.disabled = false;
    const keys = SITE_ORDER.map((s) => CB.SITES[s].storageKey).concat([BL.LEADS_KEY]);
    const stored = await get(keys);
    if (!stored) {
      say('The browser would not give back the batch’s progress. Close this tab and open the list again.');
      return;
    }
    lists = SITE_ORDER.map((s) => BL.siteList(CB, s, stored[CB.SITES[s].storageKey]));
    leads = stored[BL.LEADS_KEY];
    draw();
  }

  if (showDone) showDone.addEventListener('change', draw);

  // A batch running in the panel meanwhile: the list follows it.
  if (chrome.storage.onChanged && chrome.storage.onChanged.addListener) {
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area !== 'local' || !changes) return;
      const keys = ['batchDownloads', BL.LEADS_KEY].concat(SITE_ORDER.map((s) => CB.SITES[s].storageKey));
      if (keys.some((k) => k in changes)) load();
    });
  }

  load();
})();
