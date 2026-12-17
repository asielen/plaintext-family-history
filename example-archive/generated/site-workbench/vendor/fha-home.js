/* fha-home.js: the home page's three small helpers (TOOLING 12, "Home").
 * Loaded once the page's words are on the screen (vendor/fha-site.js).
 *
 * The featured newspaper article: the build writes every article that
 * qualifies into the page as JSON (#fha-featured-data) and shows the
 * oldest one, so the page is whole without this script and in print. This
 * script shows one picked at random each time the page opens, and "Show
 * another" picks a different one. Each article: {href, title, date, where,
 * opening, words, thumb, people}.
 *
 * "Are you family?": two name boxes that suggest people from the site's
 * search file (vendor/fha-search.js), and a button that opens the
 * How-related page with both chosen (related.html#a=...&b=...).
 *
 * "This week in the family": the build cannot know today, so it writes the
 * year's dated events once (data/calendar-data.js, window.FHA_CALENDAR:
 * {marks, people, events}; an event is [month-day "06-14", kind, year,
 * [who], where, [see]] with `who` pointing into `people`, each [name, page address or "",
 * 1 for the home person's direct line], `where` into `places`, `see` into `pages`) and this script lists the ones in
 * the week around today: three days before to seven days after, at most
 * eight, chosen today's first, then the direct line, then the nearest to
 * today, and shown by date. It also points the calendar link at this month.
 * Without it the section is its heading and the link.
 *
 * Plain script, no network beyond the site's own files. Text is set with
 * textContent, never as HTML. */
(function (root) {
  'use strict';

  /* A random index into a list of `n`, never `avoid` when there is another
   * to choose. `random` is Math.random, or a stand-in for tests. */
  function pick(n, avoid, random) {
    if (n < 1) return -1;
    if (n === 1) return 0;
    var r = random || Math.random;
    var i = Math.floor(r() * n);
    if (i >= n) i = n - 1;
    if (i === avoid) i = (i + 1) % n;
    return i;
  }

  function words(n) {
    return Number(n).toLocaleString('en-US') + (n === 1 ? ' word' : ' words');
  }

  /* The person id in a search-file link ("persons/p-de957bcda1.html"). */
  function idOf(href) {
    var m = /([a-z]-[0-9a-z]+)\.html$/i.exec(String(href || ''));
    return m ? m[1].toLowerCase() : '';
  }

  /* The How-related page's address for two people. */
  function relatedHref(a, b) {
    return 'related.html#a=' + encodeURIComponent(a) + '&b=' + encodeURIComponent(b);
  }

  function show(box, a) {
    function set(name, text) {
      var el = box.querySelector('[data-f="' + name + '"]');
      if (el) el.textContent = text;
      return el;
    }
    set('where', a.where ? ' · ' + a.where : '');
    set('date', a.date ? ' · ' + a.date : '');
    var title = set('title', a.title);
    if (title) title.setAttribute('href', a.href);
    set('opening', a.opening);
    set('words', words(a.words));
    var unchecked = box.querySelector('[data-f="unchecked"]');
    if (unchecked) {
      unchecked.hidden = !a.unchecked;
      if (a.unchecked_line) unchecked.textContent = a.unchecked_line;
    }
    var people = set('people', a.people || '');
    if (people) people.hidden = !a.people;
    ['read', 'pic'].forEach(function (name) {
      var link = box.querySelector('[data-f="' + name + '"]');
      if (link) link.setAttribute('href', a.href);
    });
    var img = box.querySelector('[data-f="thumb"]');
    if (img && a.thumb) img.setAttribute('src', a.thumb);
  }

  function featured() {
    var box = document.querySelector('[data-featured]');
    var data = document.getElementById('fha-featured-data');
    if (!box || !data) return;
    var list;
    try { list = JSON.parse(data.textContent); } catch (e) { return; }
    if (!list || !list.length) return;
    var current = pick(list.length, -1);
    show(box, list[current]);
    var another = box.querySelector('[data-featured-another]');
    if (!another || list.length < 2) return;
    another.hidden = false;
    another.addEventListener('click', function () {
      current = pick(list.length, current);
      show(box, list[current]);
    });
  }

  // The quiet line under the pickers when they cannot help yet: a name
  // that matches no one, or the same person chosen twice.
  function familyNote(a, b, noneA, noneB) {
    if (noneA || noneB) return 'No one by that name';
    if (a && b && a === b) return 'Pick two different people';
    return '';
  }

  function family() {
    var box = document.querySelector('[data-family]');
    var search = root.FhaSearch;
    var go = box && box.querySelector('[data-family-go]');
    if (!box || !go) return;
    if (!search || !search.combobox) {
      // The search script is still on its way: try once more when the
      // page has finished loading.
      if (document.readyState !== 'complete') root.addEventListener('load', family);
      return;
    }
    var chosen = { a: '', b: '' };
    var none = { a: false, b: false };
    var note = box.querySelector('[data-family-note]');
    function update() {
      go.disabled = !(chosen.a && chosen.b && chosen.a !== chosen.b);
      if (note) note.textContent = familyNote(chosen.a, chosen.b, none.a, none.b);
    }
    ['a', 'b'].forEach(function (key) {
      var input = box.querySelector('[data-picker="' + key + '"]');
      if (!input) return;
      var ready = false;
      search.combobox(input, {
        focus: function (render) {
          search.load('.', ['search-data.js'], function () {
            ready = true;
            if (document.activeElement === input && input.value) render();
          });
        },
        options: function (query) {
          if (!ready) return [];
          var data = search.collect(root);
          var wasNone = none[key];
          none[key] = false;
          if (!data || !search.longEnough(query, data.fold)) {
            if (wasNone) update();
            return [];
          }
          var found = search.search(data, query).people;
          none[key] = !found.length;
          if (none[key] !== wasNone) update();
          return found.slice(0, 8).map(function (e) {
            return { text: e.name, detail: search.detailOf(e, 'people'), kind: 'people',
                     id: idOf(e.href) };
          });
        },
        choose: function (opt) {
          input.value = opt.text;
          chosen[key] = opt.id;
          update();
        }
      });
      input.addEventListener('input', function () { chosen[key] = ''; update(); });
    });
    go.addEventListener('click', function () {
      if (chosen.a && chosen.b) root.location.href = relatedHref(chosen.a, chosen.b);
    });
    box.hidden = false;
    var fallback = document.querySelector('[data-family-fallback]');
    if (fallback) fallback.hidden = true;
  }

  var MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
                'August', 'September', 'October', 'November', 'December'];
  var CALENDAR_WORDS = { birth: 'Born', baptism: 'Baptised', marriage: 'Married',
                         death: 'Died', burial: 'Buried', immigration: 'Arrived' };
  var DAYS_BEFORE = 3, DAYS_AFTER = 7, CALENDAR_MAX = 8;

  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function isLeap(y) { return (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0; }

  // "14 June 1850" for ["06-14", 1850].
  function calendarDate(md, year) {
    var parts = String(md).split('-');
    return Number(parts[1]) + ' ' + MONTHS[Number(parts[0]) - 1] + ' ' + year;
  }

  /* The events of `list` falling from three days before `today` (a Date) to
   * seven days after, in the order the section shows them: the direct line
   * first, then by date from the window's start (so a week across a month
   * end or New Year reads December before January), then the earlier year,
   * then by name; at most eight. A 29 February is placed on the 28th in a
   * year without one, as the calendar page does. */
  function isDirect(e, people) {
    return e[3].some(function (i) { return people[i] && people[i][2]; });
  }

  function firstName(e, people) {
    return e[3].length && people[e[3][0]] ? people[e[3][0]][0] : '';
  }

  function calendarWeek(data, today, max) {
    var people = data.people || [];
    var offsets = {};
    for (var i = -DAYS_BEFORE; i <= DAYS_AFTER; i++) {
      var d = new Date(today.getFullYear(), today.getMonth(), today.getDate() + i);
      var key = pad(d.getMonth() + 1) + '-' + pad(d.getDate());
      offsets[key] = i;
      if (key === '02-28' && !isLeap(d.getFullYear())) offsets['02-29'] = i;
    }
    var found = [];
    (data.events || []).forEach(function (e) {
      if (Object.prototype.hasOwnProperty.call(offsets, e[0])) {
        found.push({ event: e, offset: offsets[e[0]], today: offsets[e[0]] === 0,
                     direct: isDirect(e, people), name: firstName(e, people) });
      }
    });
    function byName(a, b) { return a.name < b.name ? -1 : a.name > b.name ? 1 : 0; }
    // Which rows make the cut: today's, then the direct line, then the
    // nearest to today (a day ahead before a day behind).
    found.sort(function (a, b) {
      return (b.today ? 1 : 0) - (a.today ? 1 : 0) || (b.direct ? 1 : 0) - (a.direct ? 1 : 0) ||
        Math.abs(a.offset) - Math.abs(b.offset) || b.offset - a.offset ||
        a.event[2] - b.event[2] || byName(a, b);
    });
    // How they read: in calendar order from the window's start.
    return found.slice(0, max || CALENDAR_MAX).sort(function (a, b) {
      return a.offset - b.offset || a.event[2] - b.event[2] || byName(a, b);
    }).map(function (f) { return { event: f.event, today: f.today }; });
  }

  function calendar() {
    var parsed = root.FHA_CALENDAR;
    var box = document.getElementById('cal-week');
    if (!parsed || !box) return;
    var now = new Date();
    var link = document.querySelector('.family-calendar [data-cal-link]');
    if (link) link.setAttribute('href', 'calendar.html#m-' + (now.getMonth() + 1));
    var shown = calendarWeek(parsed, now);
    var note = document.querySelector('.family-calendar [data-cal-empty]');
    if (!shown.length) {
      if (note) note.hidden = false;
      return;
    }
    var people = parsed.people || [];
    shown.forEach(function (row) {
      var e = row.event;
      var li = document.createElement('li');
      li.className = 'cal-' + e[1] + (row.today ? ' cal-today' : '');
      var mark = parsed.marks && parsed.marks[e[1]];
      if (mark) {
        var img = document.createElement('img');
        img.className = 'cal-mark';
        img.setAttribute('src', mark);
        img.setAttribute('alt', '');
        img.setAttribute('width', '22');
        img.setAttribute('height', '22');
        li.appendChild(img);
      }
      var text = document.createElement('span');
      var when = document.createElement('span');
      when.className = 'cal-date';
      when.textContent = (row.today ? 'Today, ' : '') + calendarDate(e[0], e[2]);
      text.appendChild(when);
      text.appendChild(document.createTextNode(' ' + (CALENDAR_WORDS[e[1]] || '') + ': '));
      var named = 0;
      e[3].forEach(function (i) {
        var p = people[i];
        if (!p) return;
        if (named++) text.appendChild(document.createTextNode(' and '));
        if (p[1]) {
          var a = document.createElement('a');
          a.setAttribute('href', p[1]);
          a.textContent = p[0];
          text.appendChild(a);
        } else {
          text.appendChild(document.createTextNode(p[0]));
        }
      });
      if (!named) return;
      var where = (parsed.places || [])[e[4]];
      if (where) text.appendChild(document.createTextNode(' - ' + where));
      var see = (e[5] || []).map(function (i) { return (parsed.pages || [])[i]; }).filter(Boolean);
      if (see.length) {
        text.appendChild(document.createTextNode(' (see '));
        see.forEach(function (pg, n) {
          if (n) text.appendChild(document.createTextNode(', '));
          var a = document.createElement('a');
          a.setAttribute('href', pg[1]);
          a.textContent = pg[0];
          text.appendChild(a);
        });
        text.appendChild(document.createTextNode(')'));
      }
      li.appendChild(text);
      box.appendChild(li);
    });
    box.hidden = !box.children.length;
    if (box.hidden && note) note.hidden = false;
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { pick: pick, words: words, idOf: idOf, relatedHref: relatedHref,
                       familyNote: familyNote, calendarWeek: calendarWeek,
                       calendarDate: calendarDate, CALENDAR_WORDS: CALENDAR_WORDS };
  }
  if (typeof document !== 'undefined') {
    var start = function () { featured(); family(); calendar(); };
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', start);
    } else {
      start();
    }
  }
})(this);
