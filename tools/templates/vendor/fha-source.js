/* fha-source.js: what a source page's reading does beside its scan, the
 * follow-along bar under a recording's words and the citation button.
 *
 * The scan itself is the shared viewer (vendor/fha-viewer.js: zoom, turn,
 * pages, the page kept in the address). Here, "Transcript" sits beside an
 * upright scan on a wide screen, scrolling inside its own box: turning a page
 * of the scan moves the words to that page's part, and reading down the words
 * turns the scan to the page being read. "See page 2" beside a page heading
 * turns the scan there; when the scan is wider than tall the words are under
 * it, and the link brings the scan back into view as well. On a phone it opens
 * the page as it does without script. A record with a translation switches between the two. A recording's
 * transcription can "Follow along": the passage being spoken is lit and kept
 * in view, until the reader scrolls it away; then it stays put until they
 * press Play, tick the box again or choose "Back to the words". "Copy the
 * citation" puts the citation on the clipboard. On a census page, opening a
 * person's answers from the household table unfolds them. "Print this page"
 * waits for the record's pictures, and asks first when there are many.
 *
 * Without this script the page is complete: the first page of the scan and a
 * strip of links to every page, the words in full with a link at each page
 * heading, both texts one under the other, and every person's answers on the
 * page. No network, no storage, no library. Also loadable from node
 * (module.exports), so the build's tests can check which page or passage is
 * being read, when the page is wide enough to read alongside, and when
 * following along scrolls.
 */
(function () {
  var ROOMY_REM = 48;          // from this width a page link turns the scan here (styles.css)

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

  /* Is the screen wide enough that a page link should turn the scan on this
   * page, rather than open the picture (a phone)? */
  function roomy(widthPx, remPx) {
    return widthPx >= ROOMY_REM * (remPx || 16);
  }

  /* Do the words start to the right of the scan (an upright scan on a wide
   * screen)? A wide scan, or the viewer at full width, has them under it. */
  function sideBySide(scanRight, wordsLeft) {
    return wordsLeft >= scanRight - 1;
  }

  /* Following along, as the passage being spoken changes or moves: `held`
   * once the reader has scrolled it off the screen (they are reading
   * elsewhere, so nothing pulls them back), `scroll` when the words have
   * simply moved on past the screen. */
  function nextFollow(held, readerScrolled, offScreen) {
    if (held || (offScreen && readerScrolled)) return { held: true, scroll: false };
    return { held: false, scroll: offScreen };
  }

  /* The page of the scan to show for the words at the reading line: `tops` are
   * the page headings' tops (ascending) and `pages` the scan page each opens
   * (0-based), `line` the reading line in the same units. Above the first
   * heading the reader is on the first page; null when there are no headings. */
  function pageToRead(tops, pages, line) {
    if (!tops.length) return null;
    var at = lastAtOrBefore(tops, line);
    return at >= 0 ? pages[at] : pages[0];
  }

  if (typeof module === 'object' && module.exports) {
    module.exports = { lastAtOrBefore: lastAtOrBefore, roomy: roomy, sideBySide: sideBySide,
                       nextFollow: nextFollow, pageToRead: pageToRead };
    return;
  }

  function wide() {
    var rem = parseFloat(window.getComputedStyle(document.documentElement).fontSize) || 16;
    return roomy(window.innerWidth, rem);
  }

  /* "Transcript" beside the scan: its page links, the Transcript /
   * Translation switch, and the words turning with the scan. */
  function reads(section, scan) {
    var tools = section.querySelector('[data-text-tools]');
    var body = section.querySelector('[data-text-body="transcript"]');
    var translation = section.querySelector('[data-text="translation"]');
    var switches = Array.prototype.slice.call(section.querySelectorAll('[data-show-text]'));
    var scroller = section.querySelector('[data-reads-scroll]');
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
    function beside() {
      return sideBySide(scan.root.getBoundingClientRect().right, section.getBoundingClientRect().left);
    }
    var links = Array.prototype.slice.call(section.querySelectorAll('[data-scan-goto]'));
    // Wide: the link turns the scan, and brings it into view when the words
    // are under it rather than beside it.
    // Narrow: the link opens the page, as it does without script.
    links.forEach(function (a) {
      a.addEventListener('click', function (e) {
        if (!wide()) return;
        e.preventDefault();
        scan.show(Number(a.getAttribute('data-scan-goto')) + 1);
        if (!beside() && scan.root.scrollIntoView) scan.root.scrollIntoView(true);
      });
    });
    if (!scroller || !links.length) return;

    var shown = [];
    var heads = [];
    var quietUntil = 0;   // a move we made is not the reader reading
    var quietEnds = 0;    // ...however slowly the machine glides it: never past here
    // Only the words on screen count (the translation may be switched off).
    function measure() {
      shown = links.filter(function (a) { return a.offsetParent !== null; });
      heads.forEach(function (h) { h.classList.remove('is-reading'); });
      heads = shown.map(function (a) { return a.closest('.tr-page'); });
    }
    function pages() { return shown.map(function (a) { return Number(a.getAttribute('data-scan-goto')); }); }
    function light(n) { heads.forEach(function (h, m) { h.classList.toggle('is-reading', m === n); }); }

    // The scan turned: the words move to that page's part.
    function toPage(page) {
      if (!beside()) return;
      var n = pages().indexOf(page);
      if (n < 0) return;
      light(n);
      var box = scroller.getBoundingClientRect();
      var top = heads[n].getBoundingClientRect().top - box.top + scroller.scrollTop;
      quietUntil = Date.now() + 600;
      quietEnds = Date.now() + 3000;
      var calm = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      if (scroller.scrollTo) scroller.scrollTo({ top: top, behavior: calm ? 'auto' : 'smooth' });
      else scroller.scrollTop = top;
    }
    scan.root.addEventListener('fha:viewer', function (ev) {
      if (!reading) toPage(ev.detail.index - 1);
    });

    // The words read: the scan turns to the page at the top of the box.
    var reading = false;
    scroller.addEventListener('scroll', function () {
      if (!beside()) return;
      var now = Date.now();
      if (now < quietUntil) {
        // Our own glide is still sending scroll events (a slow machine draws it
        // slowly): stay quiet until it stops, so it is never read as the reader.
        quietUntil = Math.max(quietUntil, Math.min(now + 200, quietEnds));
        return;
      }
      var box = scroller.getBoundingClientRect();
      var tops = heads.map(function (h) { return h.getBoundingClientRect().top - box.top; });
      var page = pageToRead(tops, pages(), box.height * 0.3);
      if (page === null) return;
      light(pages().indexOf(page));
      if (page + 1 !== scan.at()) {
        reading = true;
        scan.show(page + 1);
        reading = false;
      }
    }, { passive: true });

    onTextChange.push(function () { measure(); toPage(scan.at() - 1); });
    measure();
    toPage(scan.at() - 1);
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
      // As the owner typed it: the page's own words have curled marks.
      navigator.clipboard.writeText(text.getAttribute('data-cite-text')).then(function () {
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

  /* The viewer the scan sits in: its root and what it can do (api from
   * fha-viewer.js, started on the same page). */
  function scanViewer() {
    var root = document.querySelector('.source-record [data-viewer]');
    var api = root && window.FhaViewer ? window.FhaViewer.setup(root) : null;
    return api ? { root: root, show: api.show, at: api.at } : null;
  }

  /* A book fact's "See page 236": turn the scan to it and bring the scan
   * into view, which on a phone is well above the facts. Without script the
   * address alone says which page. */
  function factPages(scan) {
    if (!scan) return;
    document.querySelectorAll('a.claim-page[data-scan-goto]').forEach(function (a) {
      a.addEventListener('click', function (e) {
        e.preventDefault();
        scan.show(Number(a.getAttribute('data-scan-goto')) + 1);
        if (scan.root.scrollIntoView) scan.root.scrollIntoView(true);
      });
    });
  }

  /* "Print this page". Each picture of the record gets a sheet
   * (styles.css, "A record's pictures on paper"), and the pages she has not
   * turned to are not here yet, so the button fetches them and prints when
   * they have come. A picture that never comes does not keep her waiting:
   * once nothing has arrived for QUIET_MS the page prints as it is. The
   * browser's own Print cannot be made to wait; `beforeprint` below asks for
   * the pictures and puts the page in its paper order. */
  var QUIET_MS = 8000;

  function printing() {
    var root = document.documentElement;
    var button = document.querySelector('[data-print-record]');
    var choice = document.querySelector('[data-print-choice]');
    var waiting = false;

    function fetchPictures(wordsOnly) {
      return Array.prototype.filter.call(document.querySelectorAll('main img'), function (i) {
        if (i.closest('.ws-film') || (wordsOnly && i.closest('.source-record'))) return false;
        i.loading = 'eager';
        return !i.complete;
      });
    }

    function print(wordsOnly) {
      root.classList.toggle('print-words', wordsOnly);
      window.print();
      if (!wordsOnly) return;
      // "Words only" is for this one print. An iPad goes on drawing the
      // sheets after print() returns and may say `afterprint` too early, so
      // the choice is forgotten when she is back on the page instead.
      var back = ['keydown', 'pointerdown', 'pointermove'];
      function forget(e) {
        if (e.type === 'pointermove' && e.pointerType !== 'mouse') return;
        root.classList.remove('print-words');
        back.forEach(function (ev) { window.removeEventListener(ev, forget, true); });
      }
      back.forEach(function (ev) { window.addEventListener(ev, forget, true); });
    }

    function whenHere(wordsOnly) {
      var left = fetchPictures(wordsOnly);
      // Nothing to wait for: print inside the press itself, which is the
      // one time every browser lets a page open the print window.
      if (!left.length) { print(wordsOnly); return; }
      var label = button.innerHTML;
      var timer = null;
      waiting = true;
      button.textContent = 'Getting the pictures ready to print\u2026';
      function go() {
        if (!waiting) return;
        waiting = false;
        window.clearTimeout(timer);
        button.innerHTML = label;
        print(wordsOnly);
      }
      function quiet() {
        window.clearTimeout(timer);
        timer = window.setTimeout(go, QUIET_MS);
      }
      var count = left.length;
      function arrived() { if (--count) quiet(); else go(); }
      left.forEach(function (i) {
        i.addEventListener('load', arrived, { once: true });
        i.addEventListener('error', arrived, { once: true });
      });
      quiet();
    }

    if (button) button.addEventListener('click', function () {
      if (waiting) return;
      if (!choice) { whenHere(false); return; }
      choice.hidden = !choice.hidden;
      if (!choice.hidden) choice.querySelector('button').focus();
    });
    if (choice) choice.addEventListener('click', function (e) {
      var pick = e.target.closest('[data-print-what]');
      if (!pick || waiting) return;
      choice.hidden = true;
      button.focus();
      whenHere(pick.getAttribute('data-print-what') === 'words');
    });

    // With the pictures on sheets of their own, the words read on from the
    // citation and the facts drawn from them follow, as on a wide screen. In
    // the page the facts come first, for a phone.
    var facts = document.querySelector('.has-sheets .source-frame > .source-facts');
    var words = document.querySelector('.has-sheets .source-frame > .source-reads');
    function screenOrder() { if (facts && words) words.parentNode.insertBefore(facts, words); }
    window.addEventListener('beforeprint', function () {
      fetchPictures(root.classList.contains('print-words'));
      if (facts && words) words.parentNode.insertBefore(facts, words.nextSibling);
    });
    window.addEventListener('afterprint', screenOrder);
  }

  function start() {
    var scan = scanViewer();
    factPages(scan);
    printing();
    document.querySelectorAll('[data-source-text]').forEach(function (s) { reads(s, scan); });
    document.querySelectorAll('[data-follow]').forEach(follow);
    citation();
    answers();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
