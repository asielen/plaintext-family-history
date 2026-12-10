/* fha-popup.js: the photo pop-up (docs/DESIGN.md, "Photo pop-up").
 *
 * A thumbnail anywhere on the site opens its photo large over the page:
 * the picture on the same dark table as a photo's own page, with arrows
 * through the list it was opened from, and beside it a panel: where it sits
 * in that list, its caption and date, one button to the photo's own page,
 * its versions as buttons, the people in it and where it was taken.
 * Previous, Next and Close are icon buttons in a bar that stays put (at
 * the top on a phone) whichever photo is shown; the left and right arrow
 * keys move, Escape closes, focus stays inside while it is open and goes
 * back to the thumbnail after. Opening it adds a step to the browser's
 * history, so the phone's Back button closes it rather than leaving the
 * page; closing it any other way takes that step off again, and a link
 * followed from inside it takes the step off before the next page opens,
 * so Back from there returns to this page in one press.
 *
 * Two ways to open it:
 *
 *   Markup: a list marked `data-popup-group` (with `data-popup-title`, the
 *   words for "3 of 14 · Old Fairview", and `data-popup-gallery`, the
 *   gallery id the photo page's Previous and Next should follow) whose
 *   links carry `data-popup='{...}'`, one photo each. A plain click opens
 *   the pop-up through the group's photos in page order; a click with Ctrl,
 *   Shift or the middle button follows the link as usual.
 *
 *   Script: FhaPopup.open(items, at, opener, {title, gallery, by}), where
 *   `items` is a list of photos or a function giving the current list (a
 *   gallery whose filters change it), `at` the one to show, `opener` the
 *   element focus returns to, and `by` the gallery's choices as the text
 *   after # ("decade=1880&sort=new"), carried to the photo's page so its
 *   Previous and Next follow the same order.
 *
 * One photo is {h, w, c, d, v, p, l}: `h` its page, `w` its picture, `c`
 * its caption, `d` its date in words, `v` its versions [[label, picture],
 * ...], `p` the people in it and `l` the places, each [[name, page], ...]
 * (a page of '' for one with none). Only `h` and `w` are needed.
 *
 * Text goes in as text nodes and attributes, never as HTML. Nothing is
 * fetched or stored. Also loadable from node (module.exports), so the
 * build's tests can check the keys, the focus and the pop-up itself over a
 * stand-in page. */
(function () {
  'use strict';

  var ICONS = {
    prev: 'M12.5 4.5L7 10L12.5 15.5',
    next: 'M7.5 4.5L13 10L7.5 15.5',
    close: 'M5 5L15 15M15 5L5 15'
  };

  /* What a key does in the pop-up showing photo `at` of `count`: {at,
   * close}, or null for a key it does not use. The arrows stop at the
   * first and last photo; Escape closes. */
  function popupKey(at, count, key) {
    if (key === 'Escape') return { at: at, close: true };
    if (key === 'ArrowLeft') return { at: Math.max(0, at - 1), close: false };
    if (key === 'ArrowRight') return { at: Math.min(count - 1, at + 1), close: false };
    return null;
  }

  /* Where Tab goes from stop `i` of `n`, so focus never leaves the pop-up
   * while it is open: from the last to the first (and, with Shift, the
   * first to the last); from outside the stops (the pop-up itself, or the
   * page after a click on the picture) to the first or, with Shift, the
   * last; else -1 for the browser's own move. */
  function trapFocus(i, n, shift) {
    if (!n) return -1;
    if (i < 0) return shift ? n - 1 : 0;
    if (!shift && i === n - 1) return 0;
    if (shift && i === 0) return n - 1;
    return -1;
  }

  /* The pop-up, built once in `doc` (the page, or a stand-in for the
   * tests). The keys are heard on the whole document while it is open, so
   * they work wherever focus is. The pop-up can take focus itself
   * (tabindex -1) and takes it on open, so opening the last photo never
   * focuses a button about to be disabled; a button about to be disabled
   * hands focus to the pop-up first. */
  function popup(doc, win) {
    var hist = win && win.history && win.history.pushState ? win.history : null;
    function el(tag, cls, text) {
      var node = doc.createElement(tag);
      if (cls) node.className = cls;
      if (text) node.textContent = text;
      return node;
    }
    function drawn(name) {
      if (!doc.createElementNS) return null;
      var ns = 'http://www.w3.org/2000/svg';
      var svg = doc.createElementNS(ns, 'svg');
      svg.setAttribute('class', 'icon');
      svg.setAttribute('viewBox', '0 0 20 20');
      svg.setAttribute('width', '18');
      svg.setAttribute('height', '18');
      svg.setAttribute('aria-hidden', 'true');
      svg.setAttribute('focusable', 'false');
      svg.setAttribute('fill', 'none');
      svg.setAttribute('stroke', 'currentColor');
      svg.setAttribute('stroke-width', '1.5');
      svg.setAttribute('stroke-linecap', 'round');
      svg.setAttribute('stroke-linejoin', 'round');
      var path = doc.createElementNS(ns, 'path');
      path.setAttribute('d', ICONS[name]);
      svg.appendChild(path);
      return svg;
    }
    function iconButton(name, label, cls) {
      var b = el('button', cls);
      b.type = 'button';
      b.setAttribute('aria-label', label);
      b.setAttribute('title', label);
      var svg = drawn(name);
      if (svg) b.appendChild(svg);
      return b;
    }

    var box = el('div', 'popup');
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-labelledby', 'fha-popup-title');
    box.setAttribute('tabindex', '-1');
    box.hidden = true;
    var sheet = el('div', 'popup-sheet');
    box.appendChild(sheet);

    var stage = el('div', 'ws-stage popup-stage');
    var back = iconButton('prev', 'Previous photo', 'ws-arrow is-prev');
    var img = el('img', 'popup-img');
    var fwd = iconButton('next', 'Next photo', 'ws-arrow is-next');
    var chip = el('p', 'ws-chip');
    // The edge arrows are for the mouse and the finger: the bar's Previous and
    // Next do the same for the keyboard and a screen reader, so each is heard
    // and tabbed to once.
    [back, fwd].forEach(function (b) { b.tabIndex = -1; b.setAttribute('aria-hidden', 'true'); });
    [back, img, fwd, chip].forEach(function (n) { stage.appendChild(n); });
    sheet.appendChild(stage);

    var panel = el('div', 'popup-panel');
    var bar = el('div', 'popup-bar');   // a child of the sheet, so it never moves
    var where = el('p', 'popup-where');
    var tools = el('span', 'popup-tools');
    var prev = iconButton('prev', 'Previous photo', 'ib');
    var next = iconButton('next', 'Next photo', 'ib');
    var close = iconButton('close', 'Close', 'ib');
    [prev, next, close].forEach(function (b) { tools.appendChild(b); });
    bar.appendChild(where);
    bar.appendChild(tools);
    sheet.insertBefore ? sheet.insertBefore(bar, stage) : sheet.appendChild(bar);
    var title = el('h2', 'popup-title');
    title.setAttribute('id', 'fha-popup-title');
    var date = el('p', 'popup-date');
    var open = el('a', 'ctl popup-open', "See the photo's page");
    var versionsNote = el('p', 'popup-sub');
    var versions = el('span', 'seg popup-versions');
    versions.setAttribute('role', 'group');
    versions.setAttribute('aria-label', 'Versions of this photo');
    var facts = el('dl', 'popup-facts');
    [title, date, open, versionsNote, versions, facts].forEach(function (n) { panel.appendChild(n); });
    sheet.appendChild(panel);
    doc.body.appendChild(box);

    var list = function () { return []; };
    var opts = {};
    var at = -1, version = 0, opener = null, pushed = false;

    function rows() { return list() || []; }
    function disable(button, off) {
      if (off && doc.activeElement === button) box.focus();
      button.disabled = off;
    }
    function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
    function links(dt, pairs) {
      if (!pairs || !pairs.length) return;
      facts.appendChild(el('dt', null, dt));
      var dd = el('dd');
      pairs.forEach(function (pair, n) {
        if (n) dd.appendChild(doc.createTextNode(', '));
        if (pair[1]) {
          var a = el('a', null, pair[0]);
          a.href = pair[1];
          dd.appendChild(a);
        } else {
          dd.appendChild(doc.createTextNode(pair[0]));
        }
      });
      facts.appendChild(dd);
    }
    function showVersion() {
      var row = rows()[at];
      var vs = row.v || [];
      var pic = vs.length ? vs[version][1] : row.w;
      img.src = pic || row.w || row.t;
      var label = vs.length ? vs[version][0] : '';
      img.alt = (label && version ? label + ': ' : '') + (row.c || 'Photo');
      chip.hidden = vs.length < 2;
      chip.textContent = vs.length ? label + ' · ' + (version + 1) + ' of ' + vs.length : '';
      Array.prototype.forEach.call(versions.children || [], function (b, n) {
        b.setAttribute('aria-pressed', n === version ? 'true' : 'false');
      });
    }
    function show() {
      var all = rows();
      var row = all[at];
      if (!row) return;
      var vs = row.v || [];
      if (version >= vs.length) version = 0;
      where.textContent = (at + 1) + ' of ' + all.length + (opts.title ? ' · ' + opts.title : '');
      title.textContent = row.c || 'Photo';
      date.textContent = row.d || '';
      date.hidden = !row.d;
      var h = row.h || '';
      // The gallery it was opened from, and the choices that ordered it
      // there (`by`), so the photo page's Previous and Next follow them.
      if (opts.gallery && h.indexOf('#') < 0) {
        h += '#in=' + opts.gallery + (opts.by ? '&by=' + encodeURIComponent(opts.by) : '');
      }
      open.href = h;
      clear(versions);
      versionsNote.hidden = vs.length < 2;
      versions.hidden = vs.length < 2;
      versionsNote.textContent = vs.length + ' versions of this photo';
      if (vs.length > 1) {
        vs.forEach(function (pair, n) {
          var b = el('button', null, pair[0]);
          b.type = 'button';
          b.setAttribute('aria-pressed', 'false');
          b.addEventListener('click', function () { version = n; showVersion(); });
          versions.appendChild(b);
        });
      }
      clear(facts);
      links((row.p || []).length === 1 ? 'Person' : 'People', row.p);
      links((row.l || []).length === 1 ? 'Place' : 'Places', row.l);
      facts.hidden = !facts.firstChild;
      disable(prev, at <= 0);
      disable(next, at >= all.length - 1);
      disable(back, at <= 0);
      disable(fwd, at >= all.length - 1);
      showVersion();
    }
    function onKey(ev) {
      if (box.hidden) return;
      if (ev.key === 'Tab') {
        var stops = Array.prototype.filter.call(
          box.querySelectorAll('button, a[href]'),
          function (n) {
            if (n.disabled || n.tabIndex < 0) return false;
            for (var p = n; p && p !== box; p = p.parentNode || p.parent) if (p.hidden) return false;
            return true;
          });
        var to = trapFocus(stops.indexOf(doc.activeElement), stops.length, ev.shiftKey);
        if (to >= 0) { ev.preventDefault(); stops[to].focus(); }
        return;
      }
      var move = popupKey(at, rows().length, ev.key);
      if (!move) return;
      ev.preventDefault();
      if (move.close) shut();
      else if (move.at !== at) step(move.at - at);
    }
    function openAt(items, i, from, options) {
      list = typeof items === 'function' ? items : function () { return items; };
      opts = options || {};
      at = i;
      version = 0;
      opener = from || null;
      var wasOpen = !box.hidden;
      box.hidden = false;
      if (doc.body.classList) doc.body.classList.add('popup-open');
      show();
      box.focus();
      doc.addEventListener('keydown', onKey);
      if (hist && !wasOpen && !pushed) {
        try { hist.pushState({ fhaPopup: true }, ''); pushed = true; } catch (e) { pushed = false; }
      }
    }
    /* Close. `fromHistory`: the reader went Back, which took the step off
     * already; any other close takes it off itself. */
    function shut(fromHistory) {
      if (box.hidden) return;
      box.hidden = true;
      if (doc.body.classList) doc.body.classList.remove('popup-open');
      doc.removeEventListener('keydown', onKey);
      if (pushed) {
        pushed = false;
        if (fromHistory !== true && hist) hist.back();
      }
      if (opener && opener.focus) opener.focus();
    }
    /* A link in the pop-up followed with a plain click (the photo's page,
     * a person, a place): its history step comes off first, then the page
     * opens, so Back from there lands on this page once, not twice. */
    var leaving = null;
    function go() {
      var href = leaving;
      leaving = null;
      if (href && win.location) win.location.assign(href);
    }
    function follow(ev) {
      var a = ev.target;
      while (a && a !== box && !(a.tagName === 'A' && a.href)) a = a.parentNode || a.parent;
      if (!a || a === box || !pushed || !hist) return;
      if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey || ev.button) return;
      if (a.target && a.target !== '_self') return;
      ev.preventDefault();
      leaving = a.href;
      pushed = false;
      shut(true);
      hist.back();
      // Back is heard as a popstate; a browser that sends none still goes.
      if (win.setTimeout) win.setTimeout(function () { if (leaving) go(); }, 400);
    }
    box.addEventListener('click', follow);
    if (win && win.addEventListener) {
      win.addEventListener('popstate', function () {
        if (leaving) { go(); return; }
        if (!box.hidden && pushed) { pushed = false; shut(true); }
      });
    }
    function step(d) {
      var n = at + d;
      if (n < 0 || n >= rows().length) return;
      at = n;
      version = 0;
      show();
    }
    prev.addEventListener('click', function () { step(-1); });
    next.addEventListener('click', function () { step(1); });
    back.addEventListener('click', function () { step(-1); });
    fwd.addEventListener('click', function () { step(1); });
    close.addEventListener('click', function () { shut(); });
    box.addEventListener('click', function (ev) { if (ev.target === box) shut(); });
    return {
      open: openAt, close: function () { shut(); }, box: box,
      state: function () {
        return { at: at, version: version, open: !box.hidden, href: open.href, inHistory: pushed };
      }
    };
  }

  if (typeof module === 'object' && module.exports) {
    module.exports = { popupKey: popupKey, trapFocus: trapFocus, popup: popup };
    return;
  }

  var shared = null;
  function instance() {
    if (!shared) shared = popup(document, window);
    return shared;
  }

  /* Every `data-popup-group` on the page opens its links in the pop-up. */
  function wire(group) {
    if (group.__fhaPopup) return;
    group.__fhaPopup = true;
    var links = Array.prototype.slice.call(group.querySelectorAll('a[data-popup]'));
    var items = links.map(function (a) {
      try { return JSON.parse(a.getAttribute('data-popup')); } catch (e) { return null; }
    });
    links.forEach(function (a, n) {
      if (!items[n]) return;
      a.addEventListener('click', function (ev) {
        if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button) return;
        ev.preventDefault();
        var good = items.filter(Boolean);
        instance().open(good, good.indexOf(items[n]), a, {
          title: group.getAttribute('data-popup-title') || '',
          gallery: group.getAttribute('data-popup-gallery') || ''
        });
      });
    });
  }

  window.FhaPopup = {
    open: function (items, at, opener, options) { instance().open(items, at, opener, options); },
    wire: wire
  };
  function start() { document.querySelectorAll('[data-popup-group]').forEach(wire); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
