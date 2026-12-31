// batch-list.js: the page that lists the records a batch download still has
// to save (src/batch-list.html), opened from the panel's Batch downloads box.
// What it shows and why is in lib/batch-list.js.
//
// It reads the add-on's own storage and nothing else: the switch, then each
// site's ledger and the kept links as stored. It writes no storage itself and makes
// no request. "Remove" beside a kept link asks the service worker, the one writer,
// to take it off, then writes the list's file again (lib/tree-leads.js save).
// With the switch off the page reads no ledger at all.
//
// Classic script, loaded after the libraries src/batch-list.html names.

(function () {
  const FHA = window.FHA || {};
  const CB = FHA.captureBatch;
  const BL = FHA.batchList;
  const SITE_ORDER = ['newspapers', 'ancestry', 'familysearch', 'findagrave'];

  const rootEl = document.getElementById('batch-list');
  const showDone = document.getElementById('show-done');
  let lists = [];
  let leads = null;
  let note = ''; // what went wrong with the last Remove, shown above the list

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
    if (!note) return;
    const p = document.createElement('p');
    p.className = 'summary';
    p.textContent = note;
    rootEl.insertBefore(p, rootEl.firstChild);
  }

  // One change to the kept links, made by the service worker.
  function send(msg) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage(Object.assign({ type: 'fha-batch-leads' }, msg), (r) => {
        const err = chrome.runtime.lastError;
        if (err || !r || !r.ok) reject(new Error((err && err.message) || (r && r.error) || 'no answer'));
        else resolve(r);
      });
    });
  }

  // The page is drawn again when the change reaches storage (onChanged below).
  async function remove(lead, failed) {
    note = '';
    try {
      await send({ remove: lead });
    } catch (e) {
      failed();
      return;
    }
    let why = '';
    try {
      const stored = await get(['captureFolder'].concat(SITE_ORDER.map((s) => CB.SITES[s].storageKey)));
      if (!stored) throw new Error('the browser would not give back the batch’s progress');
      const ledgers = {};
      for (const s of SITE_ORDER) ledgers[s] = CB.repair(stored[CB.SITES[s].storageKey]);
      why = (await FHA.treeLeads.save({ CB, send, ledgers: () => ledgers, strip: FHA.loginValues.stripLoginValues,
        folder: FHA.captureJson.sanitizeFolder(stored.captureFolder) }, {}, true)).error;
    } catch (e) {
      why = e.message;
    }
    if (!why) return;
    note = 'Removed from this page. ' + ((leads && leads.file) || 'The file of the list') + ' could not be written again, so it still ' +
      'has the entry: ' + why + '. The next change to the list writes it.';
    draw();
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
