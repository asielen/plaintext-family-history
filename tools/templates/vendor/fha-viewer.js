/* fha-viewer.js: the picture viewer (tools/templates/_viewer.html).
 *
 * A picture on a dark table, with its tools on it, arrows at its edges and
 * a strip of its versions (or a record's pages) along the bottom. The page
 * is complete without this file: the first picture shows, the strip is
 * links to each picture, and every part marked for one version shows with
 * its name. This file adds, for every [data-viewer] root on the page:
 *
 *   - Stepping: the arrows, the strip and the left and right arrow keys
 *     show one item at a time; the chip says which ("Back · 3 of 3"); the
 *     download link saves the one in view; every part of the root marked
 *     `data-viewer-for="1 3"` shows only while item 1 or 3 is in view.
 *     The table takes the shape of the picture in view (`data-ar`). The
 *     root hears `fha:viewer` (detail {index, label}) on each change.
 *   - Zoom: the zoom buttons, the + and - keys (0 fits it back), the mouse
 *     wheel with Ctrl (or Cmd) held, and two fingers on a phone. Zoomed in,
 *     the picture moves by dragging it (mouse or one finger) and by the
 *     arrow keys, which turn to the next picture once it is at its edge. A
 *     plain wheel or swipe always scrolls the page: the picture never holds
 *     the page still. With `data-viewer-keep-zoom` on the root the zoom
 *     stays when the picture changes (the pages of one record).
 *   - Rotate: the rotate button and the R key turn the picture in view a
 *     quarter turn, for reading only; the file is not changed. Each
 *     picture keeps its own turn, or with `data-viewer-keep-turn` on the
 *     root every picture turns together (the pages of one record).
 *   - Remember: with `data-viewer-remember` on the root, the picture in view
 *     (and its turn) is written into the address (`#page-2`,
 *     `#page-2-turn-1`) without adding a step to Back, so a reload, a
 *     bookmark or a link from another page opens the same page, and the
 *     address is read again when it changes by hand.
 *   - Full width: the full-width button breaks the box out of the page's
 *     column to the window's width, in place (the page above and below stays
 *     where it is), and back again; the page in view, the zoom and the turn
 *     stay, and Escape puts it back. The box is measured (the window's width
 *     without its scroll bar, and where the column's left edge is) and the
 *     style sheet draws it (`is-wide`, `--ws-w`, `--ws-shift`).
 *   - Print: every picture of the root prints, one under another, and the
 *     small pictures are fetched when the sheet is asked for.
 *   - Faces: boxes drawn over the picture as fractions of it, each name
 *     placed where it covers no face and no other name (below the box
 *     first, then above, then to the side). When the names cannot all be
 *     placed so (a group photo on a phone), the frames show alone
 *     (`faces-crowded`) and a name shows for the face pointed at, tapped,
 *     or lit from the list; a note on the picture says so. The face-tag
 *     button hides them; pointing at a face, or at a name in the root's
 *     list (`data-face`), still shows that one and lights its name.
 *
 * `window.FhaViewer.setup(root)` runs one more root added later. Nothing
 * is fetched or stored. Also loadable from node (module.exports), so the
 * build's tests can check the zoom steps, the arrow keys, the turns and the
 * label places. */
(function () {
  'use strict';

  var STEPS = [1, 1.5, 2, 3, 4, 6];
  var MAX = STEPS[STEPS.length - 1];
  var GAP = 3;   // pixels between a face's box and its name

  /* The next zoom step from `current` in direction `dir` (+1 in, -1 out),
   * held between the smallest and the largest; `current` may sit between
   * steps after a pinch. */
  function nextZoom(current, dir) {
    var i;
    if (dir > 0) {
      for (i = 0; i < STEPS.length; i++) if (STEPS[i] > current + 0.001) return STEPS[i];
      return MAX;
    }
    for (i = STEPS.length - 1; i >= 0; i--) if (STEPS[i] < current - 0.001) return STEPS[i];
    return 1;
  }

  function clampZoom(z) { return Math.max(1, Math.min(MAX, z)); }

  /* Does a `data-viewer-for` list ("1 3") hold item `index`? */
  function owns(list, index) {
    return (' ' + list + ' ').indexOf(' ' + index + ' ') >= 0;
  }

  /* What an arrow key does to a zoomed picture scrolled to `scroll` of
   * `max` along its axis, in a window `size` wide, going `dir` (-1, +1):
   * {pan: the new scroll} while there is more picture that way, else
   * {turn: dir}, the next or previous picture. Unzoomed, it turns. */
  function arrowMove(zoomed, scroll, max, size, dir) {
    if (zoomed) {
      var step = Math.max(40, Math.round(size * 0.8));
      if (dir < 0 && scroll > 0) return { pan: Math.max(0, scroll - step) };
      if (dir > 0 && scroll < max - 1) return { pan: Math.min(max, scroll + step) };
    }
    return { turn: dir };
  }

  /* A picture drawn `w` by `h` and turned `turn` quarter turns clockwise:
   * the room it takes ({w, h}) and the transform that sets it in that room
   * from its top left corner. */
  function turned(w, h, turn) {
    turn = ((turn % 4) + 4) % 4;
    if (turn === 1) return { w: h, h: w, transform: 'translate(' + h + 'px,0) rotate(90deg)' };
    if (turn === 2) return { w: w, h: h, transform: 'translate(' + w + 'px,' + h + 'px) rotate(180deg)' };
    if (turn === 3) return { w: h, h: w, transform: 'translate(0,' + w + 'px) rotate(270deg)' };
    return { w: w, h: h, transform: '' };
  }

  /* The turns of every item after a quarter turn of item `at` (from 1):
   * that item alone, or with `keep` every item, so a sideways ledger read
   * page after page stays turned. */
  function turnAll(turns, at, keep) {
    var next = (turns[at - 1] + 1) % 4;
    return turns.map(function (t, n) { return keep || n === at - 1 ? next : t; });
  }

  /* The table's shape for a picture "w / h" turned `turn` quarter turns. */
  function turnedRatio(ar, turn) {
    var m = /^\s*([\d.]+)\s*\/\s*([\d.]+)\s*$/.exec(ar || '');
    if (!m) return ar || '4 / 3';
    return turn % 2 ? m[2] + ' / ' + m[1] : m[1] + ' / ' + m[2];
  }

  /* What the chip says: "Back · 3 of 3", or for a record's pages "Page 2 of 5"
   * (the label already counts). */
  function chipText(label, at, count) {
    return label === 'Page ' + at ? label + ' of ' + count : label + ' · ' + at + ' of ' + count;
  }

  /* The address that remembers the picture in view: "#page-2", or
   * "#page-2-turn-1" once it is turned; '' for the first, upright one (the
   * plain address). */
  function hashFor(at, turn) {
    turn = ((turn % 4) + 4) % 4;
    if (at <= 1 && !turn) return '';
    return '#page-' + Math.max(1, at) + (turn ? '-turn-' + turn : '');
  }

  /* The picture and turn an address asks for, within `count` pictures:
   * {at, turn}, or null when it asks for none (another kind of address). */
  function readHash(hash, count) {
    var m = /^#page-(\d{1,4})(?:-turn-([123]))?$/.exec(hash || '');
    if (!m) return null;
    return { at: Math.max(1, Math.min(count, parseInt(m[1], 10))), turn: m[2] ? parseInt(m[2], 10) : 0 };
  }

  /* How much of b a covers, in square pixels. Touching a frame's edge by a
   * pixel or two (its border) covers nothing a reader would see. */
  var GRAZE = 2;
  function overlap(a, b) {
    var w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
    var h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
    return w > GRAZE && h > GRAZE ? w * h : 0;
  }


  /* Where each face's name goes, on a picture `width` by `height` pixels.
   * `faces` are {x, y, w, h, lw, lh, wrapped}: the box, the name's size on
   * one line and (a long name) its size in two lines, {lw, lh}. Each
   * name tries below its box, above it, then right and left, then below
   * and above drawn out to one side of the box, and takes the first place
   * that covers no face, no name already placed, and stays on the picture;
   * failing all, the place that covers least. When a name is left covering
   * something, the names are placed again with that one first (a few
   * times), and the placing that covers least is kept. Returns
   * [{side, x, y, wrap, clash}], the name's corner on the picture, whether
   * it goes in two lines, and how much of a face or another name it covers
   * there (0: none). The one-line places are tried first. */
  function placeInOrder(faces, order, width, height) {
    var placed = [];
    var out = [];
    order.forEach(function (n) {
      var f = faces[n];
      // The name on one line, then (a long one) in two, narrower lines.
      var sizes = [{ lw: f.lw, lh: f.lh, wrap: false }];
      if (f.wrapped) sizes.push({ lw: f.wrapped.lw, lh: f.wrapped.lh, wrap: true });
      var best = null;
      sizes.forEach(function (z) {
        var cx = f.x + f.w / 2, cy = f.y + f.h / 2;
        function along(x) { return Math.max(0, Math.min(width - z.lw, x)); }
        var below = f.y + f.h + GAP, above = f.y - GAP - z.lh;
        var tries = [
          { side: 'below', x: along(cx - z.lw / 2), y: below },
          { side: 'above', x: along(cx - z.lw / 2), y: above },
          { side: 'right', x: f.x + f.w + GAP, y: cy - z.lh / 2 },
          { side: 'left', x: f.x - GAP - z.lw, y: cy - z.lh / 2 },
          // A long name that would land on a neighbour centred can still sit
          // under or over its face drawn out to one side.
          { side: 'below', x: along(f.x + f.w - z.lw), y: below },
          { side: 'below', x: along(f.x), y: below },
          { side: 'above', x: along(f.x + f.w - z.lw), y: above },
          { side: 'above', x: along(f.x), y: above }
        ];
        tries.forEach(function (t) {
          var r = { x: t.x, y: t.y, w: z.lw, h: z.lh };
          var clash = 0;
          faces.forEach(function (o, m) { if (m !== n) clash += overlap(r, o); });
          placed.forEach(function (p) { clash += overlap(r, p); });
          var off = Math.max(0, -r.x) + Math.max(0, r.x + r.w - width) +
                    Math.max(0, -r.y) + Math.max(0, r.y + r.h - height);
          var cost = clash + off * (r.h + r.w);
          if (!best || cost < best.cost) {
            best = { side: t.side, x: t.x, y: t.y, w: z.lw, h: z.lh, wrap: z.wrap, cost: cost, clash: clash };
          }
        });
      });
      placed.push({ x: best.x, y: best.y, w: best.w, h: best.h });
      out[n] = { side: best.side, x: best.x, y: best.y, wrap: best.wrap, clash: best.clash };
    });
    return out;
  }

  function placeLabels(faces, width, height) {
    var order = faces.map(function (_, n) { return n; });
    var best = null, bestClash = Infinity;
    for (var round = 0; round <= Math.min(faces.length, 8); round++) {
      var places = placeInOrder(faces, order, width, height);
      var total = places.reduce(function (t, p) { return t + p.clash; }, 0);
      if (total < bestClash) { best = places; bestClash = total; }
      if (!total) break;
      var stuck = order.filter(function (n) { return places[n].clash > 0; })[0];
      order = [stuck].concat(order.filter(function (n) { return n !== stuck; }));
    }
    return best;
  }


  /* Do the names, placed (`placeLabels`), cover a face or one another? */
  function crowded(places) {
    return places.some(function (p) { return p.clash > 0; });
  }

  /* A file name for a download from words and an address: the words with
   * what a file name cannot hold taken out, then the address's extension
   * (".tif"); '' when the words say nothing. */
  function downloadName(words, href) {
    var base = String(words || '').replace(/[\\\/:*?"<>|\u0000-\u001f]+/g, ' ').replace(/\s+/g, ' ')
      .replace(/^[\s.]+|[\s.]+$/g, '').slice(0, 120).replace(/[\s.]+$/, '');
    if (!base) return '';
    var m = /\.([A-Za-z0-9]{1,5})$/.exec(String(href || '').split('#')[0].split('?')[0]);
    return base + (m ? '.' + m[1].toLowerCase() : '');
  }

  if (typeof module === 'object' && module.exports) {
    module.exports = { downloadName: downloadName, nextZoom: nextZoom, clampZoom: clampZoom, owns: owns,
                       placeLabels: placeLabels, crowded: crowded, arrowMove: arrowMove, turned: turned,
                       turnedRatio: turnedRatio, turnAll: turnAll, chipText: chipText,
                       hashFor: hashFor, readHash: readHash, STEPS: STEPS };
    return;
  }

  function setup(root) {
    if (root.__fhaViewer) return root.__fhaViewer;
    var items = Array.prototype.slice.call(root.querySelectorAll('[data-viewer-item]'));
    if (!items.length) return null;
    var stage = root.querySelector('[data-viewer-stage]');
    var viewport = root.querySelector('[data-viewer-viewport]');
    var chip = root.querySelector('[data-viewer-chip]');
    var full = root.querySelector('[data-viewer-download]');
    var wideButton = root.querySelector('[data-viewer-wide]');
    var facesButton = root.querySelector('[data-viewer-faces]');
    var rotateButton = root.querySelector('[data-viewer-rotate]');
    var zoomButtons = Array.prototype.slice.call(root.querySelectorAll('[data-viewer-zoom]'));
    var arrows = Array.prototype.slice.call(root.querySelectorAll('[data-viewer-step]'));
    var keepZoom = root.hasAttribute('data-viewer-keep-zoom');
    var keepTurn = root.hasAttribute('data-viewer-keep-turn');
    var remember = root.hasAttribute('data-viewer-remember');
    var count = items.length;
    var asked = remember ? readHash(window.location.hash, count) : null;
    var settled = false;   // the address is written only once the page is set up
    var at = 1;
    var zoom = 1;
    var turns = items.map(function () { return 0; });
    root.setAttribute('data-viewer-on', '');

    function current() { return items[at - 1]; }
    function img() { return current().querySelector('img'); }
    function frame() { return current().querySelector('.ws-frame'); }
    function label(i) { return items[i - 1].getAttribute('data-label') || String(i); }

    // The tools that need script show now; the download link needed none.
    zoomButtons.concat(arrows).forEach(function (b) { b.hidden = false; });
    if (facesButton) facesButton.hidden = false;
    if (rotateButton) rotateButton.hidden = false;
    if (wideButton) wideButton.hidden = false;

    /* Each name where it covers no face and no other name; when they
     * cannot all go so, the frames alone and a note saying how to see a
     * name (a hidden name still has its size, so this measures it). */
    var hint = null;
    function layoutFaces() {
      var item = current();
      var fr = frame();
      var boxes = Array.prototype.slice.call(item.querySelectorAll('.face-box'));
      if (!fr || !boxes.length || !fr.clientWidth) { if (hint) hint.hidden = true; return; }
      var faces = boxes.map(function (b) {
        var name = b.querySelector('.face-name');
        var f = { x: b.offsetLeft, y: b.offsetTop, w: b.offsetWidth, h: b.offsetHeight, lw: 0, lh: 0 };
        if (!name) return f;
        // Its size on one line, and in lines no wider than twice the frame
        // (or 7rem), measured as drawn.
        name.classList.remove('is-wrapped');
        name.style.maxWidth = '';
        f.lw = name.offsetWidth; f.lh = name.offsetHeight;
        var narrow = Math.max(2 * f.w, 112);
        if (f.lw > narrow) {
          name.classList.add('is-wrapped');
          name.style.maxWidth = narrow + 'px';
          f.wrapped = { lw: name.offsetWidth, lh: name.offsetHeight };
          name.classList.remove('is-wrapped');
          name.style.maxWidth = '';
        }
        return f;
      });
      var places = placeLabels(faces, fr.clientWidth, fr.clientHeight);
      places.forEach(function (p, n) {
        var name = boxes[n].querySelector('.face-name');
        if (!name) return;
        name.classList.toggle('is-wrapped', !!p.wrap);
        name.style.maxWidth = p.wrap ? Math.max(2 * faces[n].w, 112) + 'px' : '';
        name.style.left = Math.round(p.x - faces[n].x) + 'px';
        name.style.top = Math.round(p.y - faces[n].y) + 'px';
        name.setAttribute('data-side', p.side);
      });
      var full = crowded(places);
      // The build's guess for a page without script gives way to the measure.
      item.classList.remove('faces-crowded-small', 'faces-crowded-wide');
      item.classList.toggle('faces-crowded', full);
      if (full && !hint && stage) {
        hint = document.createElement('p');
        hint.className = 'ws-hint';
        stage.appendChild(hint);
      }
      if (hint) {
        var touch = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
        hint.textContent = touch ? 'Tap a face to see the name' : 'Point at a face to see the name';
        hint.hidden = !full || root.classList.contains('faces-off');
      }
    }

    /* The table takes the shape of the picture in view, turned. */
    function shape() {
      if (!stage) return;
      var ar = current().getAttribute('data-ar');
      if (ar) stage.style.setProperty('--ar', turnedRatio(ar, turns[at - 1]));
    }

    /* A turned picture: its frame drawn turned inside a box of the room
     * it takes, so the table centres it and a zoomed one scrolls. */
    function placeTurn() {
      var item = current(), fr = frame(), picture = img();
      var turn = turns[at - 1];
      item.classList.toggle('is-turned', turn % 2 === 1);
      if (!fr || !picture) return;
      if (!turn) {
        fr.style.transform = '';
        item.style.width = item.style.height = '';
        item.classList.remove('is-rotated');
        return;
      }
      item.classList.add('is-rotated');
      var t = turned(picture.offsetWidth, picture.offsetHeight, turn);
      item.style.width = t.w + 'px';
      item.style.height = t.h + 'px';
      fr.style.transform = t.transform;
    }

    function setTools() {
      zoomButtons.forEach(function (b) {
        var what = b.getAttribute('data-viewer-zoom');
        b.disabled = what === 'in' ? zoom >= MAX : zoom <= 1;
      });
      arrows.forEach(function (b) {
        var d = parseInt(b.getAttribute('data-viewer-step'), 10);
        b.disabled = (d < 0 && at <= 1) || (d > 0 && at >= count);
      });
    }

    /* Zoom to `z`, keeping the point (`px`, `py`, on the screen) still. */
    function setZoom(z, px, py) {
      z = clampZoom(z);
      var picture = img();
      if (!picture || !viewport) return;
      if (!picture.naturalWidth) {
        picture.addEventListener('load', function again() {
          picture.removeEventListener('load', again);
          setZoom(z, px, py);
        });
        return;
      }
      var box = viewport.getBoundingClientRect();
      if (px === undefined) { px = box.left + box.width / 2; py = box.top + box.height / 2; }
      var before = current().getBoundingClientRect();
      var fx = before.width ? (px - before.left) / before.width : 0.5;
      var fy = before.height ? (py - before.top) / before.height : 0.5;
      zoom = z;
      if (z <= 1) {
        picture.style.width = '';
        viewport.classList.remove('is-zoomed');
        placeTurn();
      } else {
        if (!viewport.classList.contains('is-zoomed')) {
          // The width it fits at, measured before the size is let go.
          picture.setAttribute('data-fit', String(picture.offsetWidth));
        }
        var fit = parseFloat(picture.getAttribute('data-fit')) || picture.offsetWidth;
        viewport.classList.add('is-zoomed');
        picture.style.width = Math.round(fit * z) + 'px';
        placeTurn();
        var after = current().getBoundingClientRect();
        viewport.scrollLeft += (after.left + fx * after.width) - px;
        viewport.scrollTop += (after.top + fy * after.height) - py;
      }
      setTools();
      layoutFaces();
    }

    /* The address says which picture is in view (see "Remember" above); a
     * replaced address, so Back still leaves the page in one press. */
    function writeHash() {
      if (!remember || !settled || !window.history || !history.replaceState) return;
      var want = hashFor(at, turns[at - 1]);
      if (!want && !/^#page-/.test(window.location.hash)) return;
      if (want === window.location.hash) return;
      try { history.replaceState(null, '', window.location.pathname + window.location.search + want); }
      catch (e) { /* an address that cannot be set is not a reason to stop */ }
    }

    function show(index) {
      index = Math.max(1, Math.min(count, index));
      var kept = keepZoom ? zoom : 1;
      if (zoom !== 1) setZoom(1);
      at = index;
      items.forEach(function (it, n) { it.hidden = n !== at - 1; });
      root.querySelectorAll('[data-viewer-for]').forEach(function (el) {
        el.hidden = !owns(el.getAttribute('data-viewer-for'), at);
      });
      var strip = root.querySelector('.ws-film');
      var focusIn = !!(strip && strip.contains(document.activeElement));
      root.querySelectorAll('[data-viewer-show]').forEach(function (a) {
        var now = a.getAttribute('data-viewer-show') === String(at);
        if (now) a.setAttribute('aria-current', 'true');
        else a.removeAttribute('aria-current');
        // One tab stop for the strip, the page in view: a long record is not
        // sixty presses of Tab (the arrow keys turn the page, and so move it).
        if (strip && strip.contains(a)) {
          a.tabIndex = now ? 0 : -1;
          if (now) {
            if (focusIn) a.focus({ preventScroll: true });
            // Bring the page in view along the strip, without moving the window.
            var box = strip.getBoundingClientRect(), me = a.getBoundingClientRect();
            if (me.width) strip.scrollLeft += (me.left - box.left) - (strip.clientWidth - me.width) / 2;
          }
        }
      });
      if (chip) chip.textContent = chipText(label(at), at, count);
      if (full) full.href = img().getAttribute('data-full') || img().getAttribute('src');
      nameDownload();
      shape();
      setTools();
      var picture = img();
      function ready() {
        placeTurn();
        if (kept > 1) setZoom(kept);
        layoutFaces();
      }
      if (picture.complete) ready();
      else picture.addEventListener('load', function once() {
        picture.removeEventListener('load', once);
        ready();
      });
      var ev;
      try {
        ev = new CustomEvent('fha:viewer', { detail: { index: at, label: label(at) } });
      } catch (e) {
        ev = document.createEvent('CustomEvent');
        ev.initCustomEvent('fha:viewer', false, false, { index: at, label: label(at) });
      }
      root.dispatchEvent(ev);
      writeHash();
    }

    /* Full width: the box as wide as the window, in place. The window's width
     * is the page's own (`clientWidth`, without a scroll bar, which `100vw`
     * would count), and the box is moved left by where its column starts, so
     * both edges meet the window. Measured with the old size let go. */
    var wide = false;
    function fitWide() {
      root.style.removeProperty('--ws-w');
      root.style.removeProperty('--ws-shift');
      var left = root.getBoundingClientRect().left + (window.pageXOffset || 0);
      root.style.setProperty('--ws-w', document.documentElement.clientWidth + 'px');
      root.style.setProperty('--ws-shift', Math.round(left) + 'px');
    }
    // The picture is laid out again for the new size, keeping the zoom.
    function refit() {
      var z = zoom;
      if (zoom !== 1) setZoom(1);
      placeTurn();
      if (z > 1) setZoom(z);
      layoutFaces();
    }
    // A phone's box is the window's width already (the button is hidden).
    function phoneWidth() {
      return !!(window.matchMedia && window.matchMedia('(max-width: 39.99rem)').matches);
    }
    function setWide(on, stay) {
      if (!wideButton || on === wide) return;
      wide = on;
      root.classList.toggle('is-wide', on);
      // The source page's frame gives its columns up to one while the box is
      // wide (a class, so a browser without :has() does the same).
      var frameBox = root.closest ? root.closest('.source-frame') : null;
      if (frameBox) frameBox.classList.toggle('has-wide-viewer', on);
      if (on) fitWide();
      else { root.style.removeProperty('--ws-w'); root.style.removeProperty('--ws-shift'); }
      // Its name stays "Full width"; aria-pressed says it is on, and the
      // tooltip says what pressing does (as the Face tags button does).
      wideButton.setAttribute('aria-pressed', on ? 'true' : 'false');
      wideButton.setAttribute('title', on ? 'Back to normal width' : 'Make the viewer full width');
      refit();
      // The page moves around the box (the title and facts go above it on a
      // source page), so the box is brought to the top of the window: the
      // button just pressed, and the scan, stay in view.
      if (!stay && root.scrollIntoView) root.scrollIntoView(true);
      // A scroll bar that came or went with the new height changes the width.
      if (on && window.requestAnimationFrame) {
        window.requestAnimationFrame(function () { if (wide) { fitWide(); refit(); } });
      }
    }
    if (wideButton) wideButton.addEventListener('click', function () { setWide(!wide); });

    /* The download link names the file for what the page shows: the picture's
     * own description ("Page 2 of Letter from Margaret"), with the served
     * file's extension, so a family-site copy with a hashed name still saves
     * as something a person can find. Nothing readable: the bare attribute. */
    function nameDownload() {
      if (!full) return;
      var name = downloadName(img().getAttribute('alt'), full.getAttribute('href'));
      if (name) full.setAttribute('download', name); else full.setAttribute('download', '');
    }

    function rotate() {
      var z = zoom;
      if (zoom !== 1) setZoom(1);
      turns = turnAll(turns, at, keepTurn);
      shape();
      placeTurn();
      if (z > 1) setZoom(z);
      layoutFaces();
      writeHash();
    }

    arrows.forEach(function (b) {
      b.addEventListener('click', function () {
        show(at + parseInt(b.getAttribute('data-viewer-step'), 10));
      });
    });
    root.querySelectorAll('[data-viewer-show]').forEach(function (a) {
      a.addEventListener('click', function (ev) {
        if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button) return;
        ev.preventDefault();
        show(parseInt(a.getAttribute('data-viewer-show'), 10));
      });
    });
    zoomButtons.forEach(function (b) {
      b.addEventListener('click', function () {
        var what = b.getAttribute('data-viewer-zoom');
        setZoom(what === 'fit' ? 1 : nextZoom(zoom, what === 'in' ? 1 : -1));
      });
    });
    if (rotateButton) rotateButton.addEventListener('click', rotate);
    if (facesButton) {
      facesButton.addEventListener('click', function () {
        var on = facesButton.getAttribute('aria-pressed') !== 'true';
        facesButton.setAttribute('aria-pressed', on ? 'true' : 'false');
        facesButton.setAttribute('title', on ? 'Face tags: shown' : 'Face tags: hidden');
        root.classList.toggle('faces-off', !on);
        if (hint) hint.hidden = !on || !current().classList.contains('faces-crowded');
      });
    }

    // Keys: anywhere in the viewer, never while typing.
    root.addEventListener('keydown', function (ev) {
      var t = ev.target;
      if (ev.altKey || ev.ctrlKey || ev.metaKey) return;
      if (t && /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)) return;
      var k = ev.key;
      if (k === 'Escape') { if (wide) { ev.preventDefault(); setWide(false); wideButton.focus(); } return; }
      if (k === '+' || k === '=') { ev.preventDefault(); setZoom(nextZoom(zoom, 1)); }
      else if (k === '-' || k === '_') { ev.preventDefault(); setZoom(nextZoom(zoom, -1)); }
      else if (k === '0') { ev.preventDefault(); setZoom(1); }
      else if ((k === 'r' || k === 'R') && rotateButton) { ev.preventDefault(); rotate(); }
      else if (k === 'ArrowLeft' || k === 'ArrowRight') {
        var dir = k === 'ArrowLeft' ? -1 : 1;
        var move = arrowMove(zoom > 1, viewport ? viewport.scrollLeft : 0,
                             viewport ? viewport.scrollWidth - viewport.clientWidth : 0,
                             viewport ? viewport.clientWidth : 0, dir);
        if (move.pan !== undefined) { ev.preventDefault(); viewport.scrollLeft = move.pan; }
        else if (count > 1 && at + dir >= 1 && at + dir <= count) { ev.preventDefault(); show(at + dir); }
      } else if ((k === 'ArrowUp' || k === 'ArrowDown') && zoom > 1 && viewport) {
        var up = arrowMove(true, viewport.scrollTop, viewport.scrollHeight - viewport.clientHeight,
                           viewport.clientHeight, k === 'ArrowUp' ? -1 : 1);
        if (up.pan !== undefined) { ev.preventDefault(); viewport.scrollTop = up.pan; }
      }
    });

    if (viewport) {
      // The wheel zooms only with Ctrl or Cmd held; a plain wheel scrolls
      // the page, zoomed or not (the table hides its own scroll bars).
      viewport.addEventListener('wheel', function (ev) {
        if (!ev.ctrlKey && !ev.metaKey) return;
        ev.preventDefault();
        setZoom(zoom * Math.exp(-ev.deltaY * 0.0025), ev.clientX, ev.clientY);
      }, { passive: false });

      // Two fingers zoom; one finger, or the mouse, drags a zoomed picture.
      var pointers = {};
      var pinch = null, drag = null;
      function list() { return Object.keys(pointers).map(function (k) { return pointers[k]; }); }
      function spread(ps) { return Math.hypot(ps[0].x - ps[1].x, ps[0].y - ps[1].y); }
      viewport.addEventListener('pointerdown', function (ev) {
        pointers[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
        var ps = list();
        if (ps.length === 2) {
          pinch = { d: spread(ps), z: zoom };
          drag = null;
        } else if (ps.length === 1 && zoom > 1 && (ev.pointerType !== 'mouse' || ev.button === 0)) {
          drag = { x: ev.clientX, y: ev.clientY, l: viewport.scrollLeft, t: viewport.scrollTop };
          viewport.classList.add('is-dragging');
          if (viewport.setPointerCapture) viewport.setPointerCapture(ev.pointerId);
          ev.preventDefault();
        }
      });
      viewport.addEventListener('pointermove', function (ev) {
        if (!pointers[ev.pointerId]) return;
        pointers[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
        var ps = list();
        if (pinch && ps.length === 2) {
          var d = spread(ps);
          if (pinch.d > 0) {
            setZoom(pinch.z * d / pinch.d, (ps[0].x + ps[1].x) / 2, (ps[0].y + ps[1].y) / 2);
          }
        } else if (drag) {
          viewport.scrollLeft = drag.l - (ev.clientX - drag.x);
          viewport.scrollTop = drag.t - (ev.clientY - drag.y);
        }
      });
      function end(ev) {
        delete pointers[ev.pointerId];
        if (list().length < 2) pinch = null;
        if (drag) { drag = null; viewport.classList.remove('is-dragging'); }
      }
      viewport.addEventListener('pointerup', end);
      viewport.addEventListener('pointercancel', end);
      viewport.addEventListener('pointerleave', function (ev) { if (ev.pointerType === 'mouse') end(ev); });
    }

    // A face and its name light up together, tags on or off.
    function light(face, on) {
      root.querySelectorAll('[data-face]').forEach(function (el) {
        if (el.getAttribute('data-face') === face) el.classList.toggle('is-lit', on);
      });
    }
    root.querySelectorAll('[data-face]').forEach(function (el) {
      var face = el.getAttribute('data-face');
      el.addEventListener('mouseenter', function () { light(face, true); });
      el.addEventListener('mouseleave', function () { light(face, false); });
      el.addEventListener('focusin', function () { light(face, true); });
      el.addEventListener('focusout', function () { light(face, false); });
    });
    // A tap on a face picks it: its name shows and its line in the list is
    // lit, until another face or the same one is tapped.
    var picked = null;
    function pick(face) {
      picked = picked === face ? null : face;
      root.querySelectorAll('[data-face]').forEach(function (el) {
        el.classList.toggle('is-picked', picked !== null && el.getAttribute('data-face') === picked);
      });
    }
    root.querySelectorAll('.face-box[data-face]').forEach(function (box) {
      box.addEventListener('click', function () { pick(box.getAttribute('data-face')); });
    });

    var resizing = null;
    window.addEventListener('resize', function () {
      clearTimeout(resizing);
      resizing = setTimeout(function () {
        if (wide && phoneWidth()) setWide(false, true);
        if (wide) fitWide();
        if (zoom !== 1) setZoom(1);
        placeTurn();
        layoutFaces();
      }, 120);
    });

    show(1);
    if (asked) {
      if (asked.turn) turns = items.map(function (_, n) { return keepTurn || n === asked.at - 1 ? asked.turn : 0; });
      show(asked.at);
    }
    settled = true;
    if (remember) {
      window.addEventListener('hashchange', function () {
        var now = readHash(window.location.hash, count);
        if (now && now.at !== at) show(now.at);
      });
    }
    // A sheet shows every picture; the small ones that wait to be scrolled
    // to are fetched when it is asked for.
    if (remember) window.addEventListener('beforeprint', function () {
      root.querySelectorAll('img[loading="lazy"]').forEach(function (i) { i.loading = 'eager'; });
    });
    var api = { show: show, zoom: setZoom, rotate: rotate, wide: setWide, at: function () { return at; } };
    root.__fhaViewer = api;
    return api;
  }

  window.FhaViewer = { setup: setup };
  function start() { document.querySelectorAll('[data-viewer]').forEach(setup); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
