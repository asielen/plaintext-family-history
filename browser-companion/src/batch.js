// batch.js - the owner's batch downloads, the half that drives the tab.
//
// What it is for: a researcher with hundreds of records already found - every
// Newspapers.com clipping she made, every Ancestry record cited in her tree,
// the photos, clippings and documents in a tree person's Ancestry gallery,
// a tree person's FamilySearch sources, a family's Find a Grave memorials -
// can have them saved one at a time, slowly, while she does something else,
// and never the same one twice. Each record is saved by this panel's own
// Capture (panel.js runCapture), so each bundle is the bundle a Capture of
// that record makes: the same files, the same checks, the same words.
//
// A person's gallery ("Add the photos and documents in this person's
// gallery", on the person's Gallery tab) queues each tile's item in the
// Ancestry batch, beside the records, keyed as Seen It knows a shared item
// (med:{mediaId}); one page of the gallery at a time - she opens the next
// page and presses again. Each is opened at its own media viewer address and
// saved as Capture saves a shared item by hand (panel.js
// captureAncestryPhoto): a photo as a photo, a document as a document. Its
// details not drawn yet, or not yet caught up with the picture, is a page
// not finished: tried again, never saved without them. A photo she uploaded to Ancestry herself
// is downloaded too, as a copy: Seen It knows a gallery item as held only
// once it was saved from its Ancestry address, never as the file she had.
//
// A Newspapers.com clipping is the exception. A gallery item that turns out
// to be a copy of one (its viewer page links the original) is not saved from
// Ancestry: if the archive holds the clipping (Seen It, clip:{id}) the item
// is done; otherwise the clipping goes to the Newspapers.com batch, which
// saves the original at full size. A person's sources that link a clipping
// are queued there too, by "Add the sources of the person in front of you".
// That button also queues the Find a Grave memorials among a person's sources
// (on Ancestry or FamilySearch) in the Find a Grave batch, and the Ancestry
// records among a FamilySearch person's sources in the Ancestry batch, ticked
// for the person the same way.
//
// A FamilySearch person's sources may also be film images with no index entry
// (ark 3:1: a deed book page, a tax list). They join the FamilySearch batch
// beside the records, keyed as Seen It knows an image (fsimg:{imageId}). Each
// is opened at its own address and saved as Capture saves one by hand
// (panel.js captureFamilySearchImage), one at a time with the same gaps.
//
// "Add this person's Memories and Collaborate page", on any tab of a tree
// person's page, queues every photo, document and story on their Memories tab
// (fsmem:{number}) and the page of what other people wrote about them
// (fscollab:{person id}). FamilySearch's own tabs count both: a 0 there means
// nothing is queued and nothing opened. The items' numbers come from the one
// question the Memories tab itself asks (lib/batch-sources.js
// batchFsPersonPages), and when they are not as many as the tab counts, she is
// told. Each item is then opened at its own address, never over the list, and
// saved as Capture saves it there. A list file or pasted list may name either
// kind of page too; a Collaborate page that turns out to count 0 is noted as
// having nothing to save, and counted when the run ends.
//
// Either way the clipping keeps the person it was found for (its
// `foundFor`, apart from the people any other queueing adds): the
// Newspapers.com batch ticks them on the clipping's form when it saves it.
//
// A Find a Grave Index entry (Ancestry's collection 60525, FamilySearch's
// 2221801) is the same again: it indexes one memorial. The Ancestry and
// FamilySearch batches do not save the entry; if the archive holds the
// memorial with its photos (Seen It, fag:{id}) the entry is done, and
// otherwise the memorial goes to the Find a Grave batch, which saves it with
// its photos and ticks the person the entry was queued for (its `foundFor`
// too: a name another button queued the memorial for is never ticked).
//
// Either shortcut, a clipping's copy or an index entry, is taken only while
// the tab shows the record queued (pageIsQueued): a page the site sent on to
// another record is refused by Capture, as any page showing the wrong record
// is, and never marks the queued one done.
//
// ── SWITCHED OFF unless this browser is told otherwise ──────────────────────
// Batch downloads are a power tool. Nothing about them is shown in the panel
// or described in the add-on's READMEs, and with the switch off this file
// builds nothing, reads no ledger and sends nothing: panel.js does not even
// call it, and content.js refuses its questions.
//
// To switch it ON in one browser (developer-facing; there is no button):
//   1. chrome://extensions, find "Plaintext Family History (Capture)";
//   2. click its "service worker" link (or right-click inside the open capture
//      panel and choose Inspect), and in the Console type:
//          chrome.storage.local.set({ batchDownloads: true })
//   3. close the capture panel and open it again: the "Batch downloads" box
//      is at the bottom of the panel.
// To switch it OFF:  chrome.storage.local.remove('batchDownloads')
//      (or set it to false), then reopen the panel. The queues are kept.
//
// The switch lives in the add-on's own storage, not in its files, so
// `fha update-tools` (which rewrites the add-on's files in place, in the same
// folder) leaves it alone: an add-on loaded unpacked keeps its ID - and with
// it its storage - for as long as it is loaded from the same folder. It is
// lost only if the add-on is removed from Chrome, or loaded again from a
// different folder (the archive moved or renamed); then set it again.
// ─────────────────────────────────────────────────────────────────────────────
//
// How one record goes (the run loop, `run`):
//   1. ask the Seen It add-on, for this one record only, whether the archive
//      already holds it: if so it is marked done and nothing is fetched;
//   2. send the tab to the record's own address (built here from its id,
//      never taken from a page), wait for it to load and settle, and stop at
//      a sign-in page, a security check, or a page off the site;
//   3. read the page into the form (panel.js batchReadPage), then press
//      Capture with the record's key: panel.js checks the record shown is the
//      one queued, from the record's own data, before downloading anything;
//   4. pause 45-90 s (lib/capture-batch.js PACING), and on to the next.
// The first "slow down" (429/503) stops the run, and the next Start waits
// out a long break before its first request. A cause that belongs to one
// record (gone, merged, another shown, a clipping that marks no area, a
// record restricted to a FamilySearch center) sets it aside and the run goes
// on; a cause that belongs to the run (signed out, a security check, a busy
// or error page, the tab) stops it. A record refused on two Starts is set
// aside, three records in a row that cannot be saved stop the run, and "Try
// the set-aside ones again" queues the set-aside ones again. A record saved
// without all of its image or photos is "partial", tried again at the next
// Start. One run at a time, one request at a time; Start waits while a
// Capture by hand or a read of the page is under way. Start pressed with the
// panel still on another site's tab does the Re-read page for her when the
// tab in front of her is on the batch's site (moveToFront), and the batch
// moves that tab; never when the form holds something she typed.
//
// The ledgers (lib/capture-batch.js) live in chrome.storage.local, and only
// the add-on's service worker writes them (lib/batch-store.js): this panel
// asks it for each change ("intent") and is answered with the ledger as now
// stored, so no window's change can be lost to another's. A copy for reading
// is written beside the bundles, `_{site}-batch-ledger.json`.
//
// The links among a tree person's sources that no batch can save, the
// citations with no link (a book, a family Bible), and the set-aside records
// that name a person, are kept in one list she can come back to,
// `_tree-leads-{day it was started}.json` beside the bundles (lib/tree-leads.js). It is written
// when a page is read, when a run ends, and when anything joins or leaves the list. A
// link the archive already has is left out, when the archive connection is on.
//
// Classic script; attaches FHA.batchPanel = { install(hooks) }. panel.js
// calls install only with the switch on.
//
// Code map:
//   SITE_UI                the four batches: names, addresses, buttons
//   ask / apply / mirror   a change to a ledger, made by the service worker; the reading copy
//   goTo / waitForComplete send the tab to one record, safely
//   claim / holdLease      one batch at a time: the service worker's lease, renewed at every step
//   halted                 paused, switched off, or taken over by another window?
//   run / one              the run loop above, and one record of it
//   countFail / setAside   one record set aside; several in a row stop the run
//   readClippingsList      Newspapers.com: queue the member's own clippings
//   queueFrom*             fill a queue from a file or a page she has open (a person's
//                          sources, an Ancestry person's gallery)
//   queuePersonPages       a FamilySearch person's Memories and Collaborate page
//   importLists / checkLists / addFromPicked
//                          queue every record a list file names (batch-add*.txt
//                          or .json: from the download folder through the archive's
//                          helper, or a file she picks), then take the queued lines
//                          out of the file
//   addFromPasted          the same for a list pasted into the panel
//   recordManual           a record saved by hand joins its ledger
//   treeLeads / keepLeads / leadSaved
//                          the list of links no batch could save: written, added to,
//                          and one she saved by hand taken off it
//   askClear / clearQueue  "Clear the records still to save", asked first, never
//                          while a batch runs
//   install                build the box and wire it (switch on only), with the
//                          button that opens the list of records still to save
//                          (src/batch-list.html, lib/batch-list.js)

(function () {
  const FHA = (window.FHA = window.FHA || {});
  const CB = () => FHA.captureBatch;

  class Paused extends Error {}
  class Stop extends Error {
    constructor(message, kind) {
      super(message);
      this.kind = kind || 'stop';
    }
  }

  const nap = (ms) => new Promise((r) => setTimeout(r, Math.max(0, ms)));

  const SIGNIN_RE = /\/(account\/signin|signin|sign-in|login|secure\/login|auth\/)/i;
  const CHECK_RE = /just a moment|attention required|cloudflare|access denied|verify you are human/i;
  // A page the site sent instead of the record: busy, an error, too many
  // requests. Never a record that is gone - so a stop, never a set-aside.
  // Error-page wording only: a clipping titled "Fire at 503 Elm Street" is
  // a record, not a busy page, so a bare number never counts - only a title
  // that is the code alone, or the code beside "HTTP" or "error".
  const BUSY_RE = /too many requests|service (temporarily )?unavailable|temporarily unavailable|bad gateway|gateway time-?out|internal server error|^\s*(429|50[0234])\s*$|\bHTTP\s*(error\s*)?(429|50[0234])\b|\berror\s*(429|50[0234])\b|\b(429|50[0234])\s*error\b/i;

  const SITE_UI = {
    newspapers: {
      short: 'np',
      title: 'Newspapers.com: every clipping you made',
      hostRe: /^https:\/\/(www\.)?newspapers\.com\//i,
      prefillFlag: 'newspapers',
      listUrl: 'https://www.newspapers.com/clippings/my-clippings/',
    },
    ancestry: {
      short: 'anc',
      title: 'Ancestry: records cited in your tree, and a person’s gallery',
      hostRe: /^https:\/\/(www\.)?ancestry\.com\//i,
      prefillFlag: 'ancestryRecord',
      // A gallery item's page is the media viewer's.
      mediaPrefillFlag: 'ancestryPhoto',
      personAction: 'ancestryPersonSources',
      fileLabel: 'Add the records cited in a GEDCOM file from your Ancestry tree',
      parseFile: (text) => CB().parseGedcom(text),
      personLabel: 'Add the sources of the person in front of you',
      galleryAction: 'ancestryPersonGallery',
      galleryLabel: 'Add the photos and documents in this person’s gallery',
      empty: 'Load a GEDCOM file, or add a person’s sources or gallery, first.',
    },
    familysearch: {
      short: 'fs',
      title: 'FamilySearch: a tree person’s sources, Memories and Collaborate page',
      hostRe: /^https:\/\/(www\.)?familysearch\.org\//i,
      prefillFlag: 'familysearchRecord',
      // A film image with no index entry.
      imagePrefillFlag: 'familysearchImagePage',
      // One item of Memories, and a person's Collaborate page.
      memoryPrefillFlag: 'familysearchMemory',
      collabPrefillFlag: 'familysearchCollaborate',
      pagesAction: 'familysearchPersonPages',
      pagesLabel: 'Add this person’s Memories and Collaborate page',
      personAction: 'familysearchPersonSources',
      personLabel: 'Add the sources of the person in front of you',
      empty: 'Open a person in the FamilySearch Family Tree and add their sources first.',
    },
    findagrave: {
      short: 'fag',
      title: 'Find a Grave: memorials',
      hostRe: /^https:\/\/(www\.)?findagrave\.com\//i,
      prefillFlag: 'findagraveMemorial',
      personAction: 'findagraveLinks',
      linkHostRe: /^https:\/\/(www\.)?(findagrave\.com|ancestry\.com|familysearch\.org)\//i,
      fileLabel: 'Add the memorials named in a file (a list of addresses, a GEDCOM, a saved page)',
      parseFile: (text) => CB().parseMemorialList(text),
      personLabel: 'Add the memorials the page in front of you links to',
      empty: 'Add the memorials on a page, or load a list, first.',
    },
  };

  function install(hooks) {
    const ui = {};
    let active = null; // { site, tabId, stop, off, lost, fails } while a run goes
    let switchedOff = false; // the switch was turned off while this panel was open
    let starting = false; // a Start is claiming the batch

    // ── words ────────────────────────────────────────────────────────────────

    function say(siteName, text, cls) {
      const el = ui[siteName] && ui[siteName].status;
      if (!el) return;
      el.textContent = text;
      el.className = 'stage-result' + (cls ? ' ' + cls : '');
    }

    function fmtWhen(ts) {
      const d = new Date(ts);
      const t = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
      return d.toDateString() === new Date().toDateString()
        ? t : d.toLocaleDateString([], { weekday: 'short' }) + ' ' + t;
    }

    function countsLine(L) {
      if (!L || !L.order || !L.order.length) return 'Nothing queued yet.';
      const c = CB().counts(L);
      return c.done + ' done, ' +
        (c.partial ? c.partial + ' saved in part (tried again at the next Start), ' : '') +
        c.queued + ' to go' + (c.failed ? ', ' + c.failed + ' set aside' : '') + '.';
    }

    // What this run passed over without saving anything, for its last line.
    function passedOver() {
      const n = active || {};
      return (n.held ? ' ' + plural(n.held, 'was', 'were') + ' already in your archive.' : '') +
        (n.nothing ? ' ' + plural(n.nothing, 'page', 'pages') + ' had nothing to save.' : '') + lackingWords(n.lacking || []);
    }

    // What this run saved without all of it ([{ title, file, comments, entries,
    // partial }]), named, and what she can do about it; '' when nothing is missing.
    function lackingWords(list) {
      const of = (what) => {
        const some = list.filter((x) => x[what]);
        const names = some.slice(0, 3).map((x) => x.title).join('; ') + (some.length > 3 ? '; and ' + (some.length - 3) + ' more' : '');
        return { n: some.reduce((sum, x) => sum + Number(x[what]), 0), names: ' (' + names + ')' };
      };
      const [file, comments, entries] = ['file', 'comments', 'entries'].map(of);
      const parts = [];
      if (file.n) parts.push(file.n + (file.n === 1 ? ' was saved without its file' : ' were saved without their files') + file.names);
      if (comments.n) parts.push(plural(comments.n, 'comment was', 'comments were') + ' not saved' + comments.names);
      if (entries.n) parts.push(plural(entries.n, 'note or discussion', 'notes and discussions') + ' could not be read' + entries.names);
      if (!parts.length) return '';
      return ' Not everything was saved: ' + parts.join('; ') + '. The reasons are in “Open the list of records still to save”; tick “Also show the records already saved” there.' +
        (list.some((x) => x.file && !x.partial) ? ' To ask for a missing file once more, press “' + FILES_AGAIN + '”, then Start.' : '') +
        (comments.n || entries.n ? ' To try a Collaborate page again, open it and press Capture.' : '');
    }

    const FILES_AGAIN = 'Try the ones saved without a file again';

    function breakLabel(siteName, kind) {
      const name = CB().SITES[siteName].name;
      return {
        between: 'Pausing before the next one',
        short: 'Taking a short break (about half an hour)',
        ratelimit: name + ' asked us to slow down, so the batch waits about half an hour before its next request',
        long: name + ' asked us to slow down three times running, so the batch waits about four hours',
      }[kind] || 'Waiting';
    }

    function buttons() {
      for (const name of Object.keys(ui)) {
        const u = ui[name];
        u.start.disabled = !!active;
        u.pause.disabled = !active || active.site !== name;
        if (u.relist) u.relist.disabled = !!active;
        u.retry.disabled = !!active;
        if (u.files) u.files.disabled = !!active;
        u.clear.disabled = !!active;
        // A run starting withdraws a question about clearing its queue.
        if (active) u.clearAsk.style.display = 'none';
      }
    }

    // ── the ledger ───────────────────────────────────────────────────────────

    // The browser would not keep or give back the batch's progress (its
    // storage full, say), or the service worker that keeps it did not
    // answer. Nothing more may be downloaded then: a record saved but not
    // noted would be saved again at the next Start.
    function storageFailed(what, err) {
      return new Stop('the browser could not ' + what + ' the batch’s progress (' +
        ((err && err.message) || err || 'no reason given') + ')', 'storage');
    }

    // ── one writer: the service worker ──────────────────────────────────────
    // Every change to a ledger is an intent sent to the service worker
    // (lib/batch-store.js), applied there to the ledger as stored, one at a
    // time. Each intent has an id of its own: the browser may stop the
    // service worker between applying an intent and answering, so one that
    // got no answer is sent again, and the worker never applies an id twice.
    const me = Math.random().toString(36).slice(2) + Date.now().toString(36);
    let seq = 0;
    const ASK_TRIES = 4;

    function send(msg) {
      return new Promise((resolve) => {
        try {
          chrome.runtime.sendMessage(msg, (r) => {
            const err = chrome.runtime.lastError;
            resolve(err || r == null ? { unanswered: (err && err.message) || 'no answer' } : r);
          });
        } catch (e) {
          resolve({ unanswered: (e && e.message) || String(e) });
        }
      });
    }

    async function ask(msg) {
      const intent = Object.assign({ id: me + '.' + ++seq }, msg);
      let why = 'no answer';
      for (let i = 0; i < ASK_TRIES; i++) {
        if (i) await nap(CB().PACING.askRetryMs * i);
        const r = await send(intent);
        if (r.leads) listChanged();
        if (!r.unanswered) return r;
        why = r.unanswered;
      }
      throw storageFailed('keep', 'the add-on’s background part did not answer: ' + why);
    }

    // A set-aside record joined, left or changed in the list of links no batch
    // could save: its file is written again. Every ledger change comes through
    // ask, so this is the one place that sees to it.
    function listChanged() {
      treeLeads({}, true).catch(() => {}); // the next change writes it
    }

    // Apply `ops` ([[name, ...args], ...]) to a site's ledger. `L`, when
    // given, is this panel's copy, refreshed in place with the ledger as now
    // stored. `mirror` also writes the reading copy beside the bundles.
    // Answers each op's answer, in order.
    async function apply(siteName, L, ops, mirror) {
      const r = await ask({ type: 'fha-batch', site: siteName, ops });
      if (!r.ok) throw r.storage ? storageFailed(r.what === 'read' ? 'read' : 'save', r.error) : new Stop(r.error);
      if (L) {
        for (const k of Object.keys(L)) delete L[k];
        Object.assign(L, r.L);
      }
      if (mirror) writeMirror(siteName, r.L);
      return r.results;
    }

    // The ledger as stored (nothing changes). A new copy, or `L` refreshed.
    async function refresh(siteName, L) {
      const into = L || {};
      await apply(siteName, into, [['get']], false);
      return into;
    }

    // The last change of a run that is ending anyway: a failure here is said
    // by the caller's own message, never thrown over it.
    async function applyQuietly(siteName, L, ops) {
      try {
        await apply(siteName, L, ops, true);
      } catch (e) {
        /* the run is already stopping; its message stands */
      }
    }

    const writeMirror = (siteName, L) => writeJson(CB().SITES[siteName].ledgerFile, CB().ledgerFileBody(siteName, L));

    // Answers where the file goes, or '' when it cannot be written: these
    // files are for reading, and nothing depends on them.
    const writeJson = async (name, body) => (await FHA.treeLeads.writeJson(hooks.folder(), name, body)).file;

    // ── the tab ──────────────────────────────────────────────────────────────

    // Watches the tab for "finished loading" for the whole of one page's load,
    // across its check-ins, so a finish that comes between two of them is
    // never lost. wait(ms) is true if the page finished, false if ms ran out.
    function watchLoad(tabId) {
      let finished = false;
      let wake = null;
      const onUpd = (id, info) => {
        if (id === tabId && info && info.status === 'complete') {
          finished = true;
          if (wake) wake();
        }
      };
      chrome.tabs.onUpdated.addListener(onUpd);
      return {
        wait(ms) {
          if (finished) return Promise.resolve(true);
          return new Promise((resolve) => {
            const timer = setTimeout(() => {
              wake = null;
              resolve(finished);
            }, ms);
            wake = () => {
              clearTimeout(timer);
              wake = null;
              resolve(true);
            };
          });
        },
        again() {
          finished = false;
        },
        stop() {
          chrome.tabs.onUpdated.removeListener(onUpd);
        },
      };
    }

    // A page the batch must never wait through or reload: a security check,
    // a busy or error page, a sign-in wall, another site. The checks that
    // follow every load say which, and stop the batch at once.
    function stopPage(siteName, tab) {
      if (CHECK_RE.test(tab.title || '') || BUSY_RE.test(tab.title || '')) return true;
      if (!SITE_UI[siteName].hostRe.test(tab.url || '')) return true;
      try {
        return SIGNIN_RE.test(new URL(tab.url).pathname);
      } catch (e) {
        return false;
      }
    }

    // Wait for the tab to finish loading, checking in a second and a third
    // time before a slow connection costs the owner the batch (see
    // PACING.loadTimeoutMs). A check-in that finds the tab complete (the event
    // was missed) carries on; one that finds a block page stops waiting so
    // the usual checks stop the batch; the third loads the page once more.
    // Throws Stop with slowPage set only when all three have failed.
    async function awaitLoad(siteName, tabId, navigate) {
      const watch = watchLoad(tabId);
      try {
        await navigate();
        for (const step of CB().loadSteps()) {
          if (step.say) say(siteName, step.say, 'warn');
          if (step.reload) {
            watch.again();
            // Sent to the queued address again, never tabs.reload: a page that
            // has not started to arrive leaves the tab holding the PREVIOUS
            // record, and reload would fetch that one instead.
            await navigate();
          }
          if (await watch.wait(step.waitMs)) return;
          halted();
          const tab = await hooks.getTab(tabId);
          if (!tab) throw new Stop('the batch’s tab was closed');
          if (tab.status === 'complete' || stopPage(siteName, tab)) return;
        }
      } finally {
        watch.stop();
      }
      throw Object.assign(new Stop('the page did not finish loading'), { slowPage: true });
    }

    // Send the batch's tab to `url` as a person would, let it settle, and
    // refuse to go on past a sign-in page, a security check or another site.
    async function goTo(siteName, url) {
      const name = CB().SITES[siteName].name;
      const tabId = active.tabId;
      if (hooks.state.tabId !== tabId) throw new Stop('the panel was moved to another tab');
      await awaitLoad(siteName, tabId, () => new Promise((resolve, reject) => chrome.tabs.update(tabId, { url }, () =>
        (chrome.runtime.lastError
          ? reject(new Stop('the batch’s tab could not be moved on (' + chrome.runtime.lastError.message + ')'))
          : resolve()))));
      await nap(CB().between(CB().PACING.settleMs));
      const tab = await hooks.getTab(tabId);
      if (!tab) throw new Stop('the batch’s tab was closed');
      if (CHECK_RE.test(tab.title || '')) throw new Stop(name + ' showed a security check page');
      if (BUSY_RE.test(tab.title || '')) {
        const slow = /429|too many requests|503|unavailable/i.test(tab.title);
        // A "slow down" page is counted where it is met, as every other
        // slow-down is - never left to the run's stop, which skips the count
        // when another window's break is already ahead (PR #231 audit W1, a
        // regression of #224 F2: the third in a row must get the long break).
        if (slow) await slowDownBreak(siteName, null);
        const e = new Stop(name + ' answered with a busy or error page ("' + String(tab.title).slice(0, 80) + '")',
          slow ? 'slowdown' : 'stop');
        e.atRecord = true;
        throw e;
      }
      if (!SITE_UI[siteName].hostRe.test(tab.url || '')) throw new Stop('the tab ended up outside ' + name);
      let path = '';
      try {
        path = new URL(tab.url).pathname;
      } catch (e) {
        /* checked above */
      }
      if (SIGNIN_RE.test(path)) throw new Stop(name + ' asked you to sign in');
    }

    // Between steps: has the owner paused, switched batches off, or another
    // window taken the batch over?
    function halted() {
      if (active.off) throw new Stop('batch downloads were switched off in this browser', 'halt');
      if (active.lost) throw new Stop(active.lost, 'halt');
      if (active.stop) throw new Paused();
    }

    // Before each request: the ledger as stored now (a slow-down another
    // window met, a record it changed), and a break it recorded that is still
    // ahead is taken (PR #224 Codex 4504415455). Read again after every
    // sleep: a longer break stored while this one slept is taken too, before
    // any request (PR #224 audit F1).
    async function honourStoredBreak(siteName, L) {
      for (;;) {
        await refresh(siteName, L);
        if (!(L.pacing && CB().isCooldown(L.pacing) && L.pacing.resumeAt > Date.now())) return;
        await sleepUntil(siteName, L, L.pacing.resumeAt, breakLabel(siteName, L.pacing.resumeReason));
      }
    }

    // A "slow down": counted, and its break (30 minutes, or about four hours
    // for the third in a row) chosen from the count every window has kept
    // (PR #224 audit F2). Answers the plan.
    async function slowDownBreak(siteName, L) {
      return (await apply(siteName, L, [['rateLimit']], true))[0];
    }

    // The ordinary gap after a capture - or a "slow down" break another
    // window recorded meanwhile, which it never shortens.
    async function captureGap(siteName, L) {
      return (await apply(siteName, L, [['afterCapture']], true))[0];
    }

    async function sleepUntil(siteName, L, until, label) {
      while (Date.now() < until) {
        halted();
        await holdLease(siteName);
        say(siteName, label + '. Next about ' + fmtWhen(until) + '. ' + countsLine(L));
        await nap(Math.min(1000, until - Date.now()));
      }
    }

    // ── Newspapers.com: the member's own clippings ──────────────────────────

    async function readClippingsList(L) {
      if (L.listComplete) return;
      await goTo('newspapers', SITE_UI.newspapers.listUrl);
      await hooks.injectContent(active.tabId);
      let pages = 0;
      while (!L.listComplete) {
        halted();
        await honourStoredBreak('newspapers', L);
        if (++pages > CB().NP_LIST_MAX_PAGES) {
          throw new Stop('your clippings list is longer than one Start reads (' + CB().NP_LIST_MAX_PAGES * 24 +
            ' clippings); press Start again to read on from where it stopped');
        }
        await holdLease('newspapers');
        say('newspapers', 'Reading your clippings list (' + L.order.length + ' so far)…');
        // The list as it is when this page is asked for: "Read my clippings
        // list again" pressed in another window meanwhile makes the page
        // stale, and the list is read again from its start.
        const epoch = L.listEpoch || 0;
        let r;
        try {
          r = await hooks.sendToTab(active.tabId, { action: 'newspapersList', cursor: L.listCursor, user: L.user });
        } catch (e) {
          r = { ok: false, error: 'the page did not answer (' + e.message + ')' };
        }
        if (!r || !r.ok) {
          const why = (r && r.error) || 'no answer from the page';
          if (CB().classifyError(why) === 'slowdown') {
            await slowDownBreak('newspapers', L);
            throw new Stop('Newspapers.com asked us to slow down while your clippings list was read', 'slowdown');
          }
          throw new Stop('could not read your clippings list: ' + why);
        }
        await apply('newspapers', L, [['listPage', { epoch, user: r.user, clippings: r.clippings,
          nextCursor: r.nextCursor, more: r.more }]], false);
        if (!L.listComplete) await nap(CB().between(CB().PACING.listPauseMs));
      }
      await apply('newspapers', L, [['log', 'list read: ' + L.order.length + ' clippings by ' + L.user]], true);
    }

    // ── one batch at a time, across every panel window ──────────────────────
    // The capture panel can be open in several windows; each could start a
    // batch of its own, and two would ask a site twice as often. A running
    // batch holds a lease kept by the service worker, renewed at every step;
    // another window's Start is refused while it is held. The worker answers
    // one intent at a time, so two Starts pressed together cannot both win.
    // While the run goes, this panel keeps a port open to the worker: a panel
    // closed mid-run lets the lease go at once. A lease whose worker was
    // stopped meanwhile runs out instead (lib/batch-store.js LEASE_MS).
    let port = null;
    function lease(action, siteName) {
      return ask({ type: 'fha-batch-lease', action, owner: me, site: siteName || null });
    }
    function openPort() {
      if (port || !chrome.runtime.connect) return;
      try {
        port = chrome.runtime.connect({ name: 'fha-batch-run:' + me });
        port.onDisconnect.addListener(() => {
          void chrome.runtime.lastError;
          port = null;
        });
      } catch (e) {
        port = null;
      }
    }
    function closePort() {
      const p = port;
      port = null;
      if (p) {
        try {
          p.disconnect();
        } catch (e) {
          /* already gone */
        }
      }
    }

    // Renewed at every step and once a minute on a timer (a long capture
    // waiting out a site's slow-downs must not let it run out), at most once
    // a minute. If another window holds it now, this run stops at its next
    // step instead of taking it back.
    let leaseAt = 0;
    async function holdLease(siteName, force) {
      if (!active || (!force && Date.now() - leaseAt < 60 * 1000)) return;
      leaseAt = Date.now();
      const run = active;
      openPort();
      const r = await lease('renew', siteName);
      if (!r.ok && r.lost) run.lost = 'another panel window started a batch while this one ran, so this one stopped';
      else if (!r.ok && r.storage) throw storageFailed('save', r.error);
    }
    async function dropLease() {
      closePort();
      await lease('release');
    }

    // ── the run ──────────────────────────────────────────────────────────────

    // A capture saving or the panel reading a page: the batch would move the
    // tab out from under it.
    function panelBusy() {
      const st = hooks.state;
      if (st.busy) return 'A capture is still saving. Press Start once it says where it was saved.';
      if (st.rereading || st.navInFlight) return 'The panel is still reading the page. Press Start in a moment.';
      return null;
    }

    function onSite(siteName, tab) {
      return !!(tab && SITE_UI[siteName].hostRe.test(tab.url || ''));
    }

    function openOneLine(siteName) {
      const name = CB().SITES[siteName].name;
      return 'Open ' + (/^[aeiou]/i.test(name) ? 'an ' : 'a ') + name + ' page in this window, then press Start.';
    }

    // Start pressed while the panel is on a tab that is not on the site:
    // when the tab in front of her is, the batch does the Re-read page she
    // would have been told to press, and moves that tab. Pressing Start is
    // her own say-so for the panel to move (panel.js, the owner's 0.6.6
    // rule), but never over what she typed in the form: a Re-read empties it.
    // First the checks that ask nothing of anyone: answers whether the move
    // may go ahead, the reason said when not.
    async function mayMoveToFront(siteName) {
      const front = await hooks.queryActiveTab();
      if (!front || !front.id || !onSite(siteName, front)) {
        say(siteName, openOneLine(siteName), 'warn');
        return false;
      }
      if (hooks.formHoldsTyping()) {
        say(siteName, 'Start would clear what you typed in the form. Save or clear it, then press Start.', 'warn');
        return false;
      }
      return true;
    }

    // Then, with the batch claimed: the Re-read reads the site's page (on
    // Newspapers.com it asks the site about the page's clippings), so it
    // waits for everything the run itself waits for first - a break the
    // site asked for, the switch, a capture or read under way. During a
    // break it says when Start can go ahead, and asks nothing. Answers the
    // tab the panel is now on, or null with the reason said.
    async function moveToFront(siteName) {
      const name = CB().SITES[siteName].name;
      const L = await refresh(siteName);
      if (L.pacing && L.pacing.resumeAt > Date.now()) {
        say(siteName, breakLabel(siteName, L.pacing.resumeReason) + '. Press Start after about ' +
          fmtWhen(L.pacing.resumeAt) + '. ' + countsLine(L), 'warn');
        return null;
      }
      if (switchedOff) {
        say(siteName, 'Batch downloads were switched off in this browser. Reopen the panel.', 'warn');
        return null;
      }
      if (panelBusy()) {
        say(siteName, panelBusy(), 'warn');
        return null;
      }
      // Asked again: she may have typed, or clicked away, meanwhile.
      if (!(await mayMoveToFront(siteName))) return null;
      say(siteName, 'Reading the ' + name + ' page in front of you…', '');
      let r;
      try {
        r = await hooks.reread();
      } catch (e) {
        r = { ok: false, error: e.message };
      }
      if (r && r.busy) {
        say(siteName, panelBusy() || 'The panel is still reading the page. Press Start in a moment.', 'warn');
        return null;
      }
      if (!r || !r.ok) {
        say(siteName, 'Could not read the ' + name + ' page in front of you (' + ((r && r.error) || 'no answer') +
          '), so the batch did not start. Reload that page, then press Start.', 'warn');
        return null;
      }
      // Reading the page asked the site a question of its own (her clippings
      // on a Newspapers.com page) and was told to slow down: the break is
      // counted and taken as the run takes one, and nothing more is asked.
      if (r.slowDown) {
        const slowSite = SITE_UI[r.slowSite] ? r.slowSite : siteName;
        const slowL = {};
        await slowDownBreak(slowSite, slowL);
        say(siteName, breakLabel(slowSite, slowL.pacing.resumeReason) + '. Press Start after about ' +
          fmtWhen(slowL.pacing.resumeAt) + '.', 'warn');
        return null;
      }
      const tabId = hooks.state.tabId;
      if (tabId !== r.tabId || !onSite(siteName, await hooks.getTab(tabId))) {
        say(siteName, 'The panel ended up on a page that is not on ' + name + ', so the batch did not start. ' +
          openOneLine(siteName), 'warn');
        return null;
      }
      return tabId;
    }

    async function run(siteName) {
      if (active) {
        say(siteName, 'Another batch is running. Press its Pause, wait until it has stopped, then press Start here.', 'warn');
        return;
      }
      if (panelBusy()) {
        say(siteName, panelBusy(), 'warn');
        return;
      }
      if (switchedOff) {
        say(siteName, 'Batch downloads were switched off in this browser. Reopen the panel.', 'warn');
        return;
      }
      let tabId = hooks.state.tabId;
      const tab = tabId ? await hooks.getTab(tabId) : null;
      // The panel is on another tab: the site's page in front of her becomes
      // the batch's tab, as Re-read page would make it - once this window
      // holds the batch (below), so nothing is read while another runs.
      const move = !onSite(siteName, tab);
      if (move && !(await mayMoveToFront(siteName))) return;
      if (active || starting) return;
      starting = true;
      let claim;
      try {
        // Lists waiting in the download folder join the queues first. Never a
        // reason not to start: a check that fails says so in its own line.
        await checkLists(true);
        claim = await lease('claim', siteName);
        if (claim.ok && move) {
          let moved = null;
          try {
            moved = await moveToFront(siteName);
          } catch (e) {
            say(siteName, 'Did not start: ' + e.message + ', so nothing was downloaded. Close the panel and open ' +
              'it again, then press Start.', 'error');
          }
          if (!moved) {
            // The claim wrote a lease: let it go, or another window would
            // wait out its ten minutes for a batch that never started.
            await dropLease().catch(() => {});
            return;
          }
          tabId = moved;
        }
      } catch (e) {
        claim = { ok: false, error: e.message };
      } finally {
        starting = false;
      }
      if (claim.ok) {
        await runClaimed(siteName, tabId);
        return;
      }
      if (claim.lease) {
        say(siteName, 'A batch is running in another window (or was, until a few minutes ago). Pause it there, ' +
          'or wait until about ' + fmtWhen(claim.lease.until) + ', then press Start here.', 'warn');
        return;
      }
      say(siteName, 'Did not start: ' + (claim.storage ? storageFailed('save', claim.error).message : claim.error) +
        ', so nothing was downloaded. Close the panel and open it again, then press Start.', 'error');
    }

    // The run itself, once this window holds the batch.
    async function runClaimed(siteName, tabId) {
      const lib = CB().SITES[siteName];
      if (panelBusy()) {
        say(siteName, panelBusy(), 'warn');
        // The claim wrote a lease: let it go, or another window would wait
        // out its ten minutes for a batch that never started.
        await dropLease().catch(() => {});
        return;
      }
      active = { site: siteName, tabId, stop: false, fails: 0 };
      leaseAt = 0;
      let leaseTimer = null;
      buttons();
      hooks.setDriving(true);
      let L = null;
      // Whether a capture was pressed in this run (what a storage failure
      // has to say).
      let downloaded = false;
      active.onCapture = () => { downloaded = true; };
      try {
        // The first renewal too is the run's: if it fails, the run ends as
        // any run does - its lease let go, Start free again.
        await holdLease(siteName, true);
        leaseTimer = setInterval(() => holdLease(siteName, true).catch(() => {}), 60 * 1000);
        // Pacing made ready; the records saved in part last time are asked
        // about and captured again now.
        L = {};
        await apply(siteName, L, [['start']], false);
        // What was set aside before this run is not this run's to report.
        const asideBefore = new Set(L.order.filter((k) => L.items[k].state === 'failed'));
        // The back-off: after a "slow down", no request before the break is over.
        if (L.pacing.resumeAt > Date.now()) {
          await sleepUntil(siteName, L, L.pacing.resumeAt, breakLabel(siteName, L.pacing.resumeReason));
        }
        if (siteName === 'newspapers') await readClippingsList(L);
        if (!CB().nextPending(L)) {
          say(siteName, 'Nothing to download. ' + countsLine(L) + (SITE_UI[siteName].empty ? ' ' + SITE_UI[siteName].empty : ''), 'warn');
          return;
        }
        // A record refused with "sign in" / "subscription" words: her session,
        // or a paper her subscription does not cover? The next record says
        // (fifth audit Y1). If it is refused so too, it is the session: the
        // run stops, and neither counts. If it comes through, or is set aside
        // or tried again for a cause of its own, the refusal was that
        // record's alone: it counts as one, and the run goes on without it.
        // With no next record to ask, or a run cause stopping the next one,
        // the run stops and nothing counts.
        let probe = null;
        const passed = new Set();
        for (let looked = 0; ; looked++) {
          await honourStoredBreak(siteName, L);
          const item = CB().nextPending(L, probe ? new Set([...passed, probe.key]) : passed);
          if (!item) {
            if (probe) throw new Stop(probe.why);
            break;
          }
          halted();
          if (looked >= CB().MAX_PER_RUN) throw new Stop('one Start looks at most ' + CB().MAX_PER_RUN + ' records; press Start again');
          active.answered = false;
          try {
            await one(siteName, L, item);
          } catch (e) {
            if (!(e instanceof Stop && e.signIn)) throw e;
            if (probe) throw new Stop(probe.why);
            probe = { key: item.key, why: e.message };
            continue;
          }
          // Only a record the site answered settles it: one Seen It holds,
          // or one set aside before any request, says nothing about her
          // session - the probe asks the next (sixth audit Z1).
          if (probe && active.answered) {
            await refusedAlone(siteName, L, probe.key);
            passed.add(probe.key);
            probe = null;
          }
        }
        await apply(siteName, L, [['clearGap'], ['log', 'finished: ' + countsLine(L)]], true);
        const c = CB().counts(L);
        const kept = await treeLeads({}, true).catch(() => null);
        const added = FHA.treeLeads.setAsideLeads(CB(), { [siteName]: { items: L.items,
          order: L.order.filter((k) => !asideBefore.has(k)) } }, FHA.loginValues.stripLoginValues).length;
        const unwritten = added && kept ? leadsFailed(kept.error) : '';
        say(siteName, 'Finished. ' + countsLine(L) + passedOver() +
          (active.slowSkipped ? ' ' + CB().slowSkipsLine(active.slowSkipped) : '') +
          (c.failed ? ' The set-aside ones, with the reasons, are in ' + lib.ledgerFile + ' in the download folder.' : '') +
          (added && kept && kept.file ? ' ' + plural(added, 'record', 'records') + ' this run could not save ' +
            (added === 1 ? 'is' : 'are') + ' listed in ' + kept.file + '.' : '') +
          (unwritten ? ' ' + unwritten : ''),
          c.failed || active.lacking ? 'warn' : 'ok');
      } catch (e) {
        if (e instanceof Stop && e.kind === 'storage') {
          // Nothing more is downloaded, and nothing more is written.
          say(siteName, (downloaded ? 'Stopped: ' + e.message + ', so nothing more was downloaded. The last record ' +
            'may have been saved without being noted; if so, the next Start saves it again. '
            : 'Did not start: ' + e.message + ', so nothing was downloaded. ') +
            'Free some space in the browser (or restart it), then press Start again.', 'error');
          return;
        }
        if (e instanceof Paused) {
          if (L) await applyQuietly(siteName, L, [['log', 'paused']]);
          say(siteName, 'Paused. ' + countsLine(L) + passedOver() + ' Press Start to carry on.', active && active.lacking ? 'warn' : '');
        } else {
          const slow = e instanceof Stop && e.kind === 'slowdown';
          if (L) {
            // A halt (switched off, another window took over) keeps the pacing:
            // a break under way is still owed when batches start again. A
            // "slow down" seen before any capture (a busy page, the list):
            // the break starts now if it has not already.
            const ops = slow ? [['rateLimit', { unlessAhead: true }]] : e.kind !== 'halt' ? [['clearGap']] : [];
            await applyQuietly(siteName, L, ops.concat([['log', 'STOPPED: ' + e.message]]));
          }
          say(siteName, 'Stopped: ' + e.message + '. ' + (slow
            ? 'Press Start to carry on; it waits until about ' + fmtWhen((L.pacing || {}).resumeAt) + ' before its next request. '
            : e.kind === 'halt' ? ''
              : 'Look at the tab (signed in? a security check?), then press Start to carry on. ') + countsLine(L) + passedOver() +
            (active && active.slowSkipped ? ' ' + CB().slowSkipsLine(active.slowSkipped) : ''), 'error');
        }
      } finally {
        if (leaseTimer) clearInterval(leaseTimer);
        active = null;
        hooks.setDriving(false);
        buttons();
        await dropLease().catch(() => {});
      }
    }

    // One queued record: Seen It first, then the tab, then Capture.
    async function one(siteName, L, item) {
      const lib = CB().SITES[siteName];
      await holdLease(siteName, true);
      halted();
      // The address is rebuilt from the record's checked id every time, never
      // taken as stored: a queue kept by an older copy of the add-on may hold
      // any address at all.
      const url = lib.keyOf(item) ? lib.urlOf(item) : null;
      if (!url) {
        await setAside(siteName, L, item, 'its id or address is not one the batch can save as the record queued');
        return;
      }
      // A record saved in part before is held only once what was missing is
      // saved: its scan (img:/fsimg:), or for a memorial every photo (fag:,
      // which Seen It claims only then).
      const sk = item.again && item.imageKey ? item.imageKey : lib.seenIt(item);
      const held = (await hooks.seenItHeld([sk]))[sk];
      if (held) {
        await apply(siteName, L, [['markHeld', item.key, held.where === 'archive'
          ? 'in the archive' + (held.source ? ', source ' + held.source : '')
          : 'waiting in the inbox to be filed']], true);
        active.fails = 0;
        active.held = (active.held || 0) + 1;
        return;
      }
      say(siteName, 'Saving ' + (item.title || lib.name + ' ' + item.key) + '… ' + countsLine(L));
      try {
        await goTo(siteName, url);
      } catch (e) {
        // A busy or error page at this record's address stops the run (and
        // takes the break on a "slow down"); the same page there again on a
        // later Start sets the record aside, so it never holds up the rest.
        // Counted as the site's trouble with this record, as a 5xx is: set
        // aside after MAX_TROUBLE_TRIES Starts, with the same words (third
        // audit M2). The run still stops (and takes its break on a 503).
        // A page that never loaded in three check-ins (a slow connection) is
        // skipped and the batch goes on - the owner is told which ones to
        // redo - unless MAX_FAILS_IN_A_ROW in a row never loaded: then the
        // connection is gone or the site is holding us off, and the batch
        // stops rather than hammer on (countFail, as for any record that
        // cannot be saved).
        if (e instanceof Stop && e.slowPage) {
          (active.slowSkipped = active.slowSkipped || []).push(item.title || lib.name + ' ' + item.key);
          await setAside(siteName, L, item, CB().slowPageWords());
          return finishRecord(siteName, L);
        }
        if (e instanceof Stop && e.atRecord) {
          const [stops] = await apply(siteName, L, [['markRefused', item.key]], false);
          if (stops >= CB().MAX_TROUBLE_TRIES) {
            await apply(siteName, L, [['markSetAside', item.key, troubleWords(siteName, stops, e.message)]], true);
          }
        }
        throw e;
      }
      let page = await hooks.readPage();
      // A page that finished loading but has not shown its record yet (a
      // slow script on a slow line) is read again, twice, before it is
      // judged; the site is asked nothing more, only the open tab is read.
      const flag = item.mediaId ? SITE_UI[siteName].mediaPrefillFlag
        : item.imageId ? SITE_UI[siteName].imagePrefillFlag : item.memoryId ? SITE_UI[siteName].memoryPrefillFlag
          : item.collabPid ? SITE_UI[siteName].collabPrefillFlag : SITE_UI[siteName].prefillFlag;
      // A Memories item or Collaborate page is told by its address alone, so it
      // must also say that what Capture reads is drawn. A count of 0 is waited on
      // as well: the page may not have counted yet.
      const drawnLate = !!(item.memoryId || item.collabPid);
      const showsRecord = (pg) => pg.ok && flag && pg.prefill[flag] && (!drawnLate || pg.prefill.familysearchReady);
      for (let again = 1; again <= 2 && !page.slowDown && !showsRecord(page); again++) {
        say(siteName, 'This page is slow to show its record. Waiting a little longer (' + (again + 1) + ' of 3).', 'warn');
        await nap(CB().PACING.readRetryMs);
        halted();
        page = await hooks.readPage();
      }
      // A "slow down" met while the page was read (its FamilySearch image
      // check, its clippings): the break comes before any more requests.
      if (page.slowDown) {
        await slowDownBreak(siteName, L);
        throw new Stop(lib.name + ' asked us to slow down while the page was being read', 'slowdown');
      }
      // A page the panel cannot read at all stops the run (the next one would
      // fare no better), and never counts against the record: offline, the
      // tab shows the browser's own error page, which no record caused
      // (fifth audit Y2). A page that reads but is not a record is set aside.
      if (!page.ok) throw new Stop(page.error + ' (' + url + ')');
      // The site served this record's page: what follows is its answer.
      active.answered = true;
      if (item.collabPid && page.prefill.familysearchNothing && page.prefill[flag] === item.collabPid) {
        await apply(siteName, L, [['markNothing', item.key, 'FamilySearch counts no notes or discussions for this person']], true);
        active.fails = 0;
        active.nothing = (active.nothing || 0) + 1;
        return finishRecord(siteName, L);
      }
      // A gallery item that is a copy of a Newspapers.com clipping: the
      // original is what is saved, by the Newspapers.com batch. Only when
      // the tab still shows the item queued: one Ancestry sent on to another
      // item is refused by Capture below, as it always was, and never marks
      // this item done or queues the other item's clipping for her person.
      if (item.mediaId && pageIsQueued(siteName, item, page.url) &&
          page.prefill[SITE_UI[siteName].mediaPrefillFlag] && page.prefill.ancestryNewspapersClip &&
          await sendToClippingBatch(siteName, L, item, page.prefill.ancestryNewspapersClip)) {
        return finishRecord(siteName, L);
      }
      // A Find a Grave Index entry: the memorial is what is saved, by the
      // Find a Grave batch. Only when the tab still shows the entry queued,
      // as for a clipping above: one the site sent on to another entry is
      // refused by Capture below, never marked done for the other's memorial.
      const other = page.elsewhere;
      if (!item.mediaId && other && other.kind === 'memorial' && (siteName === 'ancestry' || siteName === 'familysearch') &&
          pageIsQueued(siteName, item, page.url) &&
          await sendToMemorialBatch(siteName, L, item, other)) {
        return finishRecord(siteName, L);
      }
      // An original found through another record (a clipping on Ancestry, a
      // memorial an index entry names): the people it was found for
      // (`foundFor`, kept apart from the people every other queueing adds)
      // are ticked on its form, as the panel's "Open it on …" does. A
      // memorial queued only some other way keeps the memorial's own people.
      // A record from a list (`| foundFor: …`) is ticked for its person too,
      // on any site.
      if (Array.isArray(item.foundFor) && item.foundFor.length) hooks.addPeople(item.foundFor);
      let out;
      if (!flag || !page.prefill[flag]) {
        out = { ok: false, error: item.mediaId
          ? 'the page it opened is not a photo or document page (it may have been removed, or made private)'
          : item.imageId ? 'the page it opened is not a film image page (it may have moved or been removed)'
          : item.memoryId ? 'the page it opened is not a Memories item (it may have been removed, or made private)'
          : item.collabPid ? 'the page it opened is not a Collaborate page (the person may have been merged or removed)'
          : 'the page it opened is not a record page (it may have moved or been removed)' };
      } else {
        if (active.onCapture) active.onCapture();
        out = await hooks.capture(lib.captureKey(item));
      }
      out = out || { ok: false, error: 'nothing was saved' };
      // The site said "slow down" during this capture, saved or not: the
      // break comes before the next request, whatever else went wrong.
      // Each batch site whose host said it gets its own break, stored on its
      // own ledger; this run takes the break only if its own site is among
      // them. A Find a Grave page's pictures from ancestrycdn.com that met a
      // "slow down" hold Ancestry back, never Find a Grave (Codex 4504894210,
      // finishing second audit N4): Ancestry's batch, in any window, takes
      // that break before its next request, as it takes every break its
      // ledger holds.
      const sites = Array.isArray(out.slowDownSites) ? out.slowDownSites : [];
      for (const other of sites) if (other !== siteName) await recordSlowDown(other);
      const metSlowDown = !!(out.rateHits > 0 ||
        (sites.length ? sites.indexOf(siteName) >= 0 : out.slowDown));
      if (out.ok) {
        const bundle = siteName === 'newspapers'
          ? ((out.results || []).find((r) => r.ok) || {}).bundle : out.bundle;
        await apply(siteName, L, [out.partial
          ? ['markPartial', item.key, bundle || '(staged)', out.note || null, out.imageKey || null]
          : ['markDone', item.key, bundle || '(staged)', out.note || null]].concat(out.lacks ? [['markLacks', item.key, out.lacks]] : []), false);
        if (out.lacks) {
          (active.lacking = active.lacking || []).push(Object.assign({ title: item.title || lib.name + ' ' + item.key, partial: !!out.partial }, out.lacks));
        }
        active.fails = 0;
        if (metSlowDown) {
          await slowDownBreak(siteName, L);
          throw new Stop(lib.name + ' asked us to slow down while this one was saved', 'slowdown');
        }
        // The record page itself loaded, so its session is there: only an
        // unmistakable lost login (401, "asked you to sign in") stops the
        // run - never a download refused for one collection (an Ancestry
        // 403 says "sign in ... or the collection may not allow downloads").
        if (/asked you to sign in|HTTP 401/i.test(out.note || '')) {
          throw new Stop(lib.name + ' asked you to sign in (the last one was saved without its image; it is tried ' +
            'again at the next Start)');
        }
      } else {
        const why = out.error || 'nothing was saved';
        // Sorted on the cause, never on the advice around it (PR #224 X1).
        const cause = out.cause || why;
        const kind = metSlowDown ? 'slowdown' : CB().classifyError(cause);
        if (kind === 'slowdown') {
          await slowDownBreak(siteName, L);
          throw new Stop(lib.name + ' asked us to slow down (' + why + ')', 'slowdown');
        }
        if (kind === 'stop' || kind === 'refused') {
          // Stop at the first one, with its cause. The same record stopping
          // the batch again on a later Start is set aside instead, so one
          // record can never hold up the rest of the queue (a real outage
          // still stops the run, at the next record). A lost login never
          // counts against a record.
          await stopAtRecord(siteName, L, item, why, cause);
        } else if (kind === 'retry') {
          // A film picture that broke off gets as many tries as a record's.
          await apply(siteName, L, [['markRetry', item.key, why,
            /did not finish downloading/.test(why) ? CB().MAX_PARTIAL : undefined]], false);
          countFail(why);
        } else {
          await setAside(siteName, L, item, why);
        }
      }
      return finishRecord(siteName, L);
    }

    // Whether the tab's address is the queued record's own page: a shortcut
    // that acts on what the page says (it is a copy of a clipping, an index
    // of a memorial) must never act for a record the site sent the tab away
    // from. A gallery item: the media id in the viewer's /media/{id} path. An
    // Ancestry record: /search/collections/{dbId}/records/{recordId}, or
    // /discoveryui-content/view/{recordId}:{dbId}. A FamilySearch record:
    // ark:/61903/1:1:{fsId}, in any case. Anything else is not the one queued;
    // a film image is a copy or index of nothing, so no shortcut asks about one.
    function pageIsQueued(siteName, item, url) {
      let u;
      try {
        u = new URL(String(url || ''));
      } catch (e) {
        return false;
      }
      const path = u.pathname;
      if (item.mediaId) {
        const m = /\/media\/([0-9a-f-]{36})\/?$/i.exec(path);
        return !!m && m[1].toLowerCase() === String(item.mediaId).toLowerCase();
      }
      const num = (v) => (/^\d+$/.test(String(v)) ? String(Number(v)) : null);
      if (siteName === 'ancestry') {
        let db = null;
        let rid = null;
        let m = /^\/search\/collections\/(\d+)\/records\/(\d+)\/?$/.exec(path);
        if (m) [db, rid] = [m[1], m[2]];
        m = /^\/discoveryui-content\/view\/(\d+):(\d+)\/?$/.exec(path);
        if (m) [rid, db] = [m[1], m[2]];
        return db != null && num(db) === num(item.dbId) && num(rid) === num(item.recordId);
      }
      if (siteName === 'familysearch') {
        const m = /\/ark:\/61903\/1:1:([A-Za-z0-9-]+)\/?$/.exec(decodeURIComponent(path));
        return !!m && m[1].toUpperCase() === String(item.fsId || '').toUpperCase();
      }
      return false;
    }

    // A gallery item whose viewer page links the Newspapers.com clipping it
    // is a copy of. The archive holding that clipping makes the item done;
    // otherwise the clipping is queued in the Newspapers.com batch (whoever
    // made it), with the people the item was queued for, and the item is
    // done here: its copy is never saved as well. False when the link names
    // no clipping the Newspapers.com batch can open (the item is then saved
    // from Ancestry as before).
    async function sendToClippingBatch(siteName, L, item, clip) {
      const url = CB().npClipUrl(clip && clip.url);
      const id = url && CB().npClipIdOf(url);
      if (!id || id !== String(clip.clippingId)) return false;
      const ck = 'clip:' + id;
      const held = (await hooks.seenItHeld([ck]))[ck];
      if (held) {
        await apply(siteName, L, [['markHeld', item.key, (held.where === 'archive'
          ? 'in the archive' + (held.source ? ', source ' + held.source : '')
          : 'waiting in the inbox to be filed') + ', as Newspapers.com clipping ' + id]], true);
      } else {
        await apply('newspapers', null, [['addFound', [{ id, url, title: item.title || '', persons: item.persons || [],
          foundFor: item.persons || [] }],
          'gallery: ' + ((item.persons || [])[0] || item.key), 'from an Ancestry gallery']], true);
        await apply(siteName, L, [['markDone', item.key, '(sent to the Newspapers.com batch)',
          'a copy of Newspapers.com clipping ' + id + '; the Newspapers.com batch saves the original']], true);
      }
      active.fails = 0;
      return true;
    }

    // A Find a Grave Index entry whose memorial is known (`mem`, the panel's
    // note: { kind: 'memorial', id, url }). The archive holding the memorial
    // with its photos makes the entry done; otherwise the memorial is queued
    // in the Find a Grave batch, with the people the entry was queued for,
    // and the entry is done here. A memorial known without its photos
    // (fagidx:) is queued too: the Find a Grave batch saves the photos.
    // False when the note names no memorial the Find a Grave batch can open.
    async function sendToMemorialBatch(siteName, L, item, mem) {
      const m = /^https:\/\/www\.findagrave\.com\/memorial\/(\d+)(?:\/([A-Za-z0-9_-]{1,120}))?/.exec(String(mem.url || ''));
      if (!m || String(Number(m[1])) !== String(mem.id)) return false;
      const id = String(Number(m[1]));
      const fk = 'fag:' + id;
      const held = (await hooks.seenItHeld([fk]))[fk];
      if (held) {
        await apply(siteName, L, [['markHeld', item.key, (held.where === 'archive'
          ? 'in the archive' + (held.source ? ', source ' + held.source : '')
          : 'waiting in the inbox to be filed') + ', as Find a Grave memorial ' + id]], true);
      } else {
        await apply('findagrave', null, [['addRecords', [{ memorialId: id, slug: m[2] || '', title: item.title || '',
          persons: item.persons || [], foundFor: item.persons || [] }],
          'index: ' + ((item.persons || [])[0] || item.key), 'from a Find a Grave Index entry']], true);
        await apply(siteName, L, [['markDone', item.key, '(sent to the Find a Grave batch)',
          'an index of Find a Grave memorial ' + id + '; the Find a Grave batch saves the memorial and its photos']], true);
      }
      active.fails = 0;
      return true;
    }

    // After a record, whatever became of it: the gap before the next one.
    async function finishRecord(siteName, L) {
      const plan = await captureGap(siteName, L);
      if (CB().nextPending(L)) await sleepUntil(siteName, L, plan.until, breakLabel(siteName, plan.kind));
    }

    // The run stops at this record (throws Stop) - unless it has stopped the
    // batch here MAX_TRIES times, Start after Start: then the record is set
    // aside with the reason, and the run goes on (PR #224 second audit N3).
    // A lost login never counts: she can sign in. A site reporting trouble
    // (HTTP 5xx) at this record counts too - sites do answer 5xx for one
    // broken record, and a record set aside can be brought back while one
    // that stops every Start cannot be got past - but only after
    // MAX_TROUBLE_TRIES Starts, so a short outage sets nothing aside
    // (owner's coordinator, 2026-11-07, revising review D3).
    // Which causes count, and after how many Starts, is capture-batch.js
    // stopRule's to say (third audit M1); a cause nobody foresaw counts too,
    // after MAX_TROUBLE_TRIES (X1). `cause` is `why` without its advice, when
    // the capture gave one.
    async function stopAtRecord(siteName, L, item, why, cause) {
      const rule = CB().stopRule(cause || why);
      if (rule.signIn) {
        // Already shown to be this record's own refusal (the probe in
        // runClaimed): it counts at once, with no record to ask again.
        if (L.items[item.key] && L.items[item.key].ownRefusal) {
          await refusedAlone(siteName, L, item.key);
          // Counted, and still not set aside: never asked again this Start.
          if (L.items[item.key].state !== 'failed') throw new Stop(why);
          return;
        }
        throw Object.assign(new Stop(why), { signIn: true });
      }
      if (!rule.counts) throw new Stop(why);
      const [stops] = await apply(siteName, L, [['markRefused', item.key]], false);
      if (stops < rule.max) throw new Stop(why);
      await setAside(siteName, L, item, rule.trouble ? troubleWords(siteName, stops, why)
        : why + ' - it stopped the batch ' + stops +
          ' times at this record, so it is set aside ("Try the set-aside ones again" brings it back)');
    }

    // A "sign in" / "subscription" refusal that was this record's alone:
    // counted as the site refusing it, set aside after MAX_TRIES Starts.
    async function refusedAlone(siteName, L, key) {
      if (!L.items[key]) return;
      const [stops] = await apply(siteName, L, [['markRefused', key, true]], false);
      if (stops < CB().MAX_TRIES) {
        await apply(siteName, L, [['lastError', key, refusedWords(siteName)]], true);
        return;
      }
      await setAside(siteName, L, { key }, refusedWords(siteName) + ' - it was refused on ' + stops +
        ' Starts, so it is set aside ("Try the set-aside ones again" brings it back)');
    }

    function refusedWords(siteName) {
      return siteName === 'newspapers'
        ? 'Newspapers.com would not give this clipping - your subscription may not cover this paper'
        : CB().SITES[siteName].name + ' would not give this record - your subscription may not cover it';
    }

    function troubleWords(siteName, stops, why) {
      return CB().SITES[siteName].name + ' reported trouble with this record ' + stops + ' times; it is set aside. ' +
        'When the site is working again, press \'Try the set-aside ones again\'. (' + why + ')';
    }

    // Several records in a row that cannot be saved say more about the site
    // than about the records: the run stops, and they can be queued again.
    function countFail(why) {
      active.fails = (active.fails || 0) + 1;
      if (active.fails >= CB().MAX_FAILS_IN_A_ROW) {
        throw new Stop(active.fails + ' records in a row could not be saved (the last: ' + why + '). The site may be ' +
          'having trouble. Those set aside can be queued again with "Try the set-aside ones again"');
      }
    }

    async function setAside(siteName, L, item, why) {
      await apply(siteName, L, [['markSetAside', item.key, why]], true);
      countFail(why);
    }

    // ── filling a queue ──────────────────────────────────────────────────────

    // Every button says at once that it is working, and any failure is said:
    // a click never ends in silence.
    const guarded = (siteName, label, fn) => async () => {
      say(siteName, label + '…');
      try {
        await fn();
      } catch (e) {
        say(siteName, 'Could not finish: ' + ((e && e.message) || e) + '. Reload the page and try again.', 'error');
      }
    };

    // `more`: a line said after the counts (a gallery with another page).
    async function queueRecords(siteName, records, from, what, more) {
      const L = {};
      const [added] = await apply(siteName, L, [['addRecords', records, from, what]], true);
      say(siteName, what + ': ' + records.length + ' found, ' + added + ' new to the queue. ' + countsLine(L) +
        (added ? ' Press Start to download them.' : '') + (more ? ' ' + more : ''), added ? 'ok' : '');
    }

    async function queueFromFile(siteName, input) {
      const f = input.files && input.files[0];
      if (!f) return;
      const recs = SITE_UI[siteName].parseFile(await f.text());
      input.value = '';
      await queueRecords(siteName, recs, 'file: ' + f.name, f.name);
    }

    // Make `change` to the list of links no batch could save, and write its file
    // (lib/tree-leads.js save), one at a time, so an older list never lands
    // over a newer one.
    let listWork = Promise.resolve();
    function treeLeads(change, always) {
      const run = listWork.then(() => saveList(change, always));
      listWork = run.catch(() => {});
      return run;
    }
    async function saveList(change, always) {
      const out = await FHA.treeLeads.save({
        CB: CB(),
        strip: FHA.loginValues.stripLoginValues,
        folder: hooks.folder(),
        async send(msg) {
          const r = await ask(Object.assign({ type: 'fha-batch-leads' }, msg));
          if (!r.ok) throw storageFailed(r.what === 'read' ? 'read' : 'save', r.error);
          return r;
        },
        async ledgers() {
          const all = {};
          for (const site of Object.keys(CB().SITES)) all[site] = await refresh(site);
          return all;
        },
      }, change, always);
      if (out.file) leadsFailSaid = false;
      return out;
    }

    // Why the list's file is not there, said once until a write works again.
    let leadsFailSaid = false;
    function leadsFailed(why) {
      if (!why || leadsFailSaid) return '';
      leadsFailSaid = true;
      return 'The list of what the batch cannot save could not be written to your download folder: ' + why +
        '. The add-on still has it: press “Open the list of records still to save”.';
    }

    // What `asked` answers, or null if it has not by `until`.
    function answerBy(until, asked) {
      let timer;
      const late = new Promise((resolve) => { timer = setTimeout(() => resolve(null), Math.max(0, until - Date.now())); });
      return Promise.race([asked, late]).finally(() => clearTimeout(timer));
    }

    // The links of `r` (a page reader's answer) that no batch can save go in
    // the list, less those the archive already has. Answers what to tell her.
    // The archive's helper may be slow, or never answer: what it has not
    // answered by PACING.archiveLookMs is kept.
    async function keepLeads(r, url) {
      const TL = FHA.treeLeads;
      const leads = TL.leadsFromPage(r, url, FHA.loginValues.stripLoginValues);
      if (!leads.length) return '';
      const nh = FHA.nativeHost;
      const held = new Set();
      const until = Date.now() + CB().PACING.archiveLookMs;
      if (nh && nh.checkUrl && (await answerBy(until, nh.isAvailable()))) {
        for (const x of leads.filter((y) => y.link)) {
          // The archive knows a page by its site and path only. It cannot
          // answer for an address whose `?` or `#` part says which page it is,
          // nor for one address the tree gives under two titles.
          if (/[?#]/.test(x.link) || leads.some((y) => y !== x && TL.pageKey(y.link) === TL.pageKey(x.link))) continue;
          const a = await answerBy(until, nh.checkUrl(x.link));
          if (!a) break;
          if (a.ok && a.known) held.add(x);
        }
      }
      const add = leads.filter((x) => !held.has(x));
      const had = held.size;
      const inArchive = had ? plural(had, 'link is', 'links are') + ' already in your archive.' : '';
      try {
        const { links, file, error } = await treeLeads({ add, drop: [...held] }, true);
        // One she took off the list before is not put back, or said to be.
        const now = add.filter((x) => links.some((y) => TL.same(x, y)));
        const cited = now.filter((x) => !x.link);
        const n = now.length - cited.length;
        const what = [n ? plural(n, 'link', 'links') + ' the batch cannot save' : '',
          cited.length ? plural(cited.length, 'citation', 'citations') + ' to check' : ''].filter(Boolean).join(' and ');
        return [what && file ? what + (now.length === 1 ? ' is' : ' are') + ' kept in ' + file + '.' : '',
          citedLine(cited), now.length ? leadsFailed(error) : '', inArchive].filter(Boolean).join(' ');
      } catch (e) {
        return 'The links the batch cannot save were not kept: ' + e.message + '.';
      }
    }

    // The citations with no link, in the tree's words: the first few, each cut
    // short here and whole in the list.
    const CITED_SHOWN = 5;
    function citedLine(cited) {
      if (!cited.length) return '';
      const words = cited.slice(0, CITED_SHOWN).map((x) => {
        const t = x.title || x.citation;
        return '“' + (t.length > 80 ? t.slice(0, 79).trim() + '…' : t) + '”';
      });
      return 'To check: ' + words.join(', ') +
        (cited.length > CITED_SHOWN ? ' and ' + (cited.length - CITED_SHOWN) + ' more' : '') + '.';
    }

    // A page she saved by hand leaves the list, and so does a set-aside record.
    async function leadSaved(url, title) {
      const link = FHA.treeLeads.cleanLink(url, FHA.loginValues.stripLoginValues);
      await treeLeads({ drop: link ? [{ link, title }] : [] });
    }

    // Read the page she is looking at (any tab, not the batch's own while it
    // runs) for what to queue. `gallery`: the items on a person's Ancestry
    // Gallery page, one page of it at a time - she opens the next page.
    async function queueFromPage(siteName, gallery) {
      const site = SITE_UI[siteName];
      const tab = await hooks.queryActiveTab();
      if (!tab || !tab.id || !(site.linkHostRe || site.hostRe).test(tab.url || '')) {
        say(siteName, site.linkHostRe
          ? 'Switch to a Find a Grave, Ancestry or FamilySearch page that links to memorials, then press again.'
          : 'Switch to a tab showing a person on ' + CB().SITES[siteName].name + ', then press again.', 'warn');
        return;
      }
      if (active && tab.id === active.tabId) {
        say(siteName, 'That tab is the one the batch is moving. Open the person in another tab and press there.', 'warn');
        return;
      }
      await hooks.injectContent(tab.id);
      const r = await hooks.sendToTab(tab.id, { action: gallery ? site.galleryAction : site.personAction });
      // The site said slow down while the page was read: the batch of the
      // site that said it asks nothing more before its break is over.
      if (r && (r.slowDown || (!r.ok && CB().classifyError(r.error) === 'slowdown'))) {
        const slowSite = /^https:\/\/([a-z0-9-]+\.)*familysearch\.org\//i.test(tab.url || '') ? 'familysearch' : siteName;
        const slowL = {};
        await apply(slowSite, slowL, [['rateLimit']], false);
        say(siteName, CB().SITES[slowSite].name + ' asked us to slow down while this page was read, so nothing was ' +
          'queued; no batch asks it anything before about ' + fmtWhen(slowL.pacing.resumeAt) + '. Press again after that.', 'warn');
        return;
      }
      if (!r || !r.ok) {
        say(siteName, 'Could not read this page: ' + ((r && r.error) || 'no answer') + '.', 'warn');
        return;
      }
      const who = r.person || 'This page';
      if (gallery) {
        const whose = r.person ? r.person + '’s gallery' : 'This gallery';
        const next = r.more ? 'This gallery has another page: open it, then press “' + site.galleryLabel + '” again.' : '';
        if (!r.sources.length) {
          say(siteName, r.sectionFound === false
            ? 'This is not a person’s Gallery page. Open the person in your tree, choose Gallery, then press again.'
            : whose + ' shows no photos or documents on this page.' + (next ? ' ' + next : ''), 'warn');
          return;
        }
        await queueRecords(siteName, r.sources.map((s) => Object.assign({ persons: r.person ? [r.person] : [] }, s)),
          'gallery: ' + (r.person || tab.url), whose + ', page ' + (r.page || 1), next);
        return;
      }
      // Gravestones, Ancestry records and clippings among a tree person's
      // sources are saved by their own batches, ticked for this person; film
      // images by the FamilySearch batch, and said apart from its records.
      const elsewhere = await queueElsewhere(siteName, r, tab.url);
      await queueOwn(siteName, r, tab, who, elsewhere);
      // Only now the links no batch can save: the archive is asked about them,
      // and her records never wait for its answer.
      const status = ui[siteName].status;
      const said = status.textContent;
      const cls = status.className;
      const kept = await keepLeads(r, tab.url);
      if (kept && status.textContent === said) {
        status.textContent = said + ' ' + kept;
        status.className = cls;
      }
    }

    // A FamilySearch tree person's Memories and Collaborate page, from any tab of
    // that person's page (batchFsPersonPages says what is read). What the archive
    // holds (Seen It, asked once for them all) and what is in the queue already is
    // left out, and every count is said.
    async function queuePersonPages(siteName) {
      const site = SITE_UI[siteName];
      const tab = await hooks.queryActiveTab();
      if (!tab || !tab.id || !site.hostRe.test(tab.url || '')) {
        say(siteName, 'Switch to a tab showing a person in the FamilySearch Family Tree, then press again.', 'warn');
        return;
      }
      if (active && tab.id === active.tabId) {
        say(siteName, 'That tab is the one the batch is moving. Open the person in another tab and press there.', 'warn');
        return;
      }
      const L = await refresh(siteName);
      if (L.pacing && CB().isCooldown(L.pacing) && L.pacing.resumeAt > Date.now()) {
        say(siteName, breakLabel(siteName, L.pacing.resumeReason) + '. Press again after about ' + fmtWhen(L.pacing.resumeAt) + '.', 'warn');
        return;
      }
      await hooks.injectContent(tab.id);
      const r = await hooks.sendToTab(tab.id, { action: site.pagesAction });
      if (r && r.slowDown) {
        await slowDownBreak(siteName, L);
        say(siteName, 'FamilySearch asked us to slow down while this page was read, so nothing was queued; no batch asks it ' +
          'anything before about ' + fmtWhen(L.pacing.resumeAt) + '. Press again after that.', 'warn');
        return;
      }
      if (!r || !r.ok) {
        say(siteName, 'Could not read this page: ' + ((r && r.error) || 'no answer') + '.', 'warn');
        return;
      }
      if (r.refused) {
        say(siteName, 'Stopped, and nothing was queued: ' + r.memories.error + '.', 'error');
        return;
      }
      const who = r.person || r.pid;
      const persons = r.person ? [r.person] : [];
      const m = r.memories;
      const found = m.items.map((x) => Object.assign({ persons }, x));
      if (r.collaborate.count) {
        found.unshift({ collabPid: r.pid, count: r.collaborate.count, persons, title: who + ': notes and discussions' });
      }
      const said = [who + ': ' + (r.collaborate.count ? 'a Collaborate page with ' + plural(r.collaborate.count, 'note or discussion',
        'notes and discussions') : 'nothing on the Collaborate page (0), skipped') + '; ' +
        (m.count ? plural(m.count, 'memory', 'memories') : 'no Memories (0), skipped') + '.'];
      if (m.error) said.push('The Memories were not queued: ' + m.error + '.');
      else if (m.listed !== m.count) {
        said.push('FamilySearch counts ' + m.count + ' on the Memories tab but named ' + m.listed + ', so ' +
          (m.listed < m.count ? 'some may be missing. Look through the Memories tab, and press Capture on any that is not saved.'
            : 'the tab may be out of date. All ' + m.listed + ' are counted here.'));
      }
      // What to queue, and what is left out with the reason.
      const SITE = CB().SITES[siteName];
      const n = { saved: 0, queued: 0, aside: 0, held: 0 };
      let send = [];
      for (const x of found) {
        const prev = L.items[SITE.keyOf(x)];
        if (!prev || (prev.nothing && x.count)) send.push(x);
        else n[CB().isDone(prev) ? 'saved' : prev.state === 'failed' ? 'aside' : 'queued']++;
      }
      const seen = await hooks.seenItAsk(send.map((x) => SITE.seenIt(x)));
      const fresh = send.filter((x) => !seen.held[SITE.seenIt(x)]);
      n.held = send.length - fresh.length;
      send = fresh;
      const added = send.length ? (await apply(siteName, L, [['addRecords', send, 'page: ' + who, who + '’s Memories and Collaborate page']],
        true))[0] : 0;
      const left = [[n.held, 'already in your archive'], [n.saved, 'already saved by the batch'], [n.queued, 'already in the queue'],
        [n.aside, 'set aside before']].filter((x) => x[0]).map((x) => x[0] + ' ' + x[1]);
      if (found.length) said.push(added + ' new to the queue' + (left.length ? '; ' + left.join(', ') : '') + '.');
      if (send.length && !seen.answered) {
        said.push('Seen It did not answer, so these were not checked against your archive yet; the batch asks about each before saving it.');
      }
      said.push(countsLine(L) + (added ? ' Press Start to download them.' : ''));
      say(siteName, said.join(' '), m.error || (m.listed !== m.count) ? 'warn' : added ? 'ok' : '');
    }

    // The records of the batch whose button was pressed, queued and said.
    async function queueOwn(siteName, r, tab, who, elsewhere) {
      if (!r.sources.length && elsewhere.said) {
        say(siteName, who + ' has no ' + CB().SITES[siteName].name + ' records to queue' +
          (r.other ? ' (' + r.otherWhat + ')' : '') + '. ' + elsewhere.said, elsewhere.added ? 'ok' : '');
        return;
      }
      if (!r.sources.length) {
        say(siteName, r.sectionFound === false
          ? (siteName === 'findagrave'
            ? 'This page is not one whose memorials can be queued: open a Find a Grave page, or a person’s own page ' +
              'with a sources list on Ancestry or FamilySearch, then press again.'
            : 'This is not a person’s page with a sources list. Open the person’s Facts page in your tree, then press again.')
          : who + ' has no ' + CB().SITES[siteName].name + ' records to queue' +
            (r.other ? ' (' + r.otherWhat + ')' : '') + '.', 'warn');
        return;
      }
      await queueRecords(siteName, r.sources.map((s) => Object.assign({ persons: r.person ? [r.person] : [] }, s)),
        'page: ' + (r.person || tab.url), who + (r.other ? ' (also ' + r.otherWhat + ', not queued)' : ''), elsewhere.said);
    }

    // Queue what a tree person's sources hold beside the records of the batch
    // whose button was pressed (`here`): the other batches' items, and
    // FamilySearch film images. `r` is what the page reader answered. Each
    // item is queued with that person's name; one
    // already queued is not queued again, and one already saved is left as it
    // is, so she is told its name is not ticked each time (as for a list).
    // Answers what to tell her (`said`, empty when there was nothing) and how
    // many were new (`added`).
    async function queueElsewhere(here, r, url) {
      const names = r.person ? [r.person] : [];
      const said = [];
      let added = 0;
      let savedNamed = 0;
      for (const [site, found, what] of [['familysearch', r.filmImages, 'FamilySearch film image'], ['ancestry', r.ancestry, 'Ancestry record'],
        ['findagrave', r.memorials, 'Find a Grave memorial'], ['newspapers', r.clippings, 'Newspapers.com clipping']]) {
        if (!Array.isArray(found) || !found.length) continue;
        const L = await refresh(site);
        const send = [];
        let saved = 0;
        let aside = 0;
        for (const x of found) {
          const prev = L.items[CB().SITES[site].keyOf(x)];
          if (prev && CB().isDone(prev)) {
            saved++;
            if (names.some((p) => (prev.foundFor || []).indexOf(p) < 0)) savedNamed++;
            continue;
          }
          if (prev && prev.state === 'failed') aside++;
          send.push(Object.assign({ persons: names, foundFor: names }, x));
        }
        let n = 0;
        if (send.length) {
          [n] = await apply(site, null, [[site === 'newspapers' ? 'addFound' : 'addRecords', send,
            'page: ' + (r.person || url), (r.person || 'This page') + '’s sources']], true);
        }
        added += n;
        const k = found.length;
        said.push(plural(k, what, what + 's') + ' found' + (n
          ? ', ' + n + ' new to the ' + CB().SITES[site].name + ' queue (press Start ' + (site === here ? '' : 'there ') + 'to download ' +
            (n === 1 ? 'it' : 'them') + ').'
          : alreadyWords(site, k, saved, send.length - aside, aside)));
      }
      if (savedNamed) said.push(savedNamedWords(savedNamed, 'page'));
      return { said: said.join(' '), added };
    }

    // The end of "3 … found" when none of them is new.
    function alreadyWords(site, k, saved, queued, aside) {
      const kinds = [[saved, 'already saved'], [queued, 'already in the ' + CB().SITES[site].name + ' queue'],
        [aside, 'set aside' + (queued ? ' there' : ' in the ' + CB().SITES[site].name + ' queue')]].filter((x) => x[0]);
      if (kinds.length === 1) return ', ' + (k > 1 ? 'all ' : '') + kinds[0][1] + '.';
      return ': ' + kinds.map((x) => x[0] + ' ' + x[1]).join(', ') + '.';
    }

    // A person named for records that were already saved (`from`: 'list' or
    // 'page'): a saved record cannot be ticked any more.
    function savedNamedWords(n, from) {
      return n === 1
        ? '1 record was saved before this ' + from + ' named a person for it, so that name is not ticked on it.'
        : n + ' records were saved before this ' + from + ' named a person for them, so those names are not ticked on them.';
    }

    // A Capture by hand that met a "slow down" (saved or not) holds that
    // site's batch back as the person-sources button does: a batch running in
    // another window takes the break before its next request (PR #224 audit F3).
    async function recordSlowDown(siteName) {
      if (!CB().SITES[siteName]) return;
      await apply(siteName, null, [['rateLimit']], false);
    }

    // A record saved by hand with Capture goes in its ledger too, so a batch
    // never downloads it again (lib/batch-store.js `manual`).
    async function recordManual(out) {
      if (!out || !out.ok || !CB().SITES[out.site]) return;
      if (out.site !== 'newspapers' && !CB().SITES[out.site].keyOf(out.record)) return;
      await apply(out.site, null, [['manual', out]], false);
    }

    // ── record lists: batch-add*.txt / batch-add*.json ───────────────────────
    // Many records queued at once from a list (lib/capture-batch.js
    // parseBatchList says what a list holds), without a button pressed for
    // every person. With the archive connection on ("File straight into my
    // archive"), the lists are read from the top of the download folder by
    // the archive's own helper (`fha capture --host`): when the panel opens,
    // before each Start, and on "Check for lists to add". Without it, she
    // picks a list file. Either way:
    //   - a record already in a queue (whatever became of it), one listed
    //     twice, and one the archive already holds (Seen It, asked once for
    //     the whole list) is not queued again;
    //   - every change goes through the service worker (apply), so a batch
    //     running meanwhile loses nothing; nothing is downloaded until she
    //     presses Start;
    //   - only once every queue took its records is a list file changed: the
    //     lines dealt with are taken out, the lines not understood stay with
    //     the reason above them, and a list with nothing left is removed. The
    //     helper does that only while the file is exactly as read, so lines
    //     added to it meanwhile are kept for the next check. A file she
    //     picked cannot be changed from here: she is told what was added.
    let listsRun = null;
    // The lists' own controls (kept out of `ui`, which holds one entry per site).
    const listsUi = {};
    // The stamps of lists gone through and left holding nothing to queue
    // (his notes, lines not understood), as this panel last saw them. The
    // helper leaves them out of the next checks until they change, so lists
    // kept in the folder never crowd out a new one.
    const settledLists = new Set();
    const SETTLED_MAX = 1000;

    function listSay(text, cls) {
      listsUi.status.textContent = text;
      listsUi.status.className = 'stage-result' + (cls ? ' ' + cls : '');
    }

    function plural(n, one, many) {
      return n + ' ' + (n === 1 ? one : many);
    }

    // A capture log written by an outside downloader (the slow script that saves
    // records into the download folder as bundles): { kind: 'capture-log', site,
    // entries: [{ key, state, bundle, image }] }. Its "done" entries are marked
    // done in that site's queue, the same way a record the batch saved is, so
    // they are not fetched again. Anything else answers null (an ordinary list).
    function parseCaptureLog(text) {
      const t = String(text || '').replace(/^﻿/, '').trim();
      if (t.charAt(0) !== '{') return null;
      let o;
      try { o = JSON.parse(t); } catch (e) { return null; }
      if (!o || o.kind !== 'capture-log' || !Array.isArray(o.entries)) return null;
      // A script may write the site as "Ancestry" or "FamilySearch".
      o.site = String(o.site || '').trim().toLowerCase();
      if (!CB().SITES[o.site]) return null;
      return o;
    }

    // Mark a log's "done" entries done in its site's queue (the markSavedElsewhere
    // op: a record already done stays as it is, and a record not queued is not
    // added), a chunk at a time. Answers the sentence to say about it. A log the
    // helper handed over is settled, so it is not read again.
    async function applyCaptureLog(f, lg, canWrite) {
      const siteName = lg.site;
      const L = await refresh(siteName);
      const entries = [];
      let already = 0;
      let notQueued = 0;
      let skippedEntries = 0;
      for (const e of lg.entries) {
        if (!e || e.state !== 'done' || !e.key || !e.bundle) { skippedEntries++; continue; }
        const it = L.items[e.key];
        if (!it) { notQueued++; continue; }
        if (CB().isDone(it)) { already++; continue; }
        entries.push([e.key, e.bundle,
          'saved by the script downloader' + (e.image && e.image !== 'saved' ? ' (image: ' + e.image + ')' : '')]);
      }
      const CHUNK = 400;
      let marked = 0;
      for (let i = 0; i < entries.length; i += CHUNK) {
        const r = await apply(siteName, L, [['markSavedElsewhere', entries.slice(i, i + CHUNK),
          'saved by the script downloader (' + f.name + ')']], true);
        marked += Number(r && r[0]) || 0;
      }
      already += entries.length - marked; // saved by the batch itself while this ran
      if (canWrite && f.stamp) settledLists.add(f.stamp);
      return f.name + ': ' + marked + ' ' + siteName + ' record' + (marked === 1 ? '' : 's') +
        ' taken out of the queue as saved' +
        (already ? ', ' + already + ' already done' : '') +
        (notQueued ? ', ' + notQueued + ' not in this queue' : '') +
        (skippedEntries ? ', ' + skippedEntries + ' not saved by the script (left in the queue)' : '') + '.';
    }

    // Queue what `files` ([{ name, text, stamp? }]) list. `canWrite`: the
    // files are the helper's, and what is left of each is written back.
    // `skipped`: lists the helper did not read, with the reason. `pasted`: the
    // one list is what she pasted, and the box keeps what is left of it.
    async function importLists(files, canWrite, skipped, pasted) {
      const logs = [];
      const rest = [];
      for (const f of files) {
        const lg = parseCaptureLog(f.text);
        if (lg) logs.push({ f, lg }); else rest.push(f);
      }
      let logSay = '';
      for (const { f, lg } of logs) {
        logSay += (logSay ? ' ' : '') + await applyCaptureLog(f, lg, canWrite);
        if (f.encoding) logSay += ' ' + f.name + ' was not saved as UTF-8, so it was read as Windows text.';
      }
      if (logs.length) {
        files = rest;
        if (!files.length) {
          // A list or log the helper could not read is still named, so its
          // records are not left queued without her knowing.
          let said = logSay;
          for (const s of skipped || []) said += ' ' + s.name + ' was not read: ' + s.reason + '.';
          listSay(said, skipped && skipped.length ? 'warn' : 'ok');
          return;
        }
      }
      const parsed = files.map((f) => ({ f, p: CB().parseBatchList(f.text, f.name) }));
      const bySite = {};
      const seen = new Map();
      const bad = [];
      // Every line not queued, with the reason: written out afterwards
      // (writeNotImported), so a list kept elsewhere can be kept in step.
      const notImported = [];
      const leave = (e, reason) => notImported.push({ file: e.file, line: e.line || null,
        url: e.address || String(e.raw || '').trim(), reason });
      let twice = 0;
      for (const { f, p } of parsed) {
        for (const e of p.entries) {
          e.file = f.name;
          if (e.error) {
            bad.push(f.name + (e.line ? ' line ' + e.line + ': ' + e.raw.trim() : '') + ' (' + e.error + ')');
            leave(e, 'not understood: ' + e.error);
            continue;
          }
          const k = e.site + ' ' + e.key;
          const first = seen.get(k);
          if (first) {
            twice++;
            leave(e, 'listed twice in these lists');
            for (const n of e.record.foundFor) if (first.record.foundFor.indexOf(n) < 0) first.record.foundFor.push(n);
            continue;
          }
          seen.set(k, e);
          (bySite[e.site] = bySite[e.site] || []).push(e);
        }
      }
      // Already in a queue, in any state (done ones included): not queued
      // again. A person the list names for one still to save is added to it
      // (`merge`, through the same queueing, which never resets its state),
      // so the name is ticked when it is saved; one already saved cannot be
      // ticked any more, and the panel says so.
      let inQueue = 0;
      let savedNamed = 0;
      const fresh = {};
      const merge = {};
      for (const siteName of Object.keys(bySite)) {
        const L = await refresh(siteName);
        fresh[siteName] = [];
        merge[siteName] = [];
        for (const e of bySite[siteName]) {
          const prev = L.items[e.key];
          // A page that had nothing on it when last opened: the list asks for it anew.
          if (!prev || (prev.nothing && CB().isDone(prev))) {
            fresh[siteName].push(e);
            continue;
          }
          inQueue++;
          const had = Array.isArray(prev.foundFor) ? prev.foundFor : [];
          const newName = e.record.foundFor.some((n) => had.indexOf(n) < 0);
          leave(e, CB().isDone(prev) ? 'already saved by the batch'
            : newName ? 'already in the queue (the person named was added to it)' : 'already in the queue');
          if (!newName) continue;
          if (CB().isDone(prev)) savedNamed++;
          else merge[siteName].push(e);
        }
      }
      // Already in the archive: one question to Seen It for them all.
      let inArchive = 0;
      let seenNote = '';
      const asked = [];
      for (const siteName of Object.keys(fresh)) {
        for (const e of fresh[siteName]) asked.push([siteName, e, CB().SITES[siteName].seenIt(e.record)]);
      }
      if (asked.length) {
        const r = await hooks.seenItAsk(asked.map((a) => a[2]));
        if (!r.answered) {
          seenNote = ' Seen It did not answer (it is not installed, or not in Advanced mode), so the list was not ' +
            'checked against your archive; the batch still asks about each record before saving it.';
        } else {
          for (const [siteName, e, sk] of asked) {
            if (!r.held[sk]) continue;
            fresh[siteName] = fresh[siteName].filter((x) => x !== e);
            inArchive++;
            leave(e, 'already in your archive');
          }
        }
      }
      // The queues, through the service worker. A failure here throws: no
      // list file is changed, and the next check queues what is left.
      const names = files.map((f) => f.name).join(', ');
      const added = {};
      for (const siteName of Object.keys(fresh)) {
        const list = fresh[siteName];
        const send = list.concat(merge[siteName]);
        if (!send.length) continue;
        const from = 'list: ' + names.slice(0, 200);
        const what = 'record list ' + names.slice(0, 200);
        const op = siteName === 'newspapers'
          ? ['addFound', send.map((e) => ({ id: e.record.id, url: e.record.url, title: e.record.title,
            persons: e.record.foundFor, foundFor: e.record.foundFor })), from, what]
          : ['addRecords', send.map((e) => Object.assign({ persons: e.record.foundFor, relist: true }, e.record)), from, what];
        const [n] = await apply(siteName, null, [op], true);
        added[siteName] = n;
        inQueue += list.length - n;
      }
      const total = Object.values(added).reduce((a, b) => a + b, 0);
      let text = total
        ? 'Added ' + plural(total, 'record', 'records') + ' (' + Object.keys(added).filter((s) => added[s])
          .map((s) => CB().SITES[s].name + ' ' + added[s]).join(', ') + ').'
        : 'No new records to add.';
      const skips = [];
      if (inQueue) skips.push(inQueue + ' already in the queue');
      if (inArchive) skips.push(inArchive + ' already in your archive');
      if (twice) skips.push(twice + ' listed twice');
      if (bad.length) skips.push(plural(bad.length, 'line', 'lines') + ' not understood');
      if (skips.length) text += ' Skipped ' + (skips.length > 1 ? skips.slice(0, -1).join(', ') + ' and ' + skips[skips.length - 1] : skips[0]) + '.';
      if (total) text += ' Press Start to download them.';
      if (savedNamed) text += ' ' + savedNamedWords(savedNamed, 'list');
      text += seenNote;
      for (const s of skipped || []) text += ' ' + s.name + ' was not read: ' + s.reason + '.';
      if (canWrite) {
        const left = [];
        for (const { f, p } of parsed) {
          // The helper read a list that is not UTF-8 as Windows text (never
          // with a character lost); whatever it writes back is UTF-8.
          const windows = f.encoding ? f.name + ' was not saved as UTF-8, so it was read as Windows text' : '';
          const now = CB().remainingListText(f.text, p);
          if (now === String(f.text).replace(/^﻿/, '')) {
            if (windows) left.push(windows + '.');
            settledLists.add(f.stamp);
            continue;
          }
          const r = await FHA.nativeHost.rewriteBatchList({ name: f.name, stamp: f.stamp, text: now });
          // What is left holds nothing to queue until he changes it.
          if (r && r.ok && r.written && r.stamp) settledLists.add(r.stamp);
          if (!r || !r.ok) left.push(f.name + ' could not be changed (' + ((r && r.error) || 'no answer') + '), so its lines are read again at the next check.');
          else if (r.changed) left.push(f.name + ' changed while it was read, so it was left as it is; it is read again at the next check.');
          else if (r.removed) left.push(f.name + ' was emptied and removed.');
          else if (windows) left.push(windows + '; what is left of it is saved as UTF-8.');
          if (windows && (!r || !r.ok || r.changed)) left.push(windows + '.');
        }
        if (left.length) text += ' ' + left.join(' ');
      } else if (pasted) {
        listsUi.paste.value = CB().remainingListText(files[0].text, parsed[0].p) || '';
        if (bad.length) text += ' What was not understood is still in the box, with the reason.';
      } else {
        for (const { f } of parsed) {
          if (f.encoding) text += ' ' + f.name + ' was not saved as UTF-8, so it was read as Windows text.';
        }
        // A picked file can be deleted only once every line of it is dealt
        // with; one still holding a line not understood (or not a list at
        // all) is kept for her to fix.
        // A file of his notes is kept too: only a file with nothing left in
        // it (remainingListText null) is offered for deletion.
        const keep = parsed.filter(({ p }) => p.entries.some((e) => e.error)).map(({ f }) => f.name);
        const notes = parsed.filter(({ f, p }) => !p.entries.some((e) => e.error) &&
          CB().remainingListText(f.text, p) !== null).map(({ f }) => f.name);
        const done = parsed.filter(({ f, p }) => !p.entries.some((e) => e.error) &&
          CB().remainingListText(f.text, p) === null).map(({ f }) => f.name);
        text += ' The panel cannot change the files you pick. To have a list trimmed as its records are' +
          ' queued, put it in the download folder (fha-inbox in your Downloads) with a name starting' +
          ' batch-add, such as batch-add-hartleys.txt.';
        if (keep.length) {
          text += ' Keep ' + keep.join(', ') + ': fix or save ' + (keep.length === 1 ? 'its' : 'their') +
            ' lines not understood first.';
        }
        if (notes.length) text += ' Keep ' + notes.join(', ') + ': ' + (notes.length === 1 ? 'it still holds' : 'they still hold') + ' your notes.';
        if (done.length) text += ' You can delete ' + done.join(', ') + ' now.';
      }
      // Written even when nothing was left out, so an earlier import's file
      // never stays behind describing lines since fixed.
      {
        const where = await writeNotImported(notImported);
        if (where && notImported.length) text += ' The ' + plural(notImported.length, 'line', 'lines') + ' not imported, each with its reason, ' +
          'are saved in ' + where + '.';
      }
      listSay((logSay ? logSay + ' ' : '') + text, bad.length || seenNote ? 'warn' : total ? 'ok' : '');
    }

    // The lines an import did not queue, as a JSON list in the download
    // folder: { file, line, url, reason }. Written for a picked file too
    // (which the panel cannot change). Its name does not start with
    // batch-add, so it is never read as a list. Answers where it went, or ''.
    function writeNotImported(items) {
      return writeJson('not-imported.json', {
        note: 'Lines the capture add-on did not queue from the lists it last read, each with the reason. ' +
          'Replaced by the next import.',
        written: new Date().toISOString(),
        items,
      });
    }

    // The lists in the download folder, through the archive's helper. `auto`
    // (the panel opening, a Start): says nothing when there is nothing to
    // say. One check at a time; a second asks the first.
    function checkLists(auto) {
      if (listsRun) return listsRun;
      listsRun = (async () => {
        const nh = FHA.nativeHost;
        if (!nh || !nh.batchLists || !(await nh.isAvailable())) {
          if (!auto) {
            listSay('Lists in the download folder are read only with “File straight into my archive” switched on ' +
              '(in Settings). Use “Add records from a list file” below instead.', 'warn');
          }
          return;
        }
        const r = await nh.batchLists(Array.from(settledLists).slice(-SETTLED_MAX));
        if (!r || !r.ok) {
          const why = (r && r.error) || 'no answer';
          listSay(/unsupported action/.test(why)
            ? 'The archive’s tools are older than this add-on and cannot read the lists. Run fha update-tools in your ' +
              'archive, then close the panel and open it again.'
            : 'Could not read the lists in the download folder (' + why + '). Press “Check for lists to add” to try again.', 'warn');
          return;
        }
        if (!r.files.length) {
          if (!auto || (r.skipped && r.skipped.length)) {
            listSay('No lists to add in ' + r.folder + ' (a list is a file whose name starts with batch-add and ends ' +
              'in .txt or .json).' +
              (r.skipped || []).map((s) => ' ' + s.name + ' was not read: ' + s.reason + '.').join(''));
          }
          return;
        }
        await importLists(r.files, true, r.skipped);
      })().catch((e) => {
        listSay('Could not finish adding the lists: ' + ((e && e.message) || e) + '. The list files are left as they ' +
          'were; press “Check for lists to add” to try again.', 'error');
      }).finally(() => {
        listsRun = null;
      });
      return listsRun;
    }

    // The file picker's way: any number of list files, never changed.
    async function addFromPicked(input) {
      const picked = Array.from(input.files || []);
      if (!picked.length) return;
      const files = [];
      // Read as bytes and decoded line by line (lib/capture-batch.js
      // decodeListBytes), never with File.text(), which would turn Windows
      // text into replacement characters.
      for (const f of picked) {
        const read = f.arrayBuffer ? CB().decodeListBytes(await f.arrayBuffer()) : { text: await f.text(), encoding: null };
        files.push({ name: f.name, text: read.text, encoding: read.encoding });
      }
      input.value = '';
      try {
        await importLists(files, false, []);
      } catch (e) {
        listSay('Could not finish adding the list: ' + ((e && e.message) || e) + '. Pick it again to add the rest; ' +
          'records already added are not added twice.', 'error');
      }
    }

    // A list pasted into the panel: the same lines as a list file.
    async function addFromPasted() {
      const text = String(listsUi.paste.value || '').trim();
      if (!text) {
        listSay('Paste one address per line into the box first.', 'warn');
        return;
      }
      listsUi.pasteAdd.disabled = true;
      try {
        await importLists([{ name: 'the pasted list', text }], false, [], true);
      } catch (e) {
        listSay('Could not finish adding the pasted list: ' + ((e && e.message) || e) + '. Press “Add the pasted addresses” again to ' +
          'add the rest; records already added are not added twice.', 'error');
      } finally {
        listsUi.pasteAdd.disabled = false;
      }
    }

    // ── clearing a queue ─────────────────────────────────────────────────────
    // "Clear the records still to save" removes every record not yet saved
    // (waiting, set aside, saved in part) from one site's queue. The done
    // ones stay, so nothing is ever saved twice. Asked first, with the
    // numbers; only "Yes, clear them" clears. Never while a batch runs, here
    // or in another window: the service worker checks the run lease in the
    // same step as the change (lib/batch-store.js), so a Start pressed
    // meanwhile cannot slip in between.

    const RUNNING_HERE = 'A batch is running. Press its Pause and wait until it has stopped, then press this again.';
    const RUNNING_ELSEWHERE = 'A batch is running in another window. Press Pause there and wait until it has stopped, ' +
      'then press this again.';

    function unsavedWords(c) {
      const parts = [];
      if (c.waiting) parts.push(c.waiting + ' waiting');
      if (c.setAside) parts.push(c.setAside + ' set aside');
      if (c.partial) parts.push(c.partial + ' saved in part');
      return parts.length > 1 ? parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1] : parts[0] || '';
    }

    async function askClear(siteName) {
      const u = ui[siteName];
      u.clearAsk.style.display = 'none';
      if (active) return say(siteName, RUNNING_HERE, 'warn');
      const held = await lease('peek', siteName);
      if (!held.ok) throw held.storage ? storageFailed('read', held.error) : new Error(held.error);
      if (held.held) return say(siteName, RUNNING_ELSEWHERE, 'warn');
      const L = await refresh(siteName);
      const c = CB().unsavedCounts(L);
      // Exactly the records counted in the question: "Yes" clears these and
      // no others, so one queued while she reads it is never lost.
      u.clearKeys = L.order.filter((k) => L.items[k] && !CB().isDone(L.items[k]));
      if (!c.total) {
        return say(siteName, 'Nothing to clear: no record is waiting, set aside or saved in part. ' +
          countsLine(L.order && L.order.length ? L : null));
      }
      u.clearQuestion.textContent = 'Remove ' + unsavedWords(c) + ' from the ' + CB().SITES[siteName].name +
        ' queue? Records already saved are kept. Nothing in your archive or Downloads is touched.';
      u.clearAsk.style.display = '';
      say(siteName, 'Answer the question below.');
    }

    async function clearQueue(siteName) {
      const u = ui[siteName];
      u.clearAsk.style.display = 'none';
      if (active) return say(siteName, RUNNING_HERE, 'warn');
      const keys = Array.isArray(u.clearKeys) ? u.clearKeys : [];
      u.clearKeys = null;
      const r = await ask({ type: 'fha-batch', site: siteName, ops: [['clearUnsaved', keys]] });
      if (!r.ok) {
        if (r.running) return say(siteName, r.lease && r.lease.owner === me ? RUNNING_HERE : RUNNING_ELSEWHERE, 'warn');
        throw r.storage ? storageFailed('save', r.error) : new Error(r.error);
      }
      writeMirror(siteName, r.L);
      const c = r.results[0];
      const kept = c.kept ? c.kept + (c.kept === 1 ? ' record' : ' records') + ' added since you pressed Clear ' +
        (c.kept === 1 ? 'was' : 'were') + ' kept. ' : '';
      say(siteName, (c.total ? 'Cleared ' + c.total + ' record' + (c.total === 1 ? '' : 's') + ' not yet saved. '
        : 'Nothing was cleared: the records counted were saved meanwhile. ') + kept + countsLine(r.L),
      c.total ? 'ok' : '');
    }

    // ── the box ──────────────────────────────────────────────────────────────

    function el(tag, props, parent) {
      const e = document.createElement(tag);
      Object.assign(e, props || {});
      if (parent) parent.appendChild(e);
      return e;
    }
    function tagged(e, name) {
      e.dataset.batch = name;
      return e;
    }

    const box = el('details', { className: 'batch-box' });
    tagged(box, 'box');
    el('summary', { textContent: 'Batch downloads' }, box);
    el('p', {
      className: 'mini',
      textContent: 'Saves many records, one at a time and slowly, from the tab this panel is on. Each is saved ' +
        'exactly as Capture would, into the download folder, and never twice. Records the archive already ' +
        'has (as the Seen It add-on knows) are skipped.',
    }, box);
    // The list of records still to save (src/batch-list.html): waiting, set
    // aside or saved in part, each a link to its own page. It opens in a tab
    // of its own and only reads, so it may be opened while a batch runs.
    const listBtn = tagged(el('button', { type: 'button', textContent: 'Open the list of records still to save' }, box),
      'list');
    const listSays = tagged(el('div', { className: 'stage-result' }, box), 'list-status');
    const listFailed = (why) => {
      listSays.textContent = 'Could not open the list (' + why + '). Close the panel, open it again and press again.';
      listSays.className = 'stage-result error';
    };
    listBtn.addEventListener('click', () => {
      listSays.textContent = '';
      listSays.className = 'stage-result';
      try {
        chrome.tabs.create({ url: chrome.runtime.getURL('src/batch-list.html') }, () => {
          const err = chrome.runtime.lastError;
          if (err) listFailed(err.message || 'no reason given');
        });
      } catch (e) {
        listFailed((e && e.message) || String(e));
      }
    });
    // Record lists (importLists above): all four sites in one list.
    {
      const sec = el('div', { className: 'batch-site' }, box);
      el('strong', { textContent: 'Lists of records to add' }, sec);
      el('p', {
        className: 'mini',
        textContent: 'A list is a text file in the download folder whose name starts with batch-add ' +
          '(batch-add.txt, batch-add-hartleys.txt): one record ' +
          'address per line, from any of the four sites below. Lines starting with # are notes; add ' +
          '“| foundFor: Name” after an address to tick that person when it is saved.',
      }, sec);
      const lists = listsUi;
      lists.check = tagged(el('button', { type: 'button', textContent: 'Check for lists to add' }, sec), 'lists-check');
      lists.check.addEventListener('click', () => checkLists(false));
      const lab = el('label', { className: 'mini', textContent: 'Add records from a list file ' }, sec);
      lists.file = tagged(el('input', { type: 'file', multiple: true, accept: '.txt,.json,text/plain,application/json' }, lab),
        'lists-file');
      lists.file.addEventListener('change', () => addFromPicked(lists.file));
      const plab = el('label', { className: 'mini', textContent: 'Or paste the addresses here, one per line ' }, sec);
      lists.paste = tagged(el('textarea', { rows: 3, value: '' }, plab), 'lists-paste');
      lists.pasteAdd = tagged(el('button', { type: 'button', textContent: 'Add the pasted addresses' }, sec), 'lists-paste-add');
      lists.pasteAdd.addEventListener('click', addFromPasted);
      lists.status = tagged(el('div', { className: 'stage-result' }, sec), 'lists-status');
    }
    for (const siteName of Object.keys(SITE_UI)) {
      const site = SITE_UI[siteName];
      const u = (ui[siteName] = {});
      const sec = el('div', { className: 'batch-site' }, box);
      el('strong', { textContent: site.title }, sec);
      u.status = tagged(el('div', { className: 'stage-result', textContent: 'Reading the queue…' }, sec), site.short + '-status');
      if (site.parseFile) {
        const lab = el('label', { className: 'mini', textContent: site.fileLabel + ' ' }, sec);
        u.file = tagged(el('input', { type: 'file' }, lab), site.short + '-file');
        u.file.addEventListener('change', guarded(siteName, 'Reading the file', () => queueFromFile(siteName, u.file)));
      }
      if (site.personAction) {
        u.person = tagged(el('button', { type: 'button', textContent: site.personLabel }, sec), site.short + '-page');
        u.person.addEventListener('click', guarded(siteName, 'Reading the page', () => queueFromPage(siteName)));
      }
      if (site.galleryAction) {
        u.gallery = tagged(el('button', { type: 'button', textContent: site.galleryLabel }, sec), site.short + '-gallery');
        u.gallery.addEventListener('click', guarded(siteName, 'Reading the gallery', () => queueFromPage(siteName, true)));
      }
      if (site.pagesAction) {
        u.pages = tagged(el('button', { type: 'button', textContent: site.pagesLabel }, sec), site.short + '-pages');
        u.pages.addEventListener('click', guarded(siteName, 'Reading the page', () => queuePersonPages(siteName)));
      }
      if (siteName === 'newspapers') {
        u.relist = tagged(el('button', { type: 'button', textContent: 'Read my clippings list again' }, sec), 'np-relist');
        u.relist.addEventListener('click', guarded(siteName, 'Marking the list to be read again', async () => {
          const L = {};
          await apply(siteName, L, [['relist']], false);
          say(siteName, 'Your list is read again at the next Start; the clippings already done stay done. ' + countsLine(L));
        }));
      }
      u.retry = tagged(el('button', { type: 'button', textContent: 'Try the set-aside ones again' }, sec), site.short + '-retry');
      u.retry.addEventListener('click', guarded(siteName, 'Queuing the set-aside ones again', async () => {
        if (active) return say(siteName, 'Pause the batch first, then press this again.', 'warn');
        const L = {};
        const [n] = await apply(siteName, L, [['requeueSetAside']], true);
        say(siteName, (n ? n + ' set-aside record' + (n === 1 ? ' is' : 's are') + ' queued again; press Start to try them. '
          : 'Nothing is set aside. ') + countsLine(L), n ? 'ok' : '');
      }));
      if (site.pagesAction) {
        u.files = tagged(el('button', { type: 'button', textContent: FILES_AGAIN }, sec), site.short + '-files');
        u.files.addEventListener('click', guarded(siteName, 'Queuing the ones saved without a file again', async () => {
          if (active) return say(siteName, 'Pause the batch first, then press this again.', 'warn');
          const L = {};
          const [n] = await apply(siteName, L, [['requeueWithoutFile']], true);
          say(siteName, (n ? plural(n, 'record saved without its file is', 'records saved without their files are') + ' queued again; press Start to try ' +
            (n === 1 ? 'it' : 'them') + '. ' : 'Nothing was saved without its file. ') + countsLine(L), n ? 'ok' : '');
        }));
      }
      u.clear = tagged(el('button', { type: 'button', textContent: 'Clear the records still to save…' }, sec),
        site.short + '-clear');
      u.clear.addEventListener('click', guarded(siteName, 'Counting the records not yet saved', () => askClear(siteName)));
      u.clearAsk = tagged(el('div', { className: 'batch-confirm' }, sec), site.short + '-clear-ask');
      u.clearAsk.style.display = 'none';
      u.clearQuestion = tagged(el('p', {}, u.clearAsk), site.short + '-clear-question');
      tagged(el('button', { type: 'button', textContent: 'Yes, clear them' }, u.clearAsk), site.short + '-clear-yes')
        .addEventListener('click', guarded(siteName, 'Clearing', () => clearQueue(siteName)));
      tagged(el('button', { type: 'button', textContent: 'No, keep them' }, u.clearAsk), site.short + '-clear-no')
        .addEventListener('click', () => {
          u.clearAsk.style.display = 'none';
          say(siteName, 'Nothing was cleared.');
        });
      u.start = tagged(el('button', { type: 'button', textContent: 'Start' }, sec), site.short + '-start');
      u.start.addEventListener('click', () => run(siteName));
      u.pause = tagged(el('button', { type: 'button', textContent: 'Pause' }, sec), site.short + '-pause');
      u.pause.addEventListener('click', () => {
        if (!active || active.site !== siteName) return;
        active.stop = true;
        say(siteName, 'Pausing after the record being saved now…');
      });
    }
    document.body.appendChild(box);
    buttons();

    // Batch downloads switched off while this panel is open: a run going now
    // stops after the record being saved, and Start answers nothing more.
    if (chrome.storage.onChanged && chrome.storage.onChanged.addListener) {
      chrome.storage.onChanged.addListener((changes, area) => {
        if (area !== 'local' || !changes) return;
        // The service worker's broadcast: a ledger it changed for another
        // window. A queue that is not running here shows where it stands now
        // (a line this panel just wrote itself is left alone).
        for (const siteName of Object.keys(SITE_UI)) {
          const ch = changes[CB().SITES[siteName].storageKey];
          if (!ch || (active && active.site === siteName)) continue;
          if (/^Not running\./.test(ui[siteName].status.textContent)) idleLine(siteName, CB().repair(ch.newValue));
        }
        if (!changes.batchDownloads) return;
        if (changes.batchDownloads.newValue === true) return;
        switchedOff = true;
        if (active) {
          active.off = true;
          say(active.site, 'Batch downloads were switched off - stopping after the record being saved now…', 'warn');
        }
      });
    }

    // Each queue's state, as it was left.
    function idleLine(siteName, L) {
      const waiting = L && L.pacing && L.pacing.resumeAt > Date.now()
        ? ' It waits until about ' + fmtWhen(L.pacing.resumeAt) + ' before its next request.' : '';
      say(siteName, 'Not running. ' + countsLine(L && L.order ? L : null) + waiting);
    }
    (async () => {
      for (const siteName of Object.keys(SITE_UI)) {
        const L = await refresh(siteName);
        if (active && active.site === siteName) continue;
        idleLine(siteName, L);
      }
      // Lists waiting in the download folder are added as the panel opens.
      await checkLists(true);
    })().catch(() => {});

    return { recordManual, recordSlowDown, leadSaved, run, box };
  }

  FHA.batchPanel = { install };
})();
