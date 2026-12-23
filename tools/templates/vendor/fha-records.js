/* fha-records.js: "What this record says" on a person page's Records table
 * (docs/DESIGN.md, "Building a list"; plan G4).
 *
 * Each record row carries what the record says about the person in a
 * <template class="rrow-says">: only the facts, each marked by its class
 * (agrees with this page, differs, or agrees but says less). The panel
 * adds the record's title, date and kind and the way to its page from the
 * row, and each fact's mark, so the page carries none of them twice. This
 * turns the row's count of facts ("3 facts ⚠ 1") into a button
 * that shows those words in one panel: beside the list on a wide screen,
 * under the row on a narrower one. Clicking elsewhere on the row does the
 * same; Escape or the panel's close button puts it away and focus back on
 * the row's button. On a wide screen the panel opens on the first record
 * that differs from the page (else the first with facts), so the space
 * beside the list is never empty. It opens on a row of the page the list
 * shows: when the shared list's script is on the page, this waits for the
 * list to draw its first view, the page its address names included (its
 * `fha-list-drawn` event, or the `data-drawn` mark if that came first);
 * with no list script, or if it fails to load, it opens at once on the
 * rows as built.
 *
 * On a wide screen a footnote's number opens its own record, each time it
 * is chosen, and puts the panel away when that record says nothing about
 * the person. When the row is on another page of the list, the list turns
 * to it and then says so (`fha-list-revealed`, and the row's id in
 * `data-revealed`), because by then the address names the page (#rec.page=7)
 * and no longer the row.
 *
 * The filter bar, paging and footnote anchors are the shared list's
 * (vendor/fha-index.js), which keeps each row's element as it pages, so
 * the buttons made here stay. This runs before that list starts (both are
 * deferred, this one second, and the list waits for DOMContentLoaded), so
 * it sees every row: it gives each one the words its search reads (the
 * row's own and what its panel says, which the page carries only once),
 * and keeps the whole list in date order for paper. Printing puts every
 * row back in that order, whatever page or filter is showing, so the
 * printed page lists every record its footnote numbers point at; after
 * printing the list shows what it showed before. When the chosen row
 * leaves the list (another page, a filter, a search) the panel closes.
 * Without script the panel stays hidden and every row is a plain line
 * with its title linking the record's page.
 * No network, no storage; it only reads and moves elements on this page. */
(function () {
  'use strict';

  var WIDE = '(min-width: 64rem)';
  // A fact's mark, by its class (says-agrees and so on), and what a screen
  // reader says for it.
  var MARKS = {
    agrees: ['✓', 'Agrees with this page'],
    less: ['~', 'Agrees, but says less than this page'],
    conflicts: ['⚠', 'Differs from this page']
  };

  // A footnote that points at a record under "Also linked" opens that fold,
  // so the link lands on the row and not on a closed heading.
  function openAlso() {
    var also = document.querySelector('details.records-also');
    var id = decodeURIComponent((window.location.hash || '').replace(/^#/, ''));
    var row = id && document.getElementById(id);
    if (also && row && also.contains(row)) also.open = true;
  }

  function start() {
    openAlso();
    window.addEventListener('hashchange', openAlso);
    var box = document.querySelector('[data-records]');
    if (!box) return;
    var panel = box.querySelector('.says');
    var body = panel && panel.querySelector('[data-says-body]');
    var list = box.querySelector('ul.rrows');
    if (!panel || !body || !list) return;
    var wide = window.matchMedia ? window.matchMedia(WIDE) : null;
    var chosen = null;
    var closeEl = panel.querySelector('[data-says-close]');

    function isWide() { return !!(wide && wide.matches); }

    function buttonOf(li) { return li && li.querySelector('.rrow-says-btn'); }

    // Every row, in the order the page built them (oldest first), for
    // paper.
    var all = Array.prototype.slice.call(list.children);

    // Each row's count of facts becomes the button that opens its words.
    all.forEach(function (li) {
      var n = li.querySelector('.rrow-n');
      var tpl = li.querySelector('template.rrow-says');
      // What the search reads: the row's words and what the record says
      // (a <template>'s words are not part of the row's own text).
      if (tpl) li.setAttribute('data-text', li.textContent + ' ' + tpl.content.textContent);
      if (!n || !tpl) return;
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'rrow-n rrow-says-btn';
      while (n.firstChild) b.appendChild(n.firstChild);
      var tail = document.createElement('span');
      tail.className = 'visually-hidden';
      tail.textContent = ': what this record says';
      b.appendChild(tail);
      b.setAttribute('aria-expanded', 'false');
      b.setAttribute('aria-controls', panel.id);
      n.parentNode.replaceChild(b, n);
      li.classList.add('has-says');
    });

    function place() {
      if (!chosen) return;
      if (isWide()) {
        box.classList.add('is-open');
        if (panel.parentNode !== box) box.appendChild(panel);
      } else {
        box.classList.remove('is-open');
        if (panel.parentNode !== chosen) chosen.appendChild(panel);
      }
    }

    function close(refocus) {
      if (!chosen) return;
      var b = buttonOf(chosen);
      if (b) b.setAttribute('aria-expanded', 'false');
      chosen.classList.remove('is-chosen');
      panel.hidden = true;
      box.classList.remove('is-open');
      if (panel.parentNode !== box) box.appendChild(panel);
      if (refocus && b) b.focus();
      chosen = null;
    }

    // The panel for one row: the record's title (its link), its date and
    // kind, read from the row; the facts from its <template>, each given
    // its mark and the words a screen reader says for it; then the way to
    // the record's page.
    function para(cls, child) {
      var p = document.createElement('p');
      p.className = cls;
      p.appendChild(child);
      return p;
    }

    function fill(li, tpl) {
      var link = li.querySelector('.rrow-main > a');
      var main = li.querySelector('.rrow-main');
      var title = link ? link.cloneNode(true)
        : document.createTextNode(main && main.firstChild ? main.firstChild.textContent : '');
      body.appendChild(para('says-title', title));
      var date = li.querySelector('.rrow-date b');
      var when = [date ? date.textContent : '', li.getAttribute('data-kind') || li.getAttribute('data-f-type') || '']
        .filter(function (s) { return s; }).join(' · ');
      if (when) body.appendChild(para('says-when', document.createTextNode(when)));
      var facts = document.importNode(tpl.content, true);
      Array.prototype.forEach.call(facts.querySelectorAll('li'), function (f) {
        var m = MARKS[(f.className.match(/says-(\w+)/) || [])[1]];
        if (!m) return;
        var mark = document.createElement('span');
        mark.className = 'says-mark';
        mark.setAttribute('aria-hidden', 'true');
        mark.textContent = m[0];
        var said = document.createElement('span');
        said.className = 'visually-hidden';
        said.textContent = m[1] + ': ';
        f.insertBefore(said, f.firstChild);
        f.insertBefore(mark, said);
      });
      body.appendChild(facts);
      if (link) {
        var open = document.createElement('a');
        open.href = link.getAttribute('href');
        open.textContent = 'Open the record’s page →';
        body.appendChild(para('says-open', open));
      }
    }

    function choose(li, scroll) {
      var tpl = li.querySelector('template.rrow-says');
      if (!tpl) return;
      if (chosen === li && !panel.hidden) { close(false); return; }
      if (chosen) {
        var old = buttonOf(chosen);
        if (old) old.setAttribute('aria-expanded', 'false');
        chosen.classList.remove('is-chosen');
      }
      chosen = li;
      while (body.firstChild) body.removeChild(body.firstChild);
      fill(li, tpl);
      li.classList.add('is-chosen');
      var b = buttonOf(li);
      if (b) b.setAttribute('aria-expanded', 'true');
      panel.hidden = false;
      place();
      if (scroll && !isWide() && panel.scrollIntoView) panel.scrollIntoView({ block: 'nearest' });
    }

    list.addEventListener('click', function (ev) {
      var t = ev.target;
      if (panel.contains(t)) return;
      var li = t.closest && t.closest('li.has-says');
      if (!li) return;
      if (t.closest('.rrow-says-btn')) { choose(li, true); return; }
      // Anywhere else on the row but a link: the same as its button.
      if (t.closest('a')) return;
      choose(li, true);
    });
    if (closeEl) closeEl.addEventListener('click', function () { close(true); });
    panel.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape') close(true);
    });
    list.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && chosen && ev.target.closest && ev.target.closest('.rrow-says-btn')) close(true);
    });
    // The list redraws its rows for each page, filter and search: a
    // chosen row that is no longer among them takes the panel with it.
    if (typeof MutationObserver === 'function') {
      new MutationObserver(function () {
        if (chosen && !list.contains(chosen)) close(false);
      }).observe(list, { childList: true });
    }

    // The timeline's "All 208 records, by date" link lands on #records. With
    // the shared list on the page it also shows every record, oldest first,
    // from the first page: whatever order, filter, search or page the reader
    // left there is cleared (the list's own address keys, "rec.sort=new"),
    // so the Order control reads "Oldest first" (the list's default). With
    // no list script the link stays the plain link it is, and the rows are
    // already in date order.
    var byDate = document.querySelector('a[data-records-by-date]');
    if (byDate) byDate.addEventListener('click', function (ev) {
      var F = window.FhaIndex;
      if (!F || !F.clearNs || ev.defaultPrevented || ev.button ||
          ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
      ev.preventDefault();
      // the list's own page size stays as she chose it
      F.clearNs('rec', ['size']);
      var target = document.getElementById('records');
      if (target && target.scrollIntoView) target.scrollIntoView();
    });

    // Paper gets every record, in date order.
    var printing = false;
    window.addEventListener('beforeprint', function () {
      printing = true;
      close(false);
      all.forEach(function (li) { li.hidden = false; list.appendChild(li); });
      list.hidden = false;
    });
    window.addEventListener('afterprint', function () {
      if (!printing) return;
      printing = false;
      // The list draws the page its address names again.
      window.dispatchEvent(new Event('hashchange'));
    });

    if (wide) {
      var onChange = function () { if (chosen) place(); };
      if (wide.addEventListener) wide.addEventListener('change', onChange);
      else if (wide.addListener) wide.addListener(onChange);
    }

    // A footnote's number (#fn-7) lands on its row: beside the list the
    // panel shows that record, never the one it had open before, and closes
    // if the record has no facts to show. False when `id` is no footnote or
    // its row is not on the page shown (the list may yet turn to it).
    function openNoted(id) {
      var row = /^fn-/.test(id || '') && document.getElementById(id);
      if (!isWide() || !row) return false;
      if (!list.contains(row) || !row.classList.contains('has-says')) close(false);
      else if (row !== chosen) choose(row, false);
      return true;
    }
    function addressId() { return (window.location.hash || '').replace(/^#/, ''); }
    function revealedId() { return listRoot && listRoot.getAttribute('data-revealed'); }

    var listRoot = list.closest && list.closest('.index-page[data-index]');
    window.addEventListener('hashchange', function () { if (!printing) openNoted(addressId()); });
    if (listRoot) listRoot.addEventListener('fha-list-revealed', function () { openNoted(revealedId()); });
    // Choosing the number the address already names changes no address.
    document.addEventListener('click', function (ev) {
      var a = ev.target.closest && ev.target.closest('a[href^="#fn-"]');
      if (!a || ev.defaultPrevented || ev.button ||
          ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
      openNoted(a.getAttribute('href').slice(1));
    });

    // On a wide screen, open on the first record shown that differs from
    // the page, else the first with facts. "Shown" means after the list has
    // drawn its first page: before that every row is in the list, and the
    // row that differs may be on a page the reader is not looking at (the
    // list would then redraw, and the panel would close on an empty space).
    function openFirst() {
      if (chosen || !isWide() || openNoted(addressId()) || openNoted(revealedId())) return;
      var rows = Array.prototype.filter.call(list.children, function (li) {
        return li.classList.contains('has-says');
      });
      var first = rows.filter(function (li) { return li.querySelector('.rrow-differ'); })[0] || rows[0];
      if (first) choose(first, false);
    }
    var listScript = document.querySelector('script[src*="fha-index.js"]');
    if (!listRoot || !listScript || listRoot.hasAttribute('data-drawn')) {
      // No shared list to wait for (a short list has no bar), or it has
      // drawn already: the rows in the list are the rows shown.
      setTimeout(openFirst, 0);
    } else {
      // The list's script is on the page but has not drawn yet: it will,
      // once the page is read (or at once, if it is loaded late). If it
      // fails to load, the rows as built are what the reader sees.
      listRoot.addEventListener('fha-list-drawn', openFirst, { once: true });
      listScript.addEventListener('error', openFirst, { once: true });
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
