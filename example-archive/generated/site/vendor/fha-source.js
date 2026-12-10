/* fha-source.js: the scan viewer, the transcription beside it and the
 * citation button on a source page.
 *
 * For a relative reading a record: the scan at the top zooms in and out
 * with two buttons or the + and - keys (0 puts it back), and a record of
 * several pages turns with "Previous page" and "Next page", the small
 * pictures under it, or the left and right arrow keys (zoomed in, the
 * arrows move across the page first and turn it at its edge; the zoom
 * stays as the pages turn). "Rotate" or the R key turns a sideways scan a
 * quarter turn at a time, inside its frame, and the turn stays as the
 * pages turn; only the page shows it turned, never the file. On a wide
 * screen, where the scan stays in view beside the text, "See this page"
 * beside a page heading turns the scan to that page, and "Read alongside
 * the text" (off until the reader turns it on) pins the scan at the side of
 * the screen, turns it as the text is read and scrolls the text when the
 * scan is turned. On a narrow screen the scan sits above the text, so
 * "See this page" opens the page as it does without script and nothing
 * moves the reader. A record with a translation switches between the two.
 * A recording's transcription can "Follow along": the passage being spoken
 * is lit and kept in view, until the reader scrolls it away; then it stays
 * put until they press Play, tick the box again or choose "Back to the
 * words". "Copy the citation" puts the citation on
 * the clipboard. On a census page, opening a person's answers from the
 * household table unfolds them.
 *
 * Without this script the page is complete: the picture and each page link
 * to their full-size copies, a page heading links to its page, both texts
 * show one under the other, the zoom and turn buttons stay hidden, and every
 * person's answers are on the page. No network, no storage, no library.
 * Also loadable from node (module.exports), so the build's tests can check
 * which page or passage is being read, when the page is wide enough to read
 * alongside, when an arrow key turns the page, and when following along
 * scrolls.
 */
(function () {
  var ZOOMS = [1, 1.5, 2, 3, 4];
  var WIDE_REM = 64;          // the width at which the scan stays beside the text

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

  /* Following along, as the passage being spoken changes or moves: `held`
   * once the reader has scrolled it off the screen (they are reading
   * elsewhere, so nothing pulls them back), `scroll` when the words have
   * simply moved on past the screen. */
  function nextFollow(held, readerScrolled, offScreen) {
    if (held || (offScreen && readerScrolled)) return { held: true, scroll: false };
    return { held: false, scroll: offScreen };
  }

  /* Does an arrow key (dir +1 right, -1 left) turn the page? Always when
   * not zoomed; zoomed, only once the picture is moved to that edge, so the
   * arrows first move across it. */
  function arrowTurns(zoomed, dir, scrollLeft, clientWidth, scrollWidth) {
    if (!zoomed) return true;
    return dir > 0 ? scrollLeft + clientWidth >= scrollWidth - 1 : scrollLeft <= 0;
  }

  /* Where a zoomed page opens when turned (dir +1 forward, -1 back): at its
   * left edge going forward, its right edge going back, so the next arrow
   * press moves across it instead of turning again. */
  function turnScroll(dir, scrollWidth, clientWidth) {
    return dir < 0 ? Math.max(0, scrollWidth - clientWidth) : 0;
  }

  /* "Rotate" turns the picture a quarter turn to the right each press, and
   * the fourth press brings it back upright. Turns are in degrees. */
  function nextTurn(turn) {
    return (turn + 90) % 360;
  }

  /* A picture turned on its side (a quarter or three quarters) changes
   * shape: a tall census page becomes wide. A CSS turn alone would leave the
   * layout at the old shape, so the picture would spill over the text beside
   * it. Instead the link around the picture becomes a frame of the turned
   * shape (`ratio`, width over height, so its height follows its width as
   * the zoom and the screen change), and the picture is drawn `imgWidth`
   * wide inside it (as a share of the frame's width: its own width before
   * turning is the frame's height), centred and turned. Null when the
   * picture keeps its shape (upright or upside down) or is not loaded yet. */
  function turnedFit(turn, naturalWidth, naturalHeight) {
    if (turn % 180 === 0 || !naturalWidth || !naturalHeight) return null;
    return { ratio: naturalHeight + ' / ' + naturalWidth,
             imgWidth: Number((naturalWidth / naturalHeight * 100).toFixed(4)) + '%' };
  }

  if (typeof module === 'object' && module.exports) {
    module.exports = { lastAtOrBefore: lastAtOrBefore, sideBySide: sideBySide,
                       nextFollow: nextFollow, arrowTurns: arrowTurns,
                       turnScroll: turnScroll, nextTurn: nextTurn,
                       turnedFit: turnedFit, ZOOMS: ZOOMS };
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
    var turn = 0;      // how far "Rotate" has turned the picture, in degrees
    var turned = [];   // who hears a turn the reader made in the viewer
    if (!view || !img) return null;
    var frame = img.parentNode;   // the link to the full-size copy
    if (tools) tools.hidden = false;

    /* Size the picture for the zoom step `to` and the reader's turn. On its
     * side the picture sits turned inside a frame of its turned shape
     * (turnedFit), so it fills the frame and never spills past it; the zoom
     * then widens the frame. Only the page changes: the file stays as it is. */
    function zoom(to) {
      step = Math.max(0, Math.min(ZOOMS.length - 1, to));
      var width = (ZOOMS[step] * 100) + '%';
      var fit = turnedFit(turn, img.naturalWidth, img.naturalHeight);
      view.classList.toggle('is-zoomed', step > 0);
      view.classList.toggle('is-sideways', !!fit);
      if (fit) {
        frame.style.width = width;
        frame.style.aspectRatio = fit.ratio;
        img.style.width = fit.imgWidth;
        img.style.maxWidth = 'none';
        img.style.transform = 'translate(-50%, -50%) rotate(' + turn + 'deg)';
      } else {
        frame.style.width = '';
        frame.style.aspectRatio = '';
        img.style.width = width;
        img.style.maxWidth = step ? 'none' : '';
        // Upside down keeps the shape, so a plain turn fits. A picture on
        // its side that has not loaded yet shows upright until it has.
        img.style.transform = turn === 180 ? 'rotate(180deg)' : '';
      }
    }

    function rotate() {
      turn = nextTurn(turn);
      zoom(step);
      view.scrollTop = 0;
      view.scrollLeft = 0;
    }
    // A new page keeps the turn; its shape is known once it has loaded.
    img.addEventListener('load', function () { if (turn) zoom(step); });

    /* Turn to page i; `byReader` when the reader turned it here (not the
     * text being read), so the text can follow; `dir` -1 when turning back
     * (the page opens at its far edge). */
    function show(i, byReader, dir) {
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
      zoom(step);   // the zoom and the turn stay as the pages turn
      view.scrollTop = 0;
      view.scrollLeft = turnScroll(dir || 1, view.scrollWidth, view.clientWidth);
      if (byReader) turned.forEach(function (f) { f(current); });
    }

    fig.querySelectorAll('[data-zoom]').forEach(function (b) {
      b.addEventListener('click', function () {
        zoom(step + (b.getAttribute('data-zoom') === 'in' ? 1 : -1));
      });
    });
    fig.querySelectorAll('[data-rotate]').forEach(function (b) {
      b.addEventListener('click', rotate);
    });
    fig.querySelectorAll('[data-page-step]').forEach(function (b) {
      b.addEventListener('click', function () {
        var by = Number(b.getAttribute('data-page-step'));
        show(current + by, true, by);
      });
    });
    pages.forEach(function (a, n) {
      a.addEventListener('click', function (e) { e.preventDefault(); show(n, true); });
    });
    view.addEventListener('keydown', function (e) {
      if (e.key === '+' || e.key === '=') { zoom(step + 1); e.preventDefault(); }
      else if (e.key === '-' || e.key === '_') { zoom(step - 1); e.preventDefault(); }
      else if (e.key === '0') { zoom(0); e.preventDefault(); }
      // R turns the picture; Ctrl+R and the like stay the browser's.
      else if ((e.key === 'r' || e.key === 'R') && !e.ctrlKey && !e.metaKey && !e.altKey) {
        rotate();
        e.preventDefault();
      }
      else if ((e.key === 'ArrowRight' || e.key === 'ArrowLeft') && pages.length > 1) {
        var dir = e.key === 'ArrowRight' ? 1 : -1;
        // Zoomed in, the frame scrolls across the page first.
        if (arrowTurns(step > 0, dir, view.scrollLeft, view.clientWidth, view.scrollWidth)) {
          show(current + dir, true, dir);
          e.preventDefault();
        }
      }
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
    var body = section.querySelector('[data-text-body="transcript"]');
    var translation = section.querySelector('[data-text="translation"]');
    var switches = Array.prototype.slice.call(section.querySelectorAll('[data-show-text]'));
    var onTextChange = [];
    if (tools && translation) {
      tools.hidden = false;
      translation.hidden = true;
      var head = translation.querySelector('[data-text-head]');
      if (head) head.hidden = true;   // the section's heading names both
      switches.forEach(function (b) {
        b.addEventListener('click', function () {
          var which = b.getAttribute('data-show-text');
          switches.forEach(function (o) { o.setAttribute('aria-pressed', String(o === b)); });
          if (body) body.hidden = which !== 'transcript';
          translation.hidden = which !== 'translation';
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
      // Pinned at the side of the screen while the text is read. Its column
      // keeps its height, so nothing under it jumps, and the text makes room.
      var column = scan.el.closest('.source-record');
      if (column) column.style.minHeight = on ? column.offsetHeight + 'px' : '';
      scan.el.classList.toggle('is-alongside', on);
      section.classList.toggle('is-beside-scan', on);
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
   * then the passage being spoken is lit and scrolled into view as the
   * words move on, until the reader scrolls it away. Then nothing moves
   * the page until they press Play, tick the box again or choose "Back to
   * the words" in the bar. */
  function follow(bar) {
    var play = bar.querySelector('[data-follow-play]');
    var player = document.getElementById(play.getAttribute('data-audio'));
    if (!player) return;
    bar.hidden = false;
    var box = bar.querySelector('[data-follow-toggle]');
    var back = bar.querySelector('[data-follow-back]');
    var times = Array.prototype.slice.call(
      document.querySelectorAll('.transcript a.tr-time[data-audio="' + player.id + '"]'));
    var marks = times.map(function (a) { return Number(a.getAttribute('data-t')); });
    var lit = null;
    var held = false;
    var readerScrolled = false;
    ['wheel', 'touchmove'].forEach(function (type) {
      window.addEventListener(type, function () { readerScrolled = true; }, { passive: true });
    });
    window.addEventListener('keydown', function (e) {
      if (/^(Arrow|Page|Home|End| )/.test(e.key)) readerScrolled = true;
    });
    function offScreen(el) {
      var r = el.getBoundingClientRect();
      return r.bottom < 0 || r.top > window.innerHeight - bar.getBoundingClientRect().height;
    }
    function resume() {
      held = false;
      readerScrolled = false;
      if (back) back.hidden = true;
    }
    function bringBack() {
      if (lit) lit.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }
    function light() {
      var at = box.checked ? lastAtOrBefore(marks, player.currentTime) : -1;
      var block = at >= 0 ? (times[at].closest('p, li, td') || times[at]) : null;
      if (block !== lit) {
        if (lit) lit.classList.remove('is-spoken');
        lit = block;
        if (lit) lit.classList.add('is-spoken');
      }
      if (!lit) { if (back) back.hidden = true; return; }
      var away = offScreen(lit);
      var next = nextFollow(held, readerScrolled, away);
      held = next.held;
      if (!away) readerScrolled = false;   // reading along: a scroll here was not a leaving
      if (back) back.hidden = !(held && away);
      if (next.scroll) { readerScrolled = false; bringBack(); }
    }
    play.addEventListener('click', function () {
      resume();
      if (player.paused) player.play(); else player.pause();
    });
    player.addEventListener('play', function () { play.textContent = 'Pause'; });
    player.addEventListener('pause', function () { play.textContent = 'Play'; });
    player.addEventListener('timeupdate', light);
    box.addEventListener('change', function () { resume(); light(); });
    if (back) back.addEventListener('click', function (e) {
      e.preventDefault();
      resume();
      bringBack();
    });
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
