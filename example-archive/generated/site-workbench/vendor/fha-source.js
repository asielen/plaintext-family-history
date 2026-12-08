/* fha-source.js: the scan viewer, the transcription beside it and the
 * citation button on a source page.
 *
 * For a relative reading a record: the scan at the top zooms in and out
 * with two buttons or the + and - keys (0 puts it back), and a record of
 * several pages turns with "Previous page" and "Next page", the small
 * pictures under it, or the left and right arrow keys (zoomed in or not:
 * the zoom stays as the pages turn). On a wide screen, where the scan stays
 * in view beside the text, "See this page" beside a page heading turns the
 * scan to that page, and "Read alongside the text" (off until the reader
 * turns it on) turns the scan as the text is read and scrolls the text when
 * the scan is turned. On a narrow screen the scan sits above the text, so
 * "See this page" opens the page as it does without script and nothing
 * moves the reader. A record with a translation switches between the two,
 * the heading saying which is shown. A recording's transcription can
 * "Follow along": the passage being spoken is lit, and kept in view unless
 * the reader has just scrolled. "Copy the citation" puts the citation on
 * the clipboard. On a census page, opening a person's answers from the
 * household table unfolds them.
 *
 * Without this script the page is complete: the picture and each page link
 * to their full-size copies, a page heading links to its page, both texts
 * show one under the other, the zoom buttons stay hidden, and every
 * person's answers are on the page. No network, no storage, no library.
 * Also loadable from node (module.exports), so the build's tests can check
 * which page or passage is being read, when the page is wide enough to read
 * alongside, and when following along may scroll.
 */
(function () {
  var ZOOMS = [1, 1.5, 2, 3, 4];
  var WIDE_REM = 64;          // the width at which the scan stays beside the text
  var QUIET_MS = 6000;        // after the reader scrolls, following along leaves the page alone

  /* The last of `marks` (ascending numbers: heading tops, or the times in a
   * recording) at or before `at`; -1 when `at` comes before them all. */
  function lastAtOrBefore(marks, at) {
    var found = -1;
    for (var i = 0; i < marks.length; i++) {
      if (marks[i] <= at) found = i;
      else break;
    }
    return found;
  }

  /* Is the screen wide enough for the scan to stay beside the text
   * (styles.css pins it from 64rem)? */
  function sideBySide(widthPx, remPx) {
    return widthPx >= WIDE_REM * (remPx || 16);
  }

  /* May following along scroll to the passage being spoken? Only when the
   * reader has not scrolled for a while and the passage has left the screen. */
  function mayFollow(now, lastReaderMove, top, bottom, screenHeight) {
    if (now - lastReaderMove < QUIET_MS) return false;
    return top < 0 || bottom > screenHeight;
  }

  if (typeof module === 'object' && module.exports) {
    module.exports = { lastAtOrBefore: lastAtOrBefore, sideBySide: sideBySide,
                       mayFollow: mayFollow, ZOOMS: ZOOMS, QUIET_MS: QUIET_MS };
    return;
  }

  function wide() {
    var rem = parseFloat(window.getComputedStyle(document.documentElement).fontSize) || 16;
    return sideBySide(window.innerWidth, rem);
  }

  function viewer(fig) {
    var view = fig.querySelector('[data-scan-view]');
    var img = fig.querySelector('[data-scan-img]');
    var tools = fig.querySelector('[data-scan-tools]');
    var pages = Array.prototype.slice.call(fig.querySelectorAll('[data-scan-page]'));
    var fulls = fig.querySelectorAll('[data-scan-full]');
    var count = fig.querySelector('[data-scan-count]');
    var step = 0;
    var current = 0;
    var turned = [];   // who hears a turn the reader made in the viewer
    if (!view || !img) return null;
    if (tools) tools.hidden = false;

    function zoom(to) {
      step = Math.max(0, Math.min(ZOOMS.length - 1, to));
      img.style.width = (ZOOMS[step] * 100) + '%';
      img.style.maxWidth = step ? 'none' : '';
      view.classList.toggle('is-zoomed', step > 0);
    }

    /* Turn to page i; `byReader` when the reader turned it here (not the
     * text being read), so the text can follow. */
    function show(i, byReader) {
      if (!pages.length) return;
      var next = (i + pages.length) % pages.length;
      if (next === current && !byReader) return;
      current = next;
      var a = pages[current];
      img.src = a.getAttribute('data-src');
      img.alt = a.querySelector('img') ? a.querySelector('img').alt : img.alt;
      fulls.forEach(function (f) { f.href = a.href; });
      pages.forEach(function (p, n) {
        if (n === current) p.setAttribute('aria-current', 'true');
        else p.removeAttribute('aria-current');
      });
      if (count) count.textContent = 'Page ' + (current + 1) + ' of ' + pages.length;
      zoom(step);   // the zoom stays as the pages turn
      if (byReader) turned.forEach(function (f) { f(current); });
    }

    fig.querySelectorAll('[data-zoom]').forEach(function (b) {
      b.addEventListener('click', function () {
        zoom(step + (b.getAttribute('data-zoom') === 'in' ? 1 : -1));
      });
    });
    fig.querySelectorAll('[data-page-step]').forEach(function (b) {
      b.addEventListener('click', function () {
        show(current + Number(b.getAttribute('data-page-step')), true);
      });
    });
    pages.forEach(function (a, n) {
      a.addEventListener('click', function (e) { e.preventDefault(); show(n, true); });
    });
    view.addEventListener('keydown', function (e) {
      if (e.key === '+' || e.key === '=') { zoom(step + 1); e.preventDefault(); }
      else if (e.key === '-' || e.key === '_') { zoom(step - 1); e.preventDefault(); }
      else if (e.key === '0') { zoom(0); e.preventDefault(); }
      else if (e.key === 'ArrowRight' && pages.length > 1) { show(current + 1, true); e.preventDefault(); }
      else if (e.key === 'ArrowLeft' && pages.length > 1) { show(current - 1, true); e.preventDefault(); }
    });
    // Zoomed in, a click on the picture zooms; not zoomed, it opens the
    // full-size copy as the link says.
    view.querySelector('a').addEventListener('click', function (e) {
      if (step) { e.preventDefault(); }
    });
    return {
      show: show,
      onTurn: function (f) { turned.push(f); },
      el: fig
    };
  }

  /* The transcription beside the scan: its page links, the Transcription /
   * Translation switch and "Read alongside the text". */
  function sideText(section, scan) {
    var tools = section.querySelector('[data-text-tools]');
    var title = section.querySelector('[data-text-title]');
    var body = section.querySelector('[data-text-body="transcript"]');
    var translation = section.querySelector('[data-text="translation"]');
    var switches = Array.prototype.slice.call(section.querySelectorAll('[data-show-text]'));
    var onTextChange = [];
    if (tools && translation) {
      tools.hidden = false;
      translation.hidden = true;
      var head = translation.querySelector('[data-text-head]');
      if (head) head.hidden = true;   // the section's own heading says which
      switches.forEach(function (b) {
        b.addEventListener('click', function () {
          var which = b.getAttribute('data-show-text');
          switches.forEach(function (o) { o.setAttribute('aria-pressed', String(o === b)); });
          if (body) body.hidden = which !== 'transcript';
          translation.hidden = which !== 'translation';
          if (title) title.textContent = which === 'translation' ? 'Translation' : 'Transcription';
          onTextChange.forEach(function (f) { f(); });
        });
      });
    }

    if (!scan) return;
    var links = Array.prototype.slice.call(section.querySelectorAll('[data-scan-goto]'));
    // Wide: the scan is in view beside the text, so the link turns it.
    // Narrow: the link opens the page, as it does without script.
    links.forEach(function (a) {
      a.addEventListener('click', function (e) {
        if (!wide()) return;
        e.preventDefault();
        scan.show(Number(a.getAttribute('data-scan-goto')), false);
      });
    });

    var toggle = scan.el.querySelector('[data-alongside]');
    if (!toggle || !links.length) return;
    var on = false;
    var quietUntil = 0;   // a scroll we made is not the reader reading
    var heads = [];
    var shown = [];
    // Only the text on screen counts (the translation may be switched off).
    function measure() {
      shown = links.filter(function (a) { return a.offsetParent !== null; });
      heads.forEach(function (h) { h.classList.remove('is-reading'); });
      heads = shown.map(function (a) { return a.closest('.tr-page'); });
    }

    function reading(force) {
      if (!on || (!force && Date.now() < quietUntil)) return;
      var tops = heads.map(function (h) { return h.getBoundingClientRect().top; });
      var at = lastAtOrBefore(tops, window.innerHeight * 0.35);
      heads.forEach(function (h, n) { h.classList.toggle('is-reading', n === at); });
      // Above the first heading the reader is on the first page.
      scan.show(at >= 0 ? Number(shown[at].getAttribute('data-scan-goto')) : 0, false);
    }
    onTextChange.push(function () { measure(); reading(true); });
    var queued = false;
    window.addEventListener('scroll', function () {
      if (queued) return;
      queued = true;
      window.requestAnimationFrame(function () { queued = false; reading(); });
    }, { passive: true });

    scan.onTurn(function (page) {
      if (!on) return;
      for (var n = 0; n < shown.length; n++) {
        if (Number(shown[n].getAttribute('data-scan-goto')) === page) {
          quietUntil = Date.now() + 800;
          heads[n].scrollIntoView({ block: 'start', behavior: 'smooth' });
          heads.forEach(function (h, m) { h.classList.toggle('is-reading', m === n); });
          return;
        }
      }
    });

    function set(to) {
      on = to;
      toggle.setAttribute('aria-pressed', String(on));
      toggle.textContent = on ? 'Stop reading alongside' : 'Read alongside the text';
      measure();
      if (!on) heads.forEach(function (h) { h.classList.remove('is-reading'); });
      reading(true);
    }
    toggle.addEventListener('click', function () { set(!on); });
    // Offered only while the screen is wide enough to keep the scan in view.
    function fit() {
      toggle.hidden = !wide();
      if (toggle.hidden && on) set(false);
    }
    fit();
    window.addEventListener('resize', fit);
  }

  /* "Follow along" under a recording's transcription: off until turned on,
   * then the passage being spoken is lit, and scrolled into view when it
   * leaves the screen, unless the reader has just scrolled. */
  function follow(bar) {
    var play = bar.querySelector('[data-follow-play]');
    var player = document.getElementById(play.getAttribute('data-audio'));
    if (!player) return;
    bar.hidden = false;
    var box = bar.querySelector('[data-follow-toggle]');
    var times = Array.prototype.slice.call(
      document.querySelectorAll('.transcript a.tr-time[data-audio="' + player.id + '"]'));
    var marks = times.map(function (a) { return Number(a.getAttribute('data-t')); });
    var lit = null;
    var readerMoved = 0;
    ['wheel', 'touchmove', 'keydown'].forEach(function (type) {
      window.addEventListener(type, function () { readerMoved = Date.now(); }, { passive: true });
    });
    play.addEventListener('click', function () {
      if (player.paused) player.play(); else player.pause();
    });
    player.addEventListener('play', function () { play.textContent = 'Pause'; });
    player.addEventListener('pause', function () { play.textContent = 'Play'; });
    function light() {
      var at = box.checked ? lastAtOrBefore(marks, player.currentTime) : -1;
      var block = at >= 0 ? (times[at].closest('p, li, td') || times[at]) : null;
      if (block !== lit) {
        if (lit) lit.classList.remove('is-spoken');
        lit = block;
        if (lit) lit.classList.add('is-spoken');
      }
      if (!lit) return;
      var r = lit.getBoundingClientRect();
      var foot = bar.getBoundingClientRect().height;
      if (mayFollow(Date.now(), readerMoved, r.top, r.bottom, window.innerHeight - foot)) {
        lit.scrollIntoView({ block: 'center', behavior: 'smooth' });
      }
    }
    player.addEventListener('timeupdate', light);
    box.addEventListener('change', function () { readerMoved = 0; light(); });
  }

  function citation() {
    var box = document.querySelector('[data-cite-copy]');
    var text = document.querySelector('[data-cite-text]');
    if (!box || !text || !navigator.clipboard) return;
    box.hidden = false;
    var said = box.querySelector('.cite-copied');
    box.querySelector('button').addEventListener('click', function () {
      navigator.clipboard.writeText(text.textContent.trim()).then(function () {
        if (said) said.textContent = 'Copied.';
      }, function () {
        if (said) said.textContent = 'Select the citation and copy it.';
      });
    });
  }

  function answers() {
    function open(id) {
      var d = id && document.getElementById(id);
      if (d && d.tagName === 'DETAILS') d.open = true;
    }
    document.querySelectorAll('tr[data-answers]').forEach(function (tr) {
      tr.addEventListener('click', function (e) {
        if (e.target.closest('a') && !e.target.closest('.household-open')) return;
        var id = tr.getAttribute('data-answers');
        open(id);
        var d = document.getElementById(id);
        if (d) { e.preventDefault(); d.scrollIntoView({block: 'start'}); history.replaceState(null, '', '#' + id); }
      });
    });
    open(location.hash.slice(1));
    window.addEventListener('hashchange', function () { open(location.hash.slice(1)); });
  }

  function start() {
    var scans = [];
    document.querySelectorAll('[data-scan]').forEach(function (fig) { scans.push(viewer(fig)); });
    document.querySelectorAll('[data-source-text]').forEach(function (s) { sideText(s, scans[0] || null); });
    document.querySelectorAll('[data-follow]').forEach(follow);
    citation();
    answers();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
