/* fha-home.js: the home page's small helpers (TOOLING 12, "Home").
 * Loaded once the page's words are on the screen (vendor/fha-site.js).
 *
 * "Are you family?": two name boxes that suggest people from the site's
 * search file (vendor/fha-search.js), and a button that opens the
 * How-related page with both chosen (related.html#a=...&b=...). Only a page
 * that carries the boxes (`[data-family]`) runs it.
 *
 * "This week in the family": the build cannot know today, so it writes the
 * year's dated events once (data/calendar-data.js, window.FHA_CALENDAR:
 * {marks, people, events, news}; an event is [month-day "06-14", kind, year,
 * [who], where, [see]] with `who` pointing into `people`, each [name, page
 * address or ""], `where` into `places`, `see` into `pages`) and this script
 * lists the ones in the week around today: three days before to seven days
 * after, at most eight, chosen today's first, then the nearest to today, and
 * shown by date. Nothing is ranked by how near anyone is to the root person.
 * `news` holds the newspaper clippings printed on a day of the year (any
 * year): [month-day, year, title, paper, date as words, excerpt, page
 * address, note ("not yet checked" for an unchecked AI reading, else "")]; up to three whose month-day falls in the same window are shown
 * as cards, today's first, then the nearest to today. It also points the
 * calendar link at this month. Without it the section is its heading and
 * the link.
 *
 * Plain script, no network beyond the site's own files. Text is set with
 * textContent, never as HTML. */
(function (root) {
  'use strict';

  /* The person id in a search-file link ("persons/p-de957bcda1.html"). */
  function idOf(href) {
    var m = /([a-z]-[0-9a-z]+)\.html$/i.exec(String(href || ''));
    return m ? m[1].toLowerCase() : '';
  }

  /* The How-related page's address for two people. */
  function relatedHref(a, b) {
    return 'related.html#a=' + encodeURIComponent(a) + '&b=' + encodeURIComponent(b);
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
  var DAYS_BEFORE = 3, DAYS_AFTER = 7, CALENDAR_MAX = 8, NEWS_MAX = 3;

  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function isLeap(y) { return (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0; }

  // "14 June 1850" for ["06-14", 1850].
  function calendarDate(md, year) {
    var parts = String(md).split('-');
    return Number(parts[1]) + ' ' + MONTHS[Number(parts[0]) - 1] + ' ' + year;
  }

  /* The month-days of the window around `today` (a Date): three days before
   * to seven days after, each with its offset from today. A 29 February is
   * placed on the 28th in a year without one, as the calendar page does. */
  function weekOffsets(today) {
    var offsets = {};
    for (var i = -DAYS_BEFORE; i <= DAYS_AFTER; i++) {
      var d = new Date(today.getFullYear(), today.getMonth(), today.getDate() + i);
      var key = pad(d.getMonth() + 1) + '-' + pad(d.getDate());
      offsets[key] = i;
      if (key === '02-28' && !isLeap(d.getFullYear())) offsets['02-29'] = i;
    }
    return offsets;
  }

  function firstName(e, people) {
    return e[3].length && people[e[3][0]] ? people[e[3][0]][0] : '';
  }

  /* The events of `data` falling in the window, in the order the section
   * shows them: today's first, then the nearest to today (a day ahead before
   * a day behind) when more than eight fall in the window; shown by date
   * from the window's start (so a week across a month end or New Year reads
   * December before January), then the earlier year, then by name. */
  function calendarWeek(data, today, max) {
    var people = data.people || [];
    var offsets = weekOffsets(today);
    var found = [];
    (data.events || []).forEach(function (e) {
      if (Object.prototype.hasOwnProperty.call(offsets, e[0])) {
        found.push({ event: e, offset: offsets[e[0]], today: offsets[e[0]] === 0,
                     name: firstName(e, people) });
      }
    });
    function byName(a, b) { return a.name < b.name ? -1 : a.name > b.name ? 1 : 0; }
    found.sort(function (a, b) {
      return (b.today ? 1 : 0) - (a.today ? 1 : 0) ||
        Math.abs(a.offset) - Math.abs(b.offset) || b.offset - a.offset ||
        a.event[2] - b.event[2] || byName(a, b);
    });
    return found.slice(0, max || CALENDAR_MAX).sort(function (a, b) {
      return a.offset - b.offset || a.event[2] - b.event[2] || byName(a, b);
    }).map(function (f) { return { event: f.event, today: f.today }; });
  }

  /* The clippings of `data.news` printed on a day in the window (any year):
   * at most `max` (three), today's first, then the nearest to today, then the
   * earlier year; shown in the window's date order. Each is the record the
   * build wrote: [month-day, year, title, paper, date, excerpt, address, note]. */
  function newsWeek(data, today, max) {
    var offsets = weekOffsets(today);
    var found = [];
    (data.news || []).forEach(function (n) {
      if (Object.prototype.hasOwnProperty.call(offsets, n[0])) {
        found.push({ news: n, offset: offsets[n[0]] });
      }
    });
    found.sort(function (a, b) {
      return (b.offset === 0 ? 1 : 0) - (a.offset === 0 ? 1 : 0) ||
        Math.abs(a.offset) - Math.abs(b.offset) || b.offset - a.offset ||
        a.news[1] - b.news[1];
    });
    return found.slice(0, max || NEWS_MAX).sort(function (a, b) {
      return a.offset - b.offset || a.news[1] - b.news[1];
    }).map(function (f) { return f.news; });
  }

  function newsCard(n) {
    var li = document.createElement('li');
    li.className = 'cal-news-card';
    var kind = document.createElement('p');
    kind.className = 'page-kind';
    kind.textContent = [n[3], n[4]].filter(Boolean).join(' · ');
    li.appendChild(kind);
    var h = document.createElement('h3');
    var a = document.createElement('a');
    a.setAttribute('href', n[6]);
    a.textContent = n[2];
    h.appendChild(a);
    li.appendChild(h);
    if (n[5]) {
      var p = document.createElement('p');
      p.className = 'cal-news-excerpt';
      p.textContent = n[5];
      li.appendChild(p);
      if (n[7]) {
        var note = document.createElement('p');
        note.className = 'cal-news-unchecked';
        note.textContent = n[7];
        li.appendChild(note);
      }
    }
    return li;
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
    // The week's clippings, as cards under the dates; no clipping, no box.
    var cards = document.getElementById('cal-news');
    var clippings = cards ? newsWeek(parsed, now) : [];
    clippings.forEach(function (n) { cards.appendChild(newsCard(n)); });
    if (cards) cards.hidden = !clippings.length;
    if (!shown.length) {
      if (note && !clippings.length) note.hidden = false;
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
    if (box.hidden && note && !clippings.length) note.hidden = false;
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { idOf: idOf, relatedHref: relatedHref,
                       familyNote: familyNote, calendarWeek: calendarWeek, newsWeek: newsWeek,
                       calendarDate: calendarDate, CALENDAR_WORDS: CALENDAR_WORDS };
  }
  if (typeof document !== 'undefined') {
    var start = function () { family(); calendar(); };
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', start);
    } else {
      start();
    }
  }
})(this);
