/* fha-records.js: "What this record says" on a person page's Records table
 * (docs/DESIGN.md, "Building a list"; plan G4).
 *
 * Each record row carries what the record says about the person in a
 * <template class="rrow-says">: each fact with its mark (agrees with this
 * page, differs, or agrees but says less) and the way to the record's
 * page. This turns the row's count of facts ("3 facts ⚠ 1") into a button
 * that shows those words in one panel: beside the list on a wide screen,
 * under the row on a narrower one. Clicking elsewhere on the row does the
 * same; Escape or the panel's close button puts it away and focus back on
 * the row's button. On a wide screen the panel opens on the first record
 * that differs from the page (else the first with facts), so the space
 * beside the list is never empty.
 *
 * The filter bar, paging and footnote anchors are the shared list's
 * (vendor/fha-index.js), which keeps each row's element as it pages, so
 * the buttons made here stay. Without script the panel stays hidden and
 * every row is a plain line with its title linking the record's page.
 * No network, no storage; it only reads and moves elements on this page. */
(function () {
  'use strict';

  var WIDE = '(min-width: 64rem)';

  function start() {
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

    // Each row's count of facts becomes the button that opens its words.
    Array.prototype.forEach.call(list.children, function (li) {
      var n = li.querySelector('.rrow-n');
      if (!n || !li.querySelector('template.rrow-says')) return;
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
      body.appendChild(document.importNode(tpl.content, true));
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
    if (wide) {
      var onChange = function () { if (chosen) place(); };
      if (wide.addEventListener) wide.addEventListener('change', onChange);
      else if (wide.addListener) wide.addListener(onChange);
    }

    // On a wide screen, open on the first record shown that differs from
    // the page, else the first with facts: after the list has drawn its
    // first page.
    setTimeout(function () {
      if (chosen || !isWide()) return;
      var rows = Array.prototype.filter.call(list.children, function (li) {
        return li.classList.contains('has-says');
      });
      var first = rows.filter(function (li) { return li.querySelector('.rrow-differ'); })[0] || rows[0];
      if (first) choose(first, false);
    }, 0);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
