/* fha-calendar.js: the family calendar for any month of any year, narrowed
 * to one person's ancestors or to a name, and one month on paper (TOOLING 12,
 * "The calendar pages").
 *
 * The year's page (calendar.html) opens on today's month: with nothing after
 * its address it goes straight there. calendar.html#all is the page itself,
 * with a card a month and a box that finds a name in the whole year, in the
 * file the home page's "This week in the family" reads (data/calendar-data.js,
 * window.FHA_CALENDAR; its shape is told in vendor/fha-home.js). That file is
 * fetched the first time the reader goes to the box, never before.
 *
 * A month's page (calendar/06.html) arrives with the build's year drawn. This
 * redraws its grid for the year asked (?y=1990), else today's year, from the
 * lines of the day-by-day list below it: the events are the same every year,
 * only the weekdays and which birthdays are within reach of the squares move.
 * "Ancestors of" (?of=P-...) leaves only the events of that person and those
 * they descend from, in the grid, the list and on paper; the parents come from
 * data/calendar-family.js (window.FHA_FAMILY), fetched only when asked. The
 * box, the kinds and the years choose which lines of the list show. A day's
 * newspaper articles (the closed fold at its end) are not events: no choice
 * looks in them or counts them. The fold stays with its day while the day has
 * an event that matches. A click on a day's square goes to that day in the
 * list. Before printing, the grid's type is set as large as one sheet lying on
 * its side allows. Nothing is kept for the next visit: the year and the person
 * are in the address.
 *
 * Without it both pages show everything, with no controls. Names are read as
 * every box on the site reads them (vendor/fha-fold.js). Also loadable from
 * node (module.exports). */
(function (root) {
  'use strict';

  var MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
                'August', 'September', 'October', 'November', 'December'];
  var WORDS = { birth: 'Born', baptism: 'Baptised', marriage: 'Married',
                death: 'Died', burial: 'Buried', immigration: 'Arrived' };
  var BOX_TYPES = { birth: true, marriage: true };    // _lib.WALL_BOX_TYPES
  var BOX_LINES = 4;                                  // _lib.WALL_BOX_LINES
  var STEP = 50;          // results of the year's search shown at a time
  var NAMES = 10;         // people offered under "Ancestors of"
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

  /* The date of a year below 100 too, which `new Date` reads as 19xx. */
  function dateOf(year, month0, day) {
    var d = new Date(2000, 0, 1);
    d.setFullYear(year, month0, day);
    return d;
  }

  /* Where a month's days stand: the weekday of the 1st (0 is Sunday) and how
   * many days it has. */
  function monthShape(year, month) {
    return { lead: dateOf(year, month - 1, 1).getDay(), days: dateOf(year, month, 0).getDate() };
  }

  /* The place in the calendar of an event on `md` ("06-14"). A month's list
   * has 29 February in every year. */
  function dayHref(md) {
    var parts = String(md).split('-');
    return 'calendar/' + parts[0] + '.html#d-' + Number(parts[1]);
  }

  /* The lines of one day that its square shows, as _lib.wall_box_events:
   * births and marriages from `boxYears` before `year` up to it (0: no
   * limit), newest first, four at most. */
  function boxRows(rows, year, boxYears) {
    return rows.filter(function (r) {
      return BOX_TYPES[r.kind] && r.year <= year && (!boxYears || r.year >= year - boxYears);
    }).sort(function (a, b) { return b.year - a.year; }).slice(0, BOX_LINES);
  }

  /* `id` and everyone they descend from, as {id: true}. `people` is
   * {id: [name, years, [parent ids]]}; a loop in the tree is walked once. */
  function ancestorsOf(people, id) {
    var found = {}, queue = [id];
    found[id] = true;
    for (var i = 0; i < queue.length; i++) {
      var entry = people[queue[i]];
      ((entry && entry[2]) || []).forEach(function (parent) {
        if (!found[parent]) { found[parent] = true; queue.push(parent); }
      });
    }
    return found;
  }

  /* What follows a month's address: "?y=1990&of=P-...", or nothing for
   * today's year and everyone. */
  function query(year, thisYear, of) {
    var out = [];
    if (year !== thisYear) out.push('y=' + year);
    if (of) out.push('of=' + encodeURIComponent(of));
    return out.length ? '?' + out.join('&') : '';
  }

  function asked(search) {
    var y = /[?&]y=(\d{1,4})(?:&|$)/.exec(search), of = /[?&]of=([^&]+)/.exec(search);
    var id = '';
    try { id = of ? decodeURIComponent(of[1]) : ''; } catch (e) { id = ''; }
    return { year: y && Number(y[1]) ? Number(y[1]) : 0, of: id };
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
  function findInYear(data, typed) {
    var words = String(typed).split(/\s+/).filter(function (w) { return folding().fold(w); });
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
      return { names: names, key: who.map(function (i) { return known[i].key; }).join(' and '), year: e[2], md: e[0], href: dayHref(e[0]),
               when: (WORDS[e[1]] || '') + ' ' + Number(md[1]) + ' ' + MONTHS[Number(md[0]) - 1] + ' ' + e[2] };
    }).sort(function (a, b) {
      return (a.key < b.key ? -1 : a.key > b.key ? 1 : 0) || a.year - b.year ||
        (a.md < b.md ? -1 : a.md > b.md ? 1 : 0);
    });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { namesOf: namesOf, passes: passes, kindCounts: kindCounts, countWords: countWords,
                       chosenWords: chosenWords, dayHref: dayHref, findInYear: findInYear, monthShape: monthShape,
                       boxRows: boxRows, ancestorsOf: ancestorsOf, query: query, asked: asked };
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
      found = q && data ? findInYear(data, q) : [];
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

  /* The people to choose from, fetched once. `then` hears null when the file
   * did not arrive. */
  var familyWaiting = null;
  function withFamily(then) {
    if (root.FHA_FAMILY) return then(root.FHA_FAMILY.people);
    if (familyWaiting) { familyWaiting.push(then); return; }
    familyWaiting = [then];
    var s = document.createElement('script');
    s.src = '../data/calendar-family.js';
    function done() {
      var waiting = familyWaiting;
      familyWaiting = null;
      if (!root.FHA_FAMILY) s.remove();
      waiting.forEach(function (fn) { fn(root.FHA_FAMILY ? root.FHA_FAMILY.people : null); });
    }
    s.onload = s.onerror = done;
    document.body.appendChild(s);
  }

  function month(page) {
    var table = page.querySelector('.wall-month');
    var bar = page.querySelector('[data-fbar]');
    var box = bar && page.querySelector('[data-index-q]');
    var count = page.querySelector('[data-index-count]');
    var clear = page.querySelector('[data-index-clear]');
    var empty = page.querySelector('[data-index-empty]');
    var toggle = page.querySelector('[data-fbar-toggle]');
    var done = page.querySelector('[data-fbar-done]');
    var period = page.querySelector('[data-switch="period"]');
    var days = page.querySelectorAll('.wall-day');
    var groups = page.querySelectorAll('.wall-day, .wall-undated');
    var onPaper = page.querySelector('.wall-chosen');
    var whole = page.querySelector('[data-print-list]');
    var ofLine = page.querySelector('.wall-of');
    var monthNo = Number(page.getAttribute('data-month'));
    var boxYears = Number(page.getAttribute('data-box-years')) || 0;
    var thisYear = new Date().getFullYear();
    var from = asked(root.location.search);
    var year = from.year || thisYear;
    var of = '', tree = null;            // the person chosen, and their ancestors
    var since = 0;
    var ticked = false;                  // the reader has chosen what prints
    var state = { q: '', kind: '', period: '' };

    function rowOf(li) {
      var copy = li.cloneNode(true);
      return { el: li, names: namesOf(copy.textContent), kind: li.getAttribute('data-kind'),
               year: Number(li.getAttribute('data-year')), html: li.innerHTML,
               people: String(li.getAttribute('data-p') || '').split(' ') };
    }
    var rows = Array.prototype.map.call(page.querySelectorAll('.wall-days li[data-kind]'), rowOf);
    var byDay = {};
    each(days, function (section) {
      var n = Number(section.id.slice(2));
      var fold = section.querySelector('.wall-news');
      byDay[n] = { section: section, fold: fold,
                   rows: rows.filter(function (r) { return section.contains(r.el); }) };
    });

    function inTree(row) { return !tree || row.people.some(function (id) { return tree[id]; }); }

    function press(key, value) {
      each(page.querySelectorAll('[data-filter="' + key + '"] [data-value], [data-switch="' + key + '"] [data-value]'),
        function (b) { b.setAttribute('aria-pressed', b.getAttribute('data-value') === value ? 'true' : 'false'); });
    }

    // - the grid -

    function el(tag, cls, text) {
      var n = document.createElement(tag);
      if (cls) n.className = cls;
      if (text != null) n.textContent = text;
      return n;
    }

    function newsMark(day, folds) {
      var words = folds.map(function (f) { return f.fold.querySelector('summary span').textContent; }).join(', ');
      var a = el('a', 'wall-news-mark');
      a.setAttribute('href', '#d-' + folds[0].n);
      a.setAttribute('aria-label', words);
      a.setAttribute('title', words);
      var tag = folds[0].fold.querySelector('.wall-news-tag');
      if (tag) a.appendChild(tag.cloneNode(true)); else a.textContent = 'news';
      return a;
    }

    /* One square: the 28th of a February with no 29th holds both days. */
    function square(day) {
      var held = [day];
      if (monthNo === 2 && day === 28 && !isLeap(year)) held.push(29);
      var lines = [], folds = [], opens = 0;
      held.forEach(function (n) {
        var d = byDay[n];
        if (!d || d.section.hidden) return;
        if (!opens) opens = n;
        if (d.fold) folds.push({ n: n, fold: d.fold });
        d.rows.forEach(function (r) {
          if (inTree(r)) lines.push({ kind: r.kind, year: r.year, html: r.html, moved: n !== day });
        });
      });
      var td = el('td');
      var number = el(opens ? 'a' : 'span', 'day-num', day);
      if (opens) {
        number.setAttribute('href', '#d-' + opens);
        number.setAttribute('aria-label', day + ' ' + MONTHS[monthNo - 1] + ', everything on this day');
        td.setAttribute('data-day', 'd-' + opens);
      }
      td.appendChild(number);
      if (folds.length) td.appendChild(newsMark(day, folds));
      boxRows(lines, year, boxYears).forEach(function (r) {
        var line = el('span', 'wall-line');
        line.innerHTML = r.html;         // the list's own line, as the build wrote it
        if (r.moved) line.innerHTML = line.innerHTML.replace(/ \((\d{4})\)(?=[^<>]*$)/, ' (29 February) ($1)');
        td.appendChild(line);
      });
      return td;
    }

    function draw() {
      if (!table) return;
      var shape = monthShape(year, monthNo);
      var body = el('tbody');
      var tr = null;
      var cells = Math.ceil((shape.lead + shape.days) / 7) * 7;
      for (var i = 0; i < cells; i++) {
        if (i % 7 === 0) tr = body.appendChild(el('tr'));
        var day = i - shape.lead + 1;
        tr.appendChild(day >= 1 && day <= shape.days ? square(day) : el('td'));
      }
      table.replaceChild(body, table.tBodies[0]);

      var lines = !!body.querySelector('.wall-line');
      var marks = page.querySelector('.wall-legend > .wall-legend-marks');
      if (marks) {
        marks.hidden = !lines;
        marks.querySelector('.wall-since').textContent =
          boxYears && boxYears < year ? ', since ' + (year - boxYears) : '';
      }
      // No square has a line: paper would have an empty grid, so the list prints too.
      var bare = !lines && rows.some(inTree);
      page.classList.toggle('is-bare', bare);
      if (whole && !ticked) {
        whole.checked = bare;
        page.classList.toggle('prints-list', bare);
      }
    }

    // - the list -

    function apply() {
      var pool = rows.filter(inTree);
      // "Last 150 years" and "Before that" only where both have events.
      since = boxYears ? year - boxYears : 0;
      var split = !!since && pool.some(function (r) { return r.year >= since; }) &&
        pool.some(function (r) { return r.year < since; });
      if (period) period.hidden = !split;
      if (!split) state.period = '';

      var chosen = isChosen(state);
      var shown = 0;
      rows.forEach(function (row) {
        var on = inTree(row) && passes(row, state, since);
        row.el.hidden = !on;
        if (on) shown++;
      });
      each(groups, function (g) {
        g.hidden = (chosen || !!tree) && !g.querySelector('li[data-kind]:not([hidden])');
      });
      // The squares follow the person chosen, not the list's other choices.
      each(days, function (section) { section.setAttribute('data-out', section.hidden ? '1' : ''); });
      if (chosen) each(days, function (section) {
        section.hidden = !!tree && !byDay[Number(section.id.slice(2))].rows.some(inTree);
      });
      draw();
      if (chosen) each(days, function (section) { section.hidden = section.getAttribute('data-out') === '1'; });

      if (ofLine) {
        var n = pool.length;
        ofLine.hidden = !of;
        ofLine.textContent = !of ? '' : 'Only ' + ofLine.getAttribute('data-name') + ' and their ancestors: ' +
          (n ? countWords(n, n, false) : 'nothing') + ' in ' + MONTHS[monthNo - 1] + '.';
      }
      if (!bar) return;
      count.textContent = countWords(shown, pool.length, chosen);
      clear.hidden = !chosen;
      empty.hidden = !!shown || !pool.length;
      // Some lines alone would look like the whole month once on paper.
      var kindOn = page.querySelector('[data-filter="kind"] [data-value="' + state.kind + '"]');
      if (onPaper) onPaper.textContent = !chosen ? '' : countWords(shown, pool.length, true) + ': ' +
        chosenWords(state, kindOn ? kindOn.getAttribute('data-label') : '', since) + '.';
      press('kind', state.kind);
      press('period', state.period);
      var counts = kindCounts(pool, state, since);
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

    // - the year, and the ways to other months -

    function address() {
      var title = MONTHS[monthNo - 1] + ' ' + year;
      each(page.querySelectorAll('[data-year-word]'), function (n) { n.textContent = year; });
      document.title = document.title.replace(/^\S+ \d+,/, title + ',');
      each(page.querySelectorAll('.wall-nav a[href]'), function (a) {
        var path = a.getAttribute('data-path') || a.getAttribute('href');
        a.setAttribute('data-path', path);
        var step = a.getAttribute('rel');
        var y = year + (step === 'prev' && monthNo === 1 ? -1 : step === 'next' && monthNo === 12 ? 1 : 0);
        var hash = path.indexOf('#') < 0 ? '' : path.slice(path.indexOf('#'));
        a.setAttribute('href', path.split('#')[0] + query(y, thisYear, of) + hash);
      });
      var now = page.querySelector('[data-today]');
      if (now) {
        var m = new Date().getMonth() + 1;
        now.setAttribute('href', (m < 10 ? '0' : '') + m + '.html' + query(thisYear, thisYear, of));
      }
      try {
        root.history.replaceState(null, '', root.location.pathname + query(year, thisYear, of) + root.location.hash);
      } catch (e) { /* the links still carry both */ }
    }

    function showYear(y) {
      if (!(y >= 1 && y <= 9999)) return;
      year = Math.floor(y);
      if (yearBox) yearBox.value = year;
      apply();
      address();
    }

    var yearBox = page.querySelector('[data-year-box]');
    var pick = page.querySelector('.wall-pick');
    if (yearBox) {
      yearBox.value = year;
      yearBox.addEventListener('change', function () { showYear(Number(yearBox.value)); });
      each(page.querySelectorAll('[data-year-step]'), function (b) {
        b.addEventListener('click', function () { showYear(year + Number(b.getAttribute('data-year-step'))); });
      });
    }

    // - ancestors of -

    function choose(id, people) {
      of = id && people && people[id] ? id : '';
      tree = of ? ancestorsOf(people, of) : null;
      if (ofLine) ofLine.setAttribute('data-name', of ? people[of][0] : '');
      apply();
      address();
    }

    if (pick) {
      var who = pick.querySelector('input');
      var offered = pick.querySelector('ul');
      var everyone = pick.querySelector('[data-everyone]');
      var said = pick.querySelector('[data-pick-said]');
      var known = null;

      var offer = function () {
        var typed = who.value.trim();
        offered.textContent = '';
        said.textContent = '';
        if (!typed) { offered.hidden = true; return; }
        said.textContent = 'Getting the list\u2026';
        withFamily(function (people) {
          if (who.value.trim() !== typed) return;
          offered.textContent = '';
          if (!people) { said.textContent = 'The list of names did not arrive. Type again to try once more.'; return; }
          if (!known) {
            known = Object.keys(people).filter(function (id) { return people[id][0]; }).sort(function (a, b) {
              return people[a][0] < people[b][0] ? -1 : people[a][0] > people[b][0] ? 1 : 0;
            }).map(function (id) { return { id: id, read: folding().read(people[id][0]) }; });
          }
          var words = typed.split(/\s+/).filter(function (w) { return folding().fold(w); });
          var hits = words.length ? known.filter(function (p) {
            return words.every(function (w) { return folding().startsAny(p.read, w); });
          }) : [];
          hits.slice(0, NAMES).forEach(function (p) {
            var b = el('button', 'pill', people[p.id][0] + (people[p.id][1] ? ' (' + people[p.id][1] + ')' : ''));
            b.type = 'button';
            b.addEventListener('click', function () {
              who.value = people[p.id][0];
              offered.hidden = true;
              said.textContent = '';
              everyone.hidden = false;
              choose(p.id, people);
              who.focus();
            });
            offered.appendChild(el('li')).appendChild(b);
          });
          offered.hidden = !hits.length;
          said.textContent = !hits.length ? 'No one by that name.'
            : hits.length > NAMES ? number(hits.length) + ' people. Type more of the name.' : '';
        });
      };
      var timer = null;
      who.value = '';
      who.addEventListener('input', function () {
        root.clearTimeout(timer);
        timer = root.setTimeout(offer, WAIT_MS);
      });
      who.addEventListener('keydown', function (ev) {
        var first = offered.querySelector('button');
        if (ev.key === 'Enter' && first) { ev.preventDefault(); first.click(); }
        if (ev.key === 'Escape') offered.hidden = true;
      });
      // The names float over the page, so they go when the keyboard leaves.
      pick.addEventListener('focusout', function (ev) {
        if (ev.relatedTarget && !pick.contains(ev.relatedTarget)) offered.hidden = true;
      });
      document.addEventListener('click', function (ev) {
        if (!pick.contains(ev.target)) offered.hidden = true;
      });
      everyone.addEventListener('click', function () {
        who.value = '';
        offered.hidden = true;
        said.textContent = '';
        everyone.hidden = true;
        choose('', null);
        who.focus();
      });
      if (from.of) withFamily(function (people) {
        if (!people || !people[from.of]) { address(); return; }
        who.value = people[from.of][0];
        everyone.hidden = false;
        choose(from.of, people);
      });
    }

    // - the filter bar -

    function wholeMonth() {
      state = { q: '', kind: '', period: '' };
      if (box) box.value = '';
      apply();
    }

    function openSheet(open) {
      bar.classList.toggle('is-open', open);
      if (toggle) toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    }

    // The bar stays at the top of the screen, so a day stops below it.
    function room() {
      var stays = root.getComputedStyle(bar).position === 'sticky' && !bar.classList.contains('is-open');
      page.style.setProperty('--wall-bar', (stays ? bar.offsetHeight + 8 : 0) + 'px');
    }

    if (box) {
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
      root.addEventListener('resize', room);
    }

    // - to a day -

    /* A day asked for (a square, an address that ends in #d-14) is always
     * there to go to: a day the choices left out brings back the whole month. */
    function uncover(id) {
      var day = /^d-\d+$/.test(id) && document.getElementById(id);
      if (!day || !day.hidden) return false;
      wholeMonth();
      return true;
    }
    if (table) table.addEventListener('click', function (ev) {
      var a = ev.target.closest('a');
      var td = ev.target.closest('td[data-day]');
      if (a) {
        // On the way down to the day, so it is back before it is gone to.
        var href = a.getAttribute('href');
        if (/^#d-/.test(href)) uncover(href.slice(1));
        return;
      }
      if (!td || String(root.getSelection())) return;
      var id = td.getAttribute('data-day');
      uncover(id);
      if (root.location.hash === '#' + id) document.getElementById(id).scrollIntoView();
      else root.location.hash = id;
    });
    root.addEventListener('hashchange', function () {
      var id = root.location.hash.slice(1);
      if (uncover(id)) document.getElementById(id).scrollIntoView();
    });

    if (whole) {
      whole.checked = whole.defaultChecked;       // a browser may put back the last visit's tick
      whole.addEventListener('change', function () {
        ticked = true;
        page.classList.toggle('prints-list', whole.checked);
      });
    }
    if (bar) bar.hidden = false;
    each(page.querySelectorAll('[data-scripted]'), function (n) { n.hidden = false; });
    apply();
    address();
    page.setAttribute('data-drawn', '');
    // The bar has just pushed the list down.
    var here = /^#d-\d+$/.test(root.location.hash) && document.getElementById(root.location.hash.slice(1));
    if (here) here.scrollIntoView();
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
  var SHEET_FULL = 6.3 * 96;   // the weeks are then drawn this tall, to use the sheet
  var OF_LINE = 0.25 * 96;     // "Only Ada and their ancestors", over the grid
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
    if (!grid) return;
    root.addEventListener('beforeprint', function () {
      footWithList();
      grid.classList.add('for-paper');
      var ofLine = page.querySelector('.wall-of');
      var taken = ofLine && !ofLine.hidden ? OF_LINE : 0;
      var bare = page.classList.contains('is-bare');    // no birthday or anniversary in any square
      (bare && whole && whole.checked ? BARE : SIZES).some(function (size) {
        grid.style.setProperty('--wall-pt', size[0] + 'pt');
        grid.style.setProperty('--wall-row', size[1] + 'in');
        grid.classList.toggle('no-faces', !size[2]);
        return grid.offsetHeight <= SHEET_ROOM - taken;
      });
      if (bare) return;                  // the list shares this sheet
      // The size is chosen; the weeks take what is left of the sheet.
      var row = parseFloat(grid.style.getPropertyValue('--wall-row'));
      for (var tall = row + 0.01; tall < 2; tall += 0.01) {
        grid.style.setProperty('--wall-row', tall.toFixed(2) + 'in');
        if (grid.offsetHeight > SHEET_FULL - taken) break;
        row = tall;
      }
      grid.style.setProperty('--wall-row', row.toFixed(2) + 'in');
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
      // The calendar opens on today's month; "#all" asks for this page.
      if (!root.location.hash) {
        var here = cards.querySelector('#m-' + (new Date().getMonth() + 1) + ' a');
        if (here) { root.location.replace(here.getAttribute('href') + root.location.search); return; }
      }
      var from = asked(root.location.search);
      if (root.location.search) each(cards.querySelectorAll('a'), function (a) {
        a.setAttribute('href', a.getAttribute('href') + query(from.year, new Date().getFullYear(), from.of)
          .replace('?y=0&', '?').replace('?y=0', ''));
      });
      thisMonth(cards, new Date());
      yearSearch(page);
    } else {
      month(page);
      // After vendor/fha-site.js, so its part of printing is done first.
      if (document.readyState === 'complete') paper(page);
      else document.addEventListener('DOMContentLoaded', function () { paper(page); });
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})(typeof window !== 'undefined' ? window : this);
