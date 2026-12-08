/* fha-site.js: the helper every site page loads.
 *
 * For someone on a slow line: the big chart and map scripts (D3, the world
 * outline) wait until the page's words are on the screen, and load when
 * their section comes near or once the page has finished loading.
 *
 * For someone printing a page: a "Print this page" button where a page
 * offers one, which first waits for a chart still on its way, and charts and sections folded shut on screen are opened so
 * they reach the paper, a family tree wider than the paper is scaled to
 * fit, and a chart zoomed or dragged on screen prints whole. All of it is
 * put back afterwards. The interactive descendant explorer is left
 * alone: it draws itself only when opened on screen, so it is not printed.
 * No network, no storage; it only reads and sets attributes on this page. */

/* The chart and map scripts a page lists as
 * <script type="fha/lazy" data-src="..." data-near="selector">. A browser
 * neither fetches nor runs a script of a type it does not know, so the page
 * paints its words first. They load, in the order listed (D3 before the
 * charts drawn with it), when a section named in data-near comes within a
 * screen of view, or once the page has finished loading and the browser is
 * idle, whichever is first, so a chart is drawn before the reader reaches
 * it or prints. Then `fha:lazy-loaded` is sent on the document (and
 * window.FHA_LAZY_LOADED set) for a page script that was waiting. Plain
 * script tags, so it works from a USB stick (file://) as on the web. */
(function () {
  var tags = Array.prototype.slice.call(document.querySelectorAll('script[type="fha/lazy"][data-src]'));
  if (!tags.length) return;
  var started = false;
  var observer = null;

  function done() {
    window.FHA_LAZY_LOADED = true;
    document.dispatchEvent(new Event('fha:lazy-loaded'));
  }

  function start() {
    if (started) return;
    started = true;
    if (observer) observer.disconnect();
    var last = null;
    tags.forEach(function (t) {
      var s = document.createElement('script');
      s.src = t.getAttribute('data-src');
      // Added by script, they would run as each arrives; async = false runs
      // them in the order added, while they still download side by side.
      s.async = false;
      t.parentNode.insertBefore(s, t.nextSibling);
      last = s;
    });
    // A missing file still ends the wait: the page keeps its lists.
    last.addEventListener('load', done);
    last.addEventListener('error', done);
  }

  var near = [];
  tags.forEach(function (t) {
    var sel = t.getAttribute('data-near');
    if (!sel) return;
    try {
      Array.prototype.forEach.call(document.querySelectorAll(sel), function (el) {
        if (near.indexOf(el) < 0) near.push(el);
      });
    } catch (e) { /* a bad selector only loses the early start */ }
  });
  if (near.length && 'IntersectionObserver' in window) {
    observer = new IntersectionObserver(function (entries) {
      if (entries.some(function (e) { return e.isIntersecting; })) start();
    }, { rootMargin: '0px 0px 100% 0px' });
    near.forEach(function (el) { observer.observe(el); });
  }

  function whenIdle() {
    if (window.requestIdleCallback) window.requestIdleCallback(start, { timeout: 2000 });
    else window.setTimeout(start, 200);
  }
  if (document.readyState === 'complete') whenIdle();
  else window.addEventListener('load', whenIdle);
  // Printing asks for them too. The browser takes its picture of the page
  // as soon as beforeprint ends, so a chart still on its way prints as its
  // list; the "Print this page" button below waits for them instead.
  window.addEventListener('beforeprint', start);
  window.fhaWhenChartsLoaded = function (cb) {
    if (window.FHA_LAZY_LOADED) { cb(); return; }
    document.addEventListener('fha:lazy-loaded', function () { window.setTimeout(cb, 50); }, { once: true });
    start();
  };
})();

(function () {
  var opened = [];
  var fitted = [];
  // A family tree wider than the paper gets narrower boxes
  // (.ftree-print-compact) and is then scaled down to fit, never cut at the
  // edge, but never below MIN_ZOOM, so names stay readable; a tree still too
  // wide then wraps onto more lines (.ftree-print-wrap). The
  // paper's width is the narrower of A4 and Letter less the print margins,
  // in CSS pixels.
  var PRINT_WIDTH_PX = 680;
  var MIN_ZOOM = 0.8;

  function contentWidth(el) {
    var lo = Infinity, hi = -Infinity;
    el.querySelectorAll('.ftree-node, .ftree-mline, .ftree-caption').forEach(function (n) {
      var r = n.getBoundingClientRect();
      if (!r.width) return;
      lo = Math.min(lo, r.left);
      hi = Math.max(hi, r.right);
    });
    return hi > lo ? hi - lo : 0;
  }

  // "Print this page" (person page): shown only here, where it can work.
  document.querySelectorAll('[data-fha-print]').forEach(function (b) {
    var row = b.closest('[hidden]');
    if (row) row.hidden = false;
    // A chart that has not arrived yet (a slow line, a click right after
    // the page shows) is fetched first, so the paper gets the map, not its
    // list. A second press while waiting does nothing more, and after
    // WAIT_MS the page prints what it has: a file that never arrives does
    // not leave the button waiting.
    var WAIT_MS = 8000;
    var label = b.innerHTML;
    var waiting = false;
    b.addEventListener('click', function () {
      if (waiting) return;
      if (!window.fhaWhenChartsLoaded || window.FHA_LAZY_LOADED) { window.print(); return; }
      waiting = true;
      b.textContent = 'Getting the map and charts ready to print…';
      var timer = null;
      function go() {
        if (!waiting) return;
        waiting = false;
        if (timer !== null) window.clearTimeout(timer);
        b.innerHTML = label;
        window.print();
      }
      timer = window.setTimeout(go, WAIT_MS);
      window.fhaWhenChartsLoaded(go);
    });
  });

  // The foot of a printed sheet (.print-foot) keeps with the page's last
  // lines only from inside the same block, so while printing it moves into
  // the last block of the page and back afterwards.
  var foot = document.querySelector('main > .print-foot');
  var footMoved = false;

  function restore() {
    if (footMoved) {
      foot.parentNode.removeChild(foot);
      document.querySelector('main').appendChild(foot);
      footMoved = false;
    }
    opened.forEach(function (d) { d.open = false; });
    opened = [];
    fitted.forEach(function (s) {
      s.style.zoom = '';
      s.classList.remove('ftree-print-compact', 'ftree-print-wrap');
    });
    fitted = [];
    document.querySelectorAll('svg[data-fha-viewbox-screen]').forEach(function (s) {
      s.setAttribute('viewBox', s.getAttribute('data-fha-viewbox-screen'));
      s.removeAttribute('data-fha-viewbox-screen');
    });
  }

  window.addEventListener('beforeprint', function () {
    // A second beforeprint with no afterprint between (a print dialog
    // opened twice) starts from the screen's state, not the printed one.
    restore();
    var last = foot && foot.previousElementSibling;
    while (last && /^(SCRIPT|TEMPLATE|STYLE)$/.test(last.tagName)) last = last.previousElementSibling;
    if (last && /^(ARTICLE|SECTION|DIV)$/.test(last.tagName)) {
      last.appendChild(foot);
      footMoved = true;
    }
    document.querySelectorAll('details:not([open])').forEach(function (d) {
      if (d.closest('.fha-tree-explorer')) return;
      d.open = true;
      opened.push(d);
    });
    document.querySelectorAll('.ftree-scroll').forEach(function (s) {
      var w = contentWidth(s);
      if (w > PRINT_WIDTH_PX) {
        // Narrower boxes first; only then shrink, and wrap past the floor.
        s.classList.add('ftree-print-compact');
        w = contentWidth(s);
        var z = Math.min(1, PRINT_WIDTH_PX / w);
        s.style.zoom = Math.max(z, MIN_ZOOM).toFixed(3);
        if (z < MIN_ZOOM) s.classList.add('ftree-print-wrap');
        fitted.push(s);
      }
    });
    document.querySelectorAll('svg[data-fha-viewbox]').forEach(function (s) {
      s.setAttribute('data-fha-viewbox-screen', s.getAttribute('viewBox') || '');
      s.setAttribute('viewBox', s.getAttribute('data-fha-viewbox'));
    });
  });

  window.addEventListener('afterprint', restore);
})();
