/* fha-calendar.js: finding a name in the family calendar, and one month on
 * paper (TOOLING 12, "The calendar pages").
 *
 * The year's page (calendar.html): the card of the month it is today comes
 * first and says "This month". The box finds a name in the whole year, in
 * the file the home page's "This week in the family" reads
 * (data/calendar-data.js, window.FHA_CALENDAR; its shape is told in
 * vendor/fha-home.js). That file is fetched the first time the reader goes
 * to the box, never before. It holds the events dated to the day.
 *
 * A month's page (calendar/06.html): the box, the kinds and the years choose
 * which lines of the day-by-day list show. The rows are the <li>s already in
 * the page, each with its data-kind and data-year; nothing is fetched and
 * nothing is kept for the next visit. A day's newspaper articles (the closed
 * fold at its end) are not events: no choice looks in them or counts them. The
 * fold stays with its day while the day has an event that matches, and a day
 * with none, articles or not, is left out until the choices are off. A click on a day's square goes to that
 * day in the list. Before printing, the grid's type is set as large as one
 * sheet lying on its side allows.
 *
 * Without it both pages show everything, with no controls. Names are read as
 * every box on the site reads them (vendor/fha-fold.js). Text is set with
 * textContent, never as HTML. Also loadable from node (module.exports). */
(function (root) {
  'use strict';

  var MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
                'August', 'September', 'October', 'November', 'December'];
  var WORDS = { birth: 'Born', baptism: 'Baptised', marriage: 'Married',
                death: 'Died', burial: 'Buried', immigration: 'Arrived' };
  var STEP = 50;          // results of the year's search shown at a time
  var WAIT_MS = 120;      // after the last letter typed, as in fha-index.js

  function folding() {
    return typeof window !== 'undefined' && window.FhaFold ? window.FhaFold : require('./fha-fold.js');
  }

  function number(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }

  /* The names in a line of the list, "b. Ada Hartley (29 February) (1852)":
   * the short form before them and the brackets that hold a date after them
   * are not names, so typing "b" does not find every birth. Nor is the word
   * that joins a couple, so "and", on the way to Anderson, does not find
   * every wedding. */
  function namesOf(line) {
    return String(line).trim().replace(/^[a-z]+\.\s+/, '')
      .replace(/(?:\s*\((?:\d+|29 February)\))+\s*$/, '')
      .replace(/,\s+|\s+and\s+/g, ' ');
  }

  /* Does an event ({names, kind, year}) pass the choices ({q, kind, period})?
   * `since` is the first year of "Last 150 years". `but` names a choice to
   * leave out, so a kind's own button can count what it would show. */
  function passes(row, state, since, but) {
    if (state.kind && but !== 'kind' && row.kind !== state.kind) return false;
    if (state.period === 'near' && row.year < since) return false;
    if (state.period === 'before' && row.year >= since) return false;
    if (!state.q) return true;
    if (!row.read) row.read = folding().read(row.names);      // once for each line
    return folding().startsAny(row.read, state.q);
  }

  /* How many events each kind's button would show, '' being All. */
  function kindCounts(rows, state, since) {
    var counts = { '': 0 };
    rows.forEach(function (row) {
      if (!passes(row, state, since, 'kind')) return;
      counts['']++;
      counts[row.kind] = (counts[row.kind] || 0) + 1;
    });
    return counts;
  }

  function isChosen(state) { return !!(state.q || state.kind || state.period); }

  function countWords(shown, total, chosen) {
    return (chosen ? number(shown) + ' of ' : '') + number(total) + (total === 1 ? ' event' : ' events');
  }

  /* The choices in words, for the list on paper, which has no buttons to
   * show them: "names with “hartley”, marriages, before 1876". `kind` is the
   * words on the kind's button. */
  function chosenWords(state, kind, since) {
    var out = [];
    if (state.q) out.push('names with \u201c' + state.q + '\u201d');
    if (state.kind) out.push(kind.toLowerCase());
    if (state.period) out.push(state.period === 'near' ? since + ' and later' : 'before ' + since);
    return out.join(', ');
  }

  function isLeap(y) { return (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0; }

  /* The place in the calendar of an event on `md` ("06-14"). In a year with
   * no 29 February the calendar has that day's events on the 28th. */
  function dayHref(md, year) {
    var parts = String(md).split('-');
    var day = Number(parts[1]);
    if (md === '02-29' && !isLeap(year)) day = 28;
    return 'calendar/' + parts[0] + '.html#d-' + day;
  }

  /* The people of the year's file as the box reads them: [{key, read}]. Read
   * once and kept, since reading thousands of names again at every letter
   * typed holds up a slow computer. */
  var readFrom = null, readPeople = [];
  function peopleOf(data) {
    if (readFrom !== data) {
      readFrom = data;
      readPeople = (data.people || []).map(function (p) {
        return { key: folding().fold(p[0]), read: folding().read(p[0]) };
      });
    }
    return readPeople;
  }

  /* The events of the year's file whose names hold every word of `query`,
   * by name and then year: [{names, when, href}]. Each word is looked up once
   * for each person, not once for each event. */
  function findInYear(data, query, year) {
    var words = String(query).split(/\s+/).filter(function (w) { return folding().fold(w); });
    if (!words.length) return [];
    var people = data.people || [];
    var known = peopleOf(data);
    var hits = words.map(function (w) {
      return known.map(function (p) { return folding().startsAny(p.read, w); });
    });
    return (data.events || []).filter(function (e) {
      return hits.every(function (hit) { return e[3].some(function (i) { return hit[i]; }); });
    }).map(function (e) {
      var md = e[0].split('-');
      var who = e[3].filter(function (i) { return people[i] && people[i][0]; });
      var names = who.map(function (i) { return people[i][0]; }).join(' and ');
      return { names: names, key: who.map(function (i) { return known[i].key; }).join(' and '), year: e[2], md: e[0], href: dayHref(e[0], year),
               when: (WORDS[e[1]] || '') + ' ' + Number(md[1]) + ' ' + MONTHS[Number(md[0]) - 1] + ' ' + e[2] };
    }).sort(function (a, b) {
      return (a.key < b.key ? -1 : a.key > b.key ? 1 : 0) || a.year - b.year ||
        (a.md < b.md ? -1 : a.md > b.md ? 1 : 0);
    });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { namesOf: namesOf, passes: passes, kindCounts: kindCounts, countWords: countWords,
                       chosenWords: chosenWords, dayHref: dayHref, findInYear: findInYear };
  }
  if (typeof document === 'undefined') return;

  function each(list, fn) { Array.prototype.forEach.call(list, fn); }

  /* Runs `fn` a moment after the reader stops typing in `box`. */
  function onTyping(box, fn) {
    var timer = null;
    box.value = '';       // a browser may put back what was typed before a reload
    box.addEventListener('input', function () {
      root.clearTimeout(timer);
      timer = root.setTimeout(fn, WAIT_MS);
    });
  }

  // - the year's page -

  /* The card of today's month, first and named. */
  function thisMonth(list, today) {
    var card = list.querySelector('#m-' + (today.getMonth() + 1));
    var link = card && card.querySelector('a');
    if (!link) return;
    var label = document.createElement('em');
    label.className = 'wall-now';
    label.textContent = 'This month';
    link.insertBefore(label, link.firstChild);
    link.setAttribute('aria-current', 'date');
    list.insertBefore(card, list.firstElementChild);
  }

  function yearSearch(page) {
    var bar = page.querySelector('[data-fbar]');
    var box = page.querySelector('[data-index-q]');
    var list = page.querySelector('[data-index-list]');
    if (!bar || !box || !list) return;
    var count = page.querySelector('[data-index-count]');
    var clear = page.querySelector('[data-index-clear]');
    var empty = page.querySelector('[data-index-empty]');
    var more = page.querySelector('[data-index-more]');
    var year = Number(page.getAttribute('data-year'));
    var asked = false, failed = false, found = [];

    function fetchFile() {
      if (asked) return;
      asked = true;
      failed = false;
      var s = document.createElement('script');
      s.src = 'data/calendar-data.js';
      s.onload = function () {
        if (root.FHA_CALENDAR) peopleOf(root.FHA_CALENDAR);      // before the first letter waits for it
        search();
      };
      s.onerror = function () { asked = false; failed = true; s.remove(); search(); };
      document.body.appendChild(s);
    }

    function draw(upTo) {
      found.slice(list.children.length, upTo).forEach(function (e) {
        var li = document.createElement('li');
        var a = document.createElement('a');
        a.setAttribute('href', e.href);
        a.textContent = e.names;
        var when = document.createElement('span');
        when.textContent = e.when;
        li.appendChild(a);
        li.appendChild(document.createTextNode(' '));
        li.appendChild(when);
        list.appendChild(li);
      });
      if (more) more.hidden = list.children.length >= found.length;
    }

    function search() {
      var q = box.value.trim();
      var data = root.FHA_CALENDAR;
      found = q && data ? findInYear(data, q, year) : [];
      list.textContent = '';
      draw(STEP);
      list.hidden = !found.length;
      clear.hidden = !q;
      empty.hidden = !q || !data || !!found.length;
      count.textContent = !q ? '' : failed ? 'The list of names did not arrive. Type again to try once more; the months below still open.' : !data ? 'Getting the list…'
        : number(found.length) + (found.length === 1 ? ' event' : ' events') + ' dated to the day';
    }

    onTyping(box, function () { fetchFile(); search(); });
    box.addEventListener('focus', fetchFile);
    clear.addEventListener('click', function () { box.value = ''; search(); box.focus(); });
    if (more) more.addEventListener('click', function () {
      var at = list.children.length;
      draw(at + STEP);
      // The button may have gone, so the keyboard goes on at the first new row.
      if (more.hidden && list.children[at]) list.children[at].querySelector('a').focus();
    });
    bar.hidden = false;
    page.setAttribute('data-drawn', '');
  }

  // - a month's page -

  function monthList(page) {
    var bar = page.querySelector('[data-fbar]');
    var box = page.querySelector('[data-index-q]');
    if (!bar || !box) return;
    var count = page.querySelector('[data-index-count]');
    var clear = page.querySelector('[data-index-clear]');
    var empty = page.querySelector('[data-index-empty]');
    var toggle = page.querySelector('[data-fbar-toggle]');
    var done = page.querySelector('[data-fbar-done]');
    var since = Number(page.getAttribute('data-since')) || 0;
    var groups = page.querySelectorAll('.wall-day, .wall-undated');
    var onPaper = page.querySelector('.wall-chosen');
    var state = { q: '', kind: '', period: '' };
    var rows = Array.prototype.map.call(page.querySelectorAll('.wall-days li[data-kind]'), function (li) {
      return { el: li, names: namesOf(li.textContent), kind: li.getAttribute('data-kind'),
               year: Number(li.getAttribute('data-year')) };
    });

    function press(key, value) {
      each(page.querySelectorAll('[data-filter="' + key + '"] [data-value], [data-switch="' + key + '"] [data-value]'),
        function (b) { b.setAttribute('aria-pressed', b.getAttribute('data-value') === value ? 'true' : 'false'); });
    }

    function apply() {
      var shown = 0;
      rows.forEach(function (row) {
        var on = passes(row, state, since);
        row.el.hidden = !on;
        if (on) shown++;
      });
      var chosen = isChosen(state);
      each(groups, function (g) { g.hidden = chosen && !g.querySelector('li[data-kind]:not([hidden])'); });
      count.textContent = countWords(shown, rows.length, chosen);
      clear.hidden = !chosen;
      empty.hidden = !!shown;
      // Some lines alone would look like the whole month once on paper.
      var kindOn = page.querySelector('[data-filter="kind"] [data-value="' + state.kind + '"]');
      if (onPaper) onPaper.textContent = !chosen ? '' : countWords(shown, rows.length, true) + ': ' +
        chosenWords(state, kindOn ? kindOn.getAttribute('data-label') : '', since) + '.';
      press('kind', state.kind);
      press('period', state.period);
      var counts = kindCounts(rows, state, since);
      each(page.querySelectorAll('[data-filter="kind"] [data-value]'), function (b) {
        var kind = b.getAttribute('data-value');
        var n = b.querySelector('[data-count]');
        if (n) n.textContent = number(counts[kind] || 0);
        b.classList.toggle('is-empty', !counts[kind] && state.kind !== kind);
      });
      var set = (state.q ? 1 : 0) + (state.kind ? 1 : 0) + (state.period ? 1 : 0);
      each(page.querySelectorAll('[data-fbar-set]'), function (n) { n.textContent = set ? ' (' + set + ')' : ''; });
      if (done) done.textContent = 'Show ' + countWords(shown, shown, false);
      room();
    }

    function wholeMonth() {
      state = { q: '', kind: '', period: '' };
      box.value = '';
      apply();
    }

    function openSheet(open) {
      bar.classList.toggle('is-open', open);
      if (toggle) toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    }

    each(page.querySelectorAll('[data-filter], [data-switch]'), function (group) {
      var key = group.getAttribute('data-filter') || group.getAttribute('data-switch');
      group.addEventListener('click', function (ev) {
        var b = ev.target.closest('[data-value]');
        if (!b) return;
        state[key] = b.getAttribute('data-value');
        apply();
      });
    });
    onTyping(box, function () { state.q = box.value.trim(); apply(); });
    // The button goes as it is pressed: the keyboard goes back to the box.
    clear.addEventListener('click', function () { wholeMonth(); box.focus(); });
    if (toggle) toggle.addEventListener('click', function () { openSheet(!bar.classList.contains('is-open')); });
    if (done) done.addEventListener('click', function () {
      openSheet(false);
      if (toggle) toggle.focus();
      page.querySelector('.wall-days').scrollIntoView();
    });
    bar.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && bar.classList.contains('is-open')) { openSheet(false); toggle.focus(); }
    });

    /* A day asked for (a square, its "2 more on this day", an address that
     * ends in #d-14) is always there to go to: a day the choices left out
     * brings back the whole month. */
    function uncover(id) {
      var day = /^d-\d+$/.test(id) && document.getElementById(id);
      if (!day || !day.hidden) return false;
      wholeMonth();
      return true;
    }
    // On the way down to the square, so the day is back before it is gone to.
    page.addEventListener('click', function (ev) {
      var a = ev.target.closest('a');
      var td = ev.target.closest('td[data-day]');
      if (td && (!a || /^#d-/.test(a.getAttribute('href')))) uncover(td.getAttribute('data-day'));
    }, true);
    root.addEventListener('hashchange', function () {
      var id = root.location.hash.slice(1);
      if (uncover(id)) document.getElementById(id).scrollIntoView();
    });

    // The bar stays at the top of the screen, so a day stops below it.
    function room() {
      var stays = root.getComputedStyle(bar).position === 'sticky' && !bar.classList.contains('is-open');
      page.style.setProperty('--wall-bar', (stays ? bar.offsetHeight + 8 : 0) + 'px');
    }
    bar.hidden = false;
    apply();
    root.addEventListener('resize', room);
    page.setAttribute('data-drawn', '');
    // The bar has just pushed the list down.
    var here = /^#d-\d+$/.test(root.location.hash) && document.getElementById(root.location.hash.slice(1));
    if (here) here.scrollIntoView();
  }

  /* A click anywhere in a day's square goes to the day in the list. A name in
   * it is still a link to the person, and words being selected are left be. */
  function squares(page) {
    each(page.querySelectorAll('.wall-month td'), function (td) {
      var num = td.querySelector('.day-num');
      var id = num && 'd-' + num.textContent;
      if (!id || !document.getElementById(id)) return;
      td.setAttribute('data-day', id);
      td.addEventListener('click', function (ev) {
        if (ev.target.closest('a') || String(root.getSelection())) return;
        if (root.location.hash === '#' + id) document.getElementById(id).scrollIntoView();
        else root.location.hash = id;
      });
    });
  }

  /* One month on one sheet. The browser says when it is about to print; the
   * grid is laid out for a moment as wide as the paper (`.for-paper`) and
   * takes the first of these sizes at which it is no taller than the sheet
   * leaves it: [letters in points, a square's least height in inches, faces].
   * The type never goes under 6 points; a month too full even then runs on
   * to a second sheet between two weeks. */
  var SIZES = [[10, 1.12, true], [9, 0.92, true], [8, 0.8, true], [8, 0.6, false],
               [7.5, 0.5, false], [7, 0.4, false], [6.5, 0.3, false], [6, 0.2, false]];
  var SHEET_ROOM = 6.2 * 96;   // CSS pixels: what A4, the shorter sheet, leaves under the title
  var BARE = [[8, 0.28, false]];   // a grid of bare days, which shares its sheet with the list

  /* The line at the foot of the sheet. vendor/fha-site.js has just put it
   * after the list, where a list in columns that fills its sheet leaves it on
   * a sheet of its own; inside the columns it follows the last day. That
   * script puts it back on the page after printing. */
  function footWithList() {
    var foot = document.querySelector('.print-foot');
    var list = document.querySelector('.prints-list .wall-list');
    var after = document.querySelector('.wall-undated');
    if (foot && list && list.querySelector('.wall-day:not([hidden]):not(.wall-only-news)') && (!after || after.hidden)) list.appendChild(foot);
  }

  function paper(page) {
    var grid = page.querySelector('.wall-month');
    var whole = page.querySelector('[data-print-list]');
    var bare = page.classList.contains('is-bare');      // no birthday or anniversary in any square
    if (whole) {
      whole.checked = whole.defaultChecked;       // a browser may put back the last visit's tick
      whole.addEventListener('change', function () { page.classList.toggle('prints-list', whole.checked); });
    }
    if (!grid) return;
    root.addEventListener('beforeprint', function () {
      footWithList();
      grid.classList.add('for-paper');
      (bare && whole && whole.checked ? BARE : SIZES).some(function (size) {
        grid.style.setProperty('--wall-pt', size[0] + 'pt');
        grid.style.setProperty('--wall-row', size[1] + 'in');
        grid.classList.toggle('no-faces', !size[2]);
        return grid.offsetHeight <= SHEET_ROOM;
      });
    });
    root.addEventListener('afterprint', function () {
      grid.classList.remove('for-paper', 'no-faces');
      grid.removeAttribute('style');
    });
  }

  function start() {
    var cards = document.querySelector('.wall-year');
    var page = document.querySelector('.wall-calendar');
    if (!page) return;
    if (cards) {
      thisMonth(cards, new Date());
      yearSearch(page);
    } else {
      squares(page);
      monthList(page);
      // After vendor/fha-site.js, so its part of printing is done first.
      if (document.readyState === 'complete') paper(page);
      else document.addEventListener('DOMContentLoaded', function () { paper(page); });
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})(typeof window !== 'undefined' ? window : this);
