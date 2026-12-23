/* fha-frame.js: the one frame every family tree on the site sits in.
 *
 * A relative takes hold of a chart as they would a map: drag it to move it,
 * two fingers or Ctrl and the wheel to zoom where the pointer is, three
 * buttons to zoom in, zoom out and see it whole. The buttons stay on the
 * screen while the chart is in view and never lie over a person: they stand
 * in the frame's bottom right corner, where a drawing too wide for the room
 * beside them stops short, and on a narrow screen in a strip that comes after
 * the chart's last row. Until the reader is there, the rows pass behind the
 * strip at the foot of the screen, as behind a toolbar.
 *
 * The page always scrolls past the frame: a plain wheel, and one finger while
 * the chart is at its opening size, belong to the page (the picture viewer's
 * and the family map's rule). The Charts page, the family tree on a person
 * page and the tree on the relationship page all use it.
 *
 * How it moves: the drawing is an SVG inside a box that scrolls. The box is
 * as tall as the drawing at its opening size, so at that size nothing is
 * hidden above or below and the page's own scroll reads down a long chart;
 * sideways the box scrolls by itself. Zoomed in past the opening size, the
 * box keeps its height and the drawing scrolls inside it both ways. Moving
 * the box's scroll, not the SVG's viewBox, keeps the browser's own help: a
 * box the keyboard reaches is brought into view, and a chart saves and
 * prints whole. `cap` keeps the box to most of the window instead, for a
 * chart whose start person is halfway down it, on a screen with a mouse.
 *
 * By keyboard a chart is one Tab stop: the arrow keys go from box to box,
 * and the next Tab leaves it. A screen reader says so on the way in.
 *
 *   var frame = FhaFrame.make(box, {open: function (width, room) {...}});
 *   frame.show(svgText, {start: '.chart-root', cap: true});   a new drawing
 *   frame.show(svgText, {hold: '[data-fold="a"]'});   the same chart, redrawn:
 *                      the zoom stays, and that box stays where it is
 *
 * `open` gives the size the drawing opens at (1: as drawn); `room` is the
 * width it has, `frame.room()`. `onchange` is called whenever the drawing
 * moves or changes size. The pure functions are exported for node. Nothing
 * is fetched or stored. */
(function (global) {
  'use strict';

  var DRAG = 5;           // pixels of travel that make a press a drag, not a click
  var STEP = 1.25;        // one press of a zoom button
  var MIN = 0.25, MAX = 4;
  // Both are in design/styles.css too (.tree-frame).
  var GUTTER = 52;        // the strip at the right the buttons stand in, one over another
  var NARROW = '(max-width: 40rem)';    // the screens on which they stand in a strip across the foot instead
  var SHORTEST = 136;     // the frame is never shorter than its three buttons
  var CAP = 0.75;         // of the window's height, for a frame with `cap`

  /* The scale after one step of `factor`: held between MIN and MAX, but Fit
   * may have gone below MIN, and then zooming out never zooms in. */
  function step(scale, factor) {
    var next = scale * factor;
    if (factor < 1) return Math.max(Math.min(MIN, scale), next);
    return Math.min(Math.max(MAX, scale), next);
  }

  /* The scale that shows the whole drawing: no wider than `room`, no taller
   * than `tall`, and never larger than it opens. */
  function fitScale(width, height, room, tall, open) {
    return Math.min(room / width, tall / height, open);
  }

  /* Whether a drawing `width` wide has to stop short of the buttons' strip
   * in a frame `full` wide: not while it stands clear of them in the middle. */
  function beside(width, full) { return width > full - 2 * GUTTER; }

  /* The box an arrow key goes to from `from`: for left and right the one
   * beside it, in its own row and no further off than a box is wide (a wife,
   * before a child on the next row); else the nearest whose middle lies that
   * way. Boxes are [left, top, right, bottom]; returns the index in `boxes`,
   * or -1. */
  function nearest(boxes, from, key) {
    var across = key === 'ArrowLeft' || key === 'ArrowRight';
    var sign = key === 'ArrowRight' || key === 'ArrowDown' ? 1 : -1;
    var a = across ? 0 : 1, b = across ? 1 : 0;     // the way it goes, and the way across it
    function mid(r, axis) { return (r[axis] + r[axis + 2]) / 2; }
    var here = boxes[from], best = -1, least = Infinity;
    boxes.forEach(function (r, i) {
      if (i === from || sign * (mid(r, a) - mid(here, a)) < 2) return;
      var along = Math.max(0, sign > 0 ? r[a] - here[a + 2] : here[a] - r[a + 2]);
      var aside = Math.max(0, r[b] - here[b + 2], here[b] - r[b + 2]);
      var cost = along + 3 * aside + 0.2 * Math.abs(mid(r, a) - mid(here, a)) + 0.1 * Math.abs(mid(r, b) - mid(here, b));
      if (across && !aside && along <= here[2] - here[0]) cost -= 1e6;
      if (cost < least) { least = cost; best = i; }
    });
    return best;
  }

  var api = { step: step, fitScale: fitScale, beside: beside, nearest: nearest,
              GUTTER: GUTTER, SHORTEST: SHORTEST, MIN: MIN, MAX: MAX };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (!global.document) return;

  var ICONS = {
    'in': '<circle cx="8.5" cy="8.5" r="5"/><path d="M12.3 12.3 17 17M8.5 6.3v4.4M6.3 8.5h4.4"/>',
    out: '<circle cx="8.5" cy="8.5" r="5"/><path d="M12.3 12.3 17 17M6.3 8.5h4.4"/>',
    fit: '<path d="M3.5 7.5v-4h4M12.5 3.5h4v4M16.5 12.5v4h-4M7.5 16.5h-4v-4"/>'
  };
  var WORDS = { 'in': 'Zoom in', out: 'Zoom out', fit: 'Show the whole chart' };

  // Whether the pointer is on a chart, for a sideways swipe (.on-tree in
  // design/styles.css). A finger is told as it comes down; by :hover it would
  // not be known until it had rested.
  global.document.addEventListener('pointerover', function (e) {
    global.document.documentElement.classList.toggle('on-tree', !!e.target.closest('.tree-frame'));
  });

  var made = 0;

  function make(box, opts) {
    opts = opts || {};
    var doc = global.document;
    var wrap = doc.createElement('div');
    wrap.className = 'tree-frame';
    box.parentNode.insertBefore(wrap, box);
    wrap.appendChild(box);
    box.classList.add('tree-frame-box');
    var tools = doc.createElement('div');
    tools.className = 'tree-frame-tools';
    tools.innerHTML = '<div class="tree-frame-buttons">' + ['in', 'out', 'fit'].map(function (how) {
      return '<button type="button" class="ib" data-chart-zoom="' + how + '" aria-label="' + WORDS[how] + '" title="' + WORDS[how] +
        '"><svg class="icon" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">' +
        ICONS[how] + '</svg></button>';
    }).join('') + '</div>';
    wrap.appendChild(tools);
    var keys = doc.createElement('p');
    keys.id = 'tree-frame-keys-' + (++made);
    keys.hidden = true;
    keys.textContent = 'The arrow keys move from person to person.';
    wrap.appendChild(keys);

    var svg = null, inner = null, W = 1, H = 1;
    var scale = 1, open = 1, mode = 'open', cap = false, start = null, full = 0;

    function changed() { if (opts.onchange) opts.onchange(); }
    function pageBy(dy) { if (Math.abs(dy) >= 0.5) global.scrollBy({ top: dy, left: 0, behavior: 'instant' }); }

    /* Are the buttons in the strip across the foot? */
    function under() { return !!(global.matchMedia && global.matchMedia(NARROW).matches); }
    /* Where the window stops showing the chart: at the strip, if there is
     * one, for what is behind it cannot be seen. */
    function foot() {
      var strip = under() && tools.firstChild.getBoundingClientRect();
      return strip && strip.height ? Math.min(global.innerHeight, strip.top) : global.innerHeight;
    }
    /* The width a drawing has without running past the frame's side or under
     * the buttons. */
    function room() { return wrap.clientWidth - (under() ? 0 : GUTTER); }

    /* Draw at scale `s`: the drawing's size, its area, and the frame's
     * height (the drawing's, up to its opening size). */
    function size(s) {
      scale = s;
      full = wrap.clientWidth;
      wrap.classList.toggle('is-beside', !under() && beside(W * s, full));
      inner.style.padding = '';
      inner.style.width = Math.max(box.clientWidth, Math.ceil(W * s)) + 'px';
      svg.style.width = (W * s).toFixed(2) + 'px';
      svg.style.height = (H * s).toFixed(2) + 'px';
      var tall = H * Math.min(s, open);
      if (cap) tall = Math.min(tall, Math.max(420, global.innerHeight * CAP));
      box.style.height = Math.max(SHORTEST, Math.ceil(tall)) + 'px';
      // Past its opening size one finger moves the chart (styles.css).
      wrap.classList.toggle('is-zoomed', s > open * 1.001);
    }

    /* Move the drawing `dx` to the left, after `size`. One wider than the
     * frame may leave blank frame at its side for it: a small chart zoomed
     * past the frame's width must not slide away from the pointer. */
    function shift(dx) {
      var wide = inner.offsetWidth, to = box.scrollLeft + dx, most = wide - box.clientWidth;
      if (most > 0 && (to < 0 || to > most)) {
        inner.style.width = (to < 0 ? wide - to : box.clientWidth + to) + 'px';
        inner.style[to < 0 ? 'paddingLeft' : 'paddingRight'] = (to < 0 ? -to : to - most) + 'px';
      }
      box.scrollLeft = to;
    }

    /* Put `el` in the middle of the frame, where there is chart to spare. */
    function centre(el) {
      if (!el) return;
      var r = el.getBoundingClientRect(), b = box.getBoundingClientRect();
      box.scrollLeft += r.left + r.width / 2 - b.left - box.clientWidth / 2;
      box.scrollTop += r.top + r.height / 2 - b.top - box.clientHeight / 2;
    }

    function fitted() { return fitScale(W, H, room(), Math.max(240, global.innerHeight - 120), open); }

    function opening() {
      mode = 'open';
      open = opts.open ? opts.open(W, room()) : 1;
      size(open);
      centre(start && svg.querySelector(start));
    }

    /* Zoom to `next`, the part of the chart at (x, y) on the screen staying
     * there; the page moves only for what the frame itself cannot. */
    function zoomTo(next, x, y, still) {
      if (!svg) return;
      var was = svg.getBoundingClientRect();
      var px = (x - was.left) / was.width, py = (y - was.top) / was.height;
      size(next);
      var now = svg.getBoundingClientRect();
      shift(now.left + px * now.width - x);
      box.scrollTop += now.top + py * now.height - y;
      now = svg.getBoundingClientRect();
      if (!still) pageBy(now.top + py * now.height - y);
      changed();
    }

    function press(how, button) {
      var b = box.getBoundingClientRect(), at = button.getBoundingClientRect().top;
      // The middle of what the reader can see of the chart.
      var x = b.left + box.clientWidth / 2;
      var y = (Math.max(b.top, 0) + Math.min(b.bottom, foot())) / 2;
      if (how === 'fit') {
        mode = 'fit';
        zoomTo(fitted(), x, y, true);
        box.scrollLeft = 0; box.scrollTop = 0;
        // The whole of it on the screen, not only in the frame.
        wrap.scrollIntoView({ block: 'nearest', behavior: 'instant' });
        changed();
        return;
      }
      mode = 'free';
      zoomTo(step(scale, how === 'in' ? STEP : 1 / STEP), x, y, true);
      // The button stays under the pointer, for the next press.
      pageBy(button.getBoundingClientRect().top - at);
    }
    tools.addEventListener('click', function (e) {
      var b = e.target.closest && e.target.closest('[data-chart-zoom]');
      if (b && svg) press(b.getAttribute('data-chart-zoom'), b);
    });

    /* Move the chart by a drag of (dx, dy). What the frame has no more
     * chart for moves the page, so a long chart follows the hand: always for
     * a finger, which must never be held on the chart, and for a mouse only
     * while an edge of the chart is off the screen that way. */
    function panBy(dx, dy, finger) {
      var top = box.scrollTop;
      box.scrollLeft -= dx;
      box.scrollTop -= dy;
      var left = dy - (top - box.scrollTop);
      if (Math.abs(left) < 0.5) return;
      var r = box.getBoundingClientRect();
      if (finger || (left < 0 && r.bottom > foot() + 1) || (left > 0 && r.top < 0)) pageBy(-left);
    }

    // ---- the wheel ----
    box.addEventListener('wheel', function (e) {
      if (!svg || !(e.ctrlKey || e.metaKey)) return;    // a plain wheel is the page's
      e.preventDefault();
      // Held to half a doubling a notch, as on the family map.
      var by = -e.deltaY * (e.deltaMode === 1 ? 0.05 : e.deltaMode ? 1 : 0.002) * 10;
      mode = 'free';
      zoomTo(step(scale, Math.pow(2, Math.max(-0.5, Math.min(0.5, by)))), e.clientX, e.clientY);
    }, { passive: false });

    // ---- a mouse or a pen: drag to move ----
    var held = null, dragged = false;
    box.addEventListener('pointerdown', function (e) {
      dragged = false;
      if (!svg || e.pointerType === 'touch' || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
      held = { id: e.pointerId, x: e.clientX, y: e.clientY, moving: false };
    });
    box.addEventListener('pointermove', function (e) {
      if (!held || e.pointerId !== held.id) return;
      if (!(e.buttons & 1)) { drop(); return; }    // let go outside the window
      var dx = e.clientX - held.x, dy = e.clientY - held.y;
      if (!held.moving) {
        if (Math.abs(dx) < DRAG && Math.abs(dy) < DRAG) return;
        held.moving = true;
        // Taken only once it is a drag: a capture on the press would take
        // the click from the box under it.
        try { box.setPointerCapture(held.id); } catch (err) { /* a pointer already gone */ }
        wrap.classList.add('is-held');
      }
      held.x = e.clientX; held.y = e.clientY;
      panBy(dx, dy, false);
    });
    function drop() {
      if (!held) return;
      if (held.moving) swallow();
      held = null;
      wrap.classList.remove('is-held');
    }
    box.addEventListener('pointerup', drop);
    box.addEventListener('pointercancel', drop);
    // A drag never counts as a click: the click that ends it stops here. It
    // comes at once, so the mark is gone before the reader's next press or key.
    function swallow() {
      dragged = true;
      global.setTimeout(function () { dragged = false; }, 0);
    }
    wrap.addEventListener('click', function (e) {
      if (!dragged) return;
      dragged = false;
      e.preventDefault(); e.stopPropagation();
    }, true);
    // A link dragged is the chart moving, not a link carried to another window.
    box.addEventListener('dragstart', function (e) { e.preventDefault(); });

    // ---- fingers ----
    var fingers = null;
    function spread(t) {
      return { d: Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY) || 1,
               x: (t[0].clientX + t[1].clientX) / 2, y: (t[0].clientY + t[1].clientY) / 2 };
    }
    box.addEventListener('touchstart', function (e) {
      if (!svg) return;
      if (e.touches.length === 2) {
        fingers = spread(e.touches);
        if (e.cancelable) e.preventDefault();    // the chart zooms, not the whole page
      } else if (e.touches.length === 1 && wrap.classList.contains('is-zoomed')) {
        fingers = { x: e.touches[0].clientX, y: e.touches[0].clientY, moving: false };
      } else fingers = null;
    }, { passive: false });
    box.addEventListener('touchmove', function (e) {
      if (!fingers) return;
      if (fingers.d && e.touches.length === 2) {
        if (e.cancelable) e.preventDefault();
        var now = spread(e.touches);
        mode = 'free';
        panBy(now.x - fingers.x, now.y - fingers.y, true);
        zoomTo(step(scale, now.d / fingers.d), now.x, now.y);
        fingers = now;
      } else if (!fingers.d && e.touches.length === 1) {
        var t = e.touches[0], dx = t.clientX - fingers.x, dy = t.clientY - fingers.y;
        if (!fingers.moving && Math.abs(dx) < DRAG && Math.abs(dy) < DRAG) return;
        if (e.cancelable) e.preventDefault();
        fingers = { x: t.clientX, y: t.clientY, moving: true };
        panBy(dx, dy, true);
      }
    }, { passive: false });
    function lift(e) {
      if (fingers && (fingers.moving || fingers.d)) swallow();
      // One finger left of two goes on moving the chart if it is zoomed in.
      fingers = e.touches.length === 1 && wrap.classList.contains('is-zoomed') ?
        { x: e.touches[0].clientX, y: e.touches[0].clientY, moving: true } : null;
    }
    box.addEventListener('touchend', lift);
    box.addEventListener('touchcancel', lift);
    // Safari's own pinch, which its touch events do not always stop.
    box.addEventListener('gesturestart', function (e) { e.preventDefault(); });

    // ---- the keyboard ----
    function stops() { return Array.prototype.slice.call(svg.querySelectorAll('a[href], [role="button"]')); }
    function onlyStop(el) {
      stops().forEach(function (s) { s.setAttribute('tabindex', s === el ? '0' : '-1'); });
    }
    box.addEventListener('focusin', function (e) {
      var s = svg && e.target.closest && e.target.closest('a[href], [role="button"]');
      if (s && svg.contains(s)) onlyStop(s);
    });
    box.addEventListener('keydown', function (e) {
      if (!/^Arrow/.test(e.key) || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || !svg) return;
      var list = stops(), from = list.indexOf(e.target.closest('a[href], [role="button"]'));
      if (from < 0) return;
      var to = nearest(list.map(function (s) {
        var r = s.getBoundingClientRect();
        return [r.left, r.top, r.right, r.bottom];
      }), from, e.key);
      if (to < 0) return;
      e.preventDefault();
      list[to].focus({ preventScroll: true });
      list[to].scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' });
    });

    box.addEventListener('scroll', changed);

    /* A new width (a turned phone, a narrower window): a chart the reader
     * has not zoomed is fitted to it again; any other keeps its size. */
    var settle = null;
    function refit() {
      if (settle) global.clearTimeout(settle);
      settle = global.setTimeout(function () {
        settle = null;
        if (!svg || Math.abs(wrap.clientWidth - full) < 2) return;
        if (mode === 'open') opening();
        else if (mode === 'fit') size(fitted());
        else size(scale);
        changed();
      }, 150);
    }
    global.addEventListener('resize', refit);
    global.addEventListener('orientationchange', refit);

    /* Put a drawing in the frame. With `hold` (a selector) it is the same
     * chart drawn again: the zoom stays, and so does that part of it on the
     * screen; else it opens at its opening size on `start`. */
    function show(text, how) {
      how = how || {};
      fromPaper();
      var before = how.hold && svg && svg.querySelector(how.hold);
      var at = before && before.getBoundingClientRect();
      var focus = svg && svg.contains(doc.activeElement) && how.hold;
      var x = box.scrollLeft, y = box.scrollTop;
      box.innerHTML = '<div class="tree-frame-area">' + text + '</div>';
      inner = box.firstChild;
      svg = inner.querySelector('svg');
      wrap.classList.toggle('is-empty', !svg);
      if (!svg) { box.style.height = ''; return null; }
      svg.setAttribute('aria-describedby', keys.id);
      var vb = svg.getAttribute('viewBox').split(/\s+/).map(Number);
      W = vb[2]; H = vb[3];
      cap = !!how.cap && !(global.matchMedia && global.matchMedia('(pointer: coarse)').matches);
      start = how.start || null;
      if (!how.hold) opening();
      else {
        open = opts.open ? opts.open(W, room()) : 1;
        size(mode === 'open' ? open : scale);
        box.scrollLeft = x; box.scrollTop = y;
        var after = svg.querySelector(how.hold);
        if (at && after) {
          var now = after.getBoundingClientRect();
          shift(now.left - at.left);
          box.scrollTop += now.top - at.top;
          pageBy(after.getBoundingClientRect().top - at.top);
          if (focus) after.focus({ preventScroll: true });
        }
      }
      var first = (how.hold && svg.querySelector(how.hold)) || (start && svg.querySelector(start));
      var list = stops();
      if (first && !first.matches('a[href], [role="button"]')) first = null;
      onlyStop(first || list[0]);
      changed();
      return svg;
    }

    // ---- paper ----
    /* Put the reader's drawing aside whole, for `fromPaper`: before the page
     * changes the frame's shape, which would move the drawing in it. */
    var LOOK = ['is-zoomed', 'is-beside'], aside = null;
    function putAside() {
      if (aside) return;
      aside = { inner: inner, svg: svg, x: box.scrollLeft, y: box.scrollTop, height: box.style.height,
                look: LOOK.filter(function (name) { return wrap.classList.contains(name); }) };
    }

    /* Another drawing for the paper, at its own size with the frame out of
     * the way. */
    function forPaper(text) {
      putAside();
      box.innerHTML = text;
      svg = null;
      box.style.height = '';
      LOOK.forEach(function (name) { wrap.classList.remove(name); });
      return box.querySelector('svg');
    }

    /* The reader's drawing back in the frame, at their zoom and place. */
    function fromPaper() {
      if (!aside) return;
      var was = aside;
      aside = null;
      inner = was.inner; svg = was.svg;
      box.innerHTML = '';
      if (inner) box.appendChild(inner);
      box.style.height = was.height;
      was.look.forEach(function (name) { wrap.classList.add(name); });
      box.scrollLeft = was.x; box.scrollTop = was.y;
      refit();
    }

    // The page is laid out anew for paper, and may lose its scroll and the
    // element the keyboard is on. The reader has both again when every
    // script on the page has undone its own print layout.
    var before = null;
    global.addEventListener('beforeprint', function () {
      before = before || { y: global.scrollY, focus: doc.activeElement };
    }, true);
    global.addEventListener('afterprint', function () {
      global.setTimeout(function () {
        if (!before) return;
        if (before.focus && doc.activeElement === doc.body) before.focus.focus({ preventScroll: true });
        global.scrollTo({ top: before.y, behavior: 'instant' });
        before = null;
        changed();    // (a card beside its box was placed for another scroll)
      }, 0);
    });

    return { wrap: wrap, show: show, putAside: putAside, forPaper: forPaper, fromPaper: fromPaper, room: room,
             foot: foot, svg: function () { return svg; }, scale: function () { return scale; } };
  }

  api.make = make;
  global.FhaFrame = api;
})(typeof window !== 'undefined' ? window : this);
