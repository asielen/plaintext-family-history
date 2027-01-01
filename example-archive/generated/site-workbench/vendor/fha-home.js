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
 * {marks, people, places, pages, years, events, news}; an event is
 * [month-day "06-14", kind, year, [who], where, [see]] with `who` pointing
 * into `people`, each [name, page address or ""], `where` into `places`,
 * `see` into `pages`) and this script lists five from the week around today,
 * three days before to seven days after: today's first, then the nearest
 * days, and the most recent year first within a day. Dates from the last
 * `years` years (`site: calendar_box_years`, 0 for no limit) are taken before
 * older ones, as in the calendar's squares, so a relative meets people she
 * may have known. Nothing is ranked by how near anyone is to the root person.
 * `news` is how many newspaper articles were printed on each day of the year
 * ({"12-20": 2}, any year); the week's total is one line under the dates. The
 * links go to today's day on its month's page (calendar/06.html#d-15), or the
 * nearest day of the week that page lists (`dayHref`).
 * Without the script the page shows only the link to the whole year.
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
  var DAYS_BEFORE = 3, DAYS_AFTER = 7, CALENDAR_MAX = 5;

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

  /* Up to five of the events of `data` falling in the window, in the order
   * the section shows them: today's first, then the nearest day (a day ahead
   * before a day behind), and within a day the most recent year first, then
   * by name. An event older than `data.years` years, or dated after today's
   * year (a slip in the record), only fills a place no other event takes. */
  function calendarWeek(data, today) {
    var people = data.people || [];
    var offsets = weekOffsets(today);
    var year = today.getFullYear();
    var found = [];
    (data.events || []).forEach(function (e) {
      if (Object.prototype.hasOwnProperty.call(offsets, e[0])) {
        found.push({ event: e, offset: offsets[e[0]], today: offsets[e[0]] === 0,
                     spare: e[2] > year || (data.years ? e[2] < year - data.years : false),
                     name: firstName(e, people) });
      }
    });
    function order(a, b) {
      return Math.abs(a.offset) - Math.abs(b.offset) || b.offset - a.offset ||
        b.event[2] - a.event[2] || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
    }
    found.sort(function (a, b) { return a.spare - b.spare || order(a, b); });
    return found.slice(0, CALENDAR_MAX).sort(order).map(function (f) {
      return { event: f.event, today: f.today };
    });
  }

  /* "26 newspaper articles were printed in this week": those printed on a day
   * in the window, in any year; nothing when there is none. */
  function printedLine(data, today) {
    var news = data.news || {};
    var n = Object.keys(weekOffsets(today)).reduce(function (sum, md) { return sum + (news[md] || 0); }, 0);
    if (!n) return '';
    return n + (n === 1 ? ' newspaper article was' : ' newspaper articles were') + ' printed in this week';
  }

  /* Where a calendar link goes: today's day on its month's page, or the
   * nearest day in the window (a day ahead before a day behind) when nothing
   * is on file for today, since a month page lists only the days that have an
   * event or an article. `articles`: only days with an article. With no such
   * day, the top of this month's page. The page has 29 February only when the
   * site was built in a leap year, which the data does not say, so that day's
   * link goes to the 28th when the 28th is listed, else to the top of February. */
  function dayHref(data, today, articles) {
    var offsets = weekOffsets(today), news = data.news || {}, listed = {}, best = '';
    Object.keys(news).forEach(function (md) { listed[md] = news[md] > 0; });
    if (!articles) (data.events || []).forEach(function (e) { listed[e[0]] = true; });
    Object.keys(offsets).sort().forEach(function (md) {
      if (!listed[md]) return;
      var nearer = best ? Math.abs(offsets[best]) - Math.abs(offsets[md]) : 1;
      if (nearer > 0 || (nearer === 0 && offsets[md] > offsets[best])) best = md;
    });
    if (best === '02-29') best = listed['02-28'] ? '02-28' : '02';
    var at = (best || pad(today.getMonth() + 1)).split('-');
    return 'calendar/' + at[0] + '.html' + (at[1] ? '#d-' + Number(at[1]) : '');
  }

  function calendar() {
    var parsed = root.FHA_CALENDAR;
    var box = document.getElementById('cal-week');
    if (!parsed || !box) return;
    var now = new Date();
    var link = document.querySelector('.family-calendar [data-cal-link]');
    if (link) link.setAttribute('href', dayHref(parsed, now));
    var printed = document.getElementById('cal-printed');
    var line = printedLine(parsed, now);
    if (printed && line) {
      var articles = printed.querySelector('a');
      articles.textContent = line;
      articles.setAttribute('href', dayHref(parsed, now, true));
      printed.hidden = false;
    }
    var shown = calendarWeek(parsed, now);
    var note = document.querySelector('.family-calendar [data-cal-empty]');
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
    module.exports = { idOf: idOf, relatedHref: relatedHref,
                       familyNote: familyNote, calendarWeek: calendarWeek, printedLine: printedLine,
                       calendarDate: calendarDate, dayHref: dayHref, CALENDAR_WORDS: CALENDAR_WORDS };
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
