/* fha-map.js: the family map (map.html).
 *
 * A cousin opens map.html and sees an outline of the world, zoomed to where
 * the family's records put people, with a pin at each place. Clicking a pin
 * (or pressing Enter on it) shows the place's name, how many people in the
 * family's records were there and who they place there, with links to their pages and to the place page. It
 * works from a USB stick with no internet: the outline is vendor/fha-world.js
 * (Natural Earth 1:110m, as window.FHA_WORLD), drawn with the vendored D3 and
 * topojson-client, and the pins are the JSON fha site writes into the page
 * (<script type="application/json" id="fha-map-data">). Nothing is fetched or
 * stored. Without script the page's own list of places stands in for the map.
 *
 * Projection: Mercator for a family in one region (the shape OpenStreetMap
 * shows), Natural Earth when the pins span more than 60 degrees of longitude
 * or 40 of latitude. The view is fitted to the pins, widened to at least
 * 5 degrees each way so one pin, or a few in one town, does not zoom in
 * without end. Pins either side of the date line are drawn the long way
 * round the world (a known limit). With a dozen pins or fewer each carries
 * its place name; past that the names would cover each other, so a name
 * shows on the pin chosen or pointed at.
 *
 * Journeys: faint lines show how each person who has died moved, from the
 * place of one record to the next in date order (fha site works the stops
 * out; this file only draws them). Typing a name in "Follow one person's
 * moves" and choosing them (the list shows each face and their years), or
 * the Show moves button beside their name in a pin's panel, draws their
 * line in the accent colour, numbers the stops,
 * puts an arrow halfway along each move, and lists the stops as text in
 * the panel, the form a screen reader gets. Each move is drawn
 * as the shortest route over the globe, so a crossing from Europe curves.
 * Past FAINT_MAX journeys the faint lines are left out (too many to read,
 * and slow); the picked one still draws.
 *
 * The panel is never blank: until a pin or a person is chosen it sums up
 * the map (how many places and people, the busiest places, the longest
 * move), each name in it a button. The address keeps what is open
 * (#person=p-..., #place=l-...), so a place page's "On the family map"
 * link opens its pin and a reload keeps the view.
 *
 * Years: when there are lines, a slider under the map runs from the first
 * year on any line to the last. Dragging it back shows where the family
 * had got to by then: each move once the year it was made by is reached,
 * each pin from the first year a line reaches it. "Play the years" steps a
 * decade a second (any click stops it) and "Show all" puts everything
 * back, pins no line reaches included. The slider is a plain range input
 * with its year written beside it, so the keyboard and a screen reader
 * can use it.
 *
 * A person's page: the map under the timeline (page_sections: map) is the
 * same outline in a wide, short frame, fitted to the places in one life,
 * each pin numbered in the order the records put the person there and the
 * moves drawn as one line (personMap). It has no pan or zoom, so the page
 * scrolls past it; each pin opens its place page when there is one. The
 * numbered list under it on the page says the same in words.
 *
 * Text from the data goes in as text nodes and attributes, never as HTML.
 * Also loadable from node (module.exports), so the build's tests can check
 * the projection maths against the real D3. */
(function () {
  'use strict';

  var VIEW_W = 960;
  var VIEW_H = 540;
  var PAD = 40;            // px kept clear round the pins
  var MIN_HALF_SPAN = 5;   // degrees each way from the pins' centre
  var WIDE_LON = 60;       // degrees of longitude past which the world projection is used
  var WIDE_LAT = 40;       // the same for latitude
  var MAX_PIN = 12;        // px, the biggest pin
  var LABEL_ALL = 12;      // pins up to which every pin shows its name
  var MERCATOR_LAT = 85;   // Mercator cannot show the poles
  var FAINT_MAX = 200;     // journeys past which no faint lines are drawn
  var FAINT_WIDTH = 1.5;   // px on screen, a faint journey line
  var FOCUS_WIDTH = 3;     // px on screen, the followed journey's line
  var PERSON_H = 320;      // the person page's map: as wide as the family map, this tall

  /* The pins' extent in degrees, or null when there are none. */
  function bounds(places) {
    if (!places || !places.length) return null;
    var b = {minLat: 90, maxLat: -90, minLon: 180, maxLon: -180};
    places.forEach(function (p) {
      b.minLat = Math.min(b.minLat, p.lat);
      b.maxLat = Math.max(b.maxLat, p.lat);
      b.minLon = Math.min(b.minLon, p.lon);
      b.maxLon = Math.max(b.maxLon, p.lon);
    });
    return b;
  }

  /* 'mercator' for pins in one region, else 'naturalEarth'. */
  function projectionKind(places) {
    var b = bounds(places);
    if (!b) return 'naturalEarth';
    return (b.maxLon - b.minLon > WIDE_LON || b.maxLat - b.minLat > WIDE_LAT)
      ? 'naturalEarth' : 'mercator';
  }

  /* What the view is fitted to: the corners of the pins' extent, widened to
   * at least MIN_HALF_SPAN degrees each way round its centre. The whole
   * world when there are no pins. */
  function fitTarget(places, kind) {
    var b = bounds(places);
    if (!b) return {type: 'Sphere'};
    var cLat = (b.minLat + b.maxLat) / 2;
    var cLon = (b.minLon + b.maxLon) / 2;
    var hLat = Math.max((b.maxLat - b.minLat) / 2, MIN_HALF_SPAN);
    var hLon = Math.max((b.maxLon - b.minLon) / 2, MIN_HALF_SPAN);
    var lo = Math.max(cLat - hLat, -90);
    var hi = Math.min(cLat + hLat, 90);
    if (kind === 'mercator') {
      lo = Math.max(lo, -MERCATOR_LAT);
      hi = Math.min(hi, MERCATOR_LAT);
    }
    var w = cLon - hLon;
    var e = cLon + hLon;
    return {type: 'MultiPoint', coordinates: [[w, lo], [e, lo], [w, hi], [e, hi]]};
  }

  /* A D3 projection fitted to the pins inside a w x h frame. */
  function makeProjection(d3, places, w, h) {
    var kind = projectionKind(places);
    var projection = kind === 'mercator' ? d3.geoMercator() : d3.geoNaturalEarth1();
    return projection.fitExtent([[PAD, PAD], [w - PAD, h - PAD]], fitTarget(places, kind));
  }

  /* A pin's radius in px: bigger for a place with more records, at most MAX_PIN. */
  function pinRadius(events) {
    return Math.min(MAX_PIN, 6 + Math.sqrt(Math.max(1, events || 0)));
  }

  function plural(n, word) {
    return n + ' ' + word + (n === 1 ? '' : 's');
  }

  /* How much a pin holds: the people the records put there, the same count
   * the Places list gives (a page written before that count existed has
   * its events). */
  function size(place) {
    return place.count != null ? place.count : place.events;
  }
  function sizeText(place) {
    return place.count != null ? (place.count === 1 ? '1 person' : place.count + ' people')
                               : plural(place.events, 'event');
  }

  /* A stop's years: "1840", or "1870 to 1900" for several records in a row
   * there. A date that is a span or only roughly known comes with its own
   * words ("1989 to 1993", "about 1840"), which are printed as written: a
   * year the records do not state is never printed. */
  function stopYears(stop) {
    if (stop.years) return String(stop.years);
    return stop.year_from === stop.year_to
      ? String(stop.year_from) : stop.year_from + ' to ' + stop.year_to;
  }

  /* One stop as a line of text, in the timeline's words: "1870 to 1900
   * \u00b7 Living in Fairview". A stop written without those words (an older
   * page) keeps "Fairview, 1870 to 1900, census, residence". */
  function stopText(stop, place) {
    if (stop.words) return stopYears(stop) + ' \u00b7 ' + stop.words;
    return [place ? place.name : stop.place, stopYears(stop)].concat(stop.what).join(', ');
  }

  /* The moves of one journey, each from one stop's pin to the next as
   * [lon, lat] pairs, with the year of the later stop (the move happened
   * by then). A stop whose pin is missing is skipped. */
  function journeySegments(journey, byId) {
    var points = [];
    journey.stops.forEach(function (stop) {
      var p = byId[stop.place];
      if (p) points.push({at: [p.lon, p.lat], year: stop.year_from});
    });
    var segments = [];
    for (var i = 1; i < points.length; i++) {
      segments.push({from: points[i - 1].at, to: points[i].at, year: points[i].year});
    }
    return segments;
  }

  /* The numbers to write beside each pin of a followed journey: a place
   * the person came back to carries both ("1, 3"). [{place, label}] in
   * first-visit order. */
  function stopNumbers(journey) {
    var order = [];
    var numbers = {};
    journey.stops.forEach(function (stop, i) {
      if (!numbers[stop.place]) {
        numbers[stop.place] = [];
        order.push(stop.place);
      }
      numbers[stop.place].push(i + 1);
    });
    return order.map(function (id) { return {place: id, label: numbers[id].join(', ')}; });
  }

  /* The year slider. A cousin drags it back to see where the family had
   * got to by then: a move shows once its year (the later stop's) is at or
   * before the slider, a pin from the first year any line reaches it. The
   * years come only from the lines, which fha site has already cleared of
   * anyone the build hides. `upTo` null means every year: the slider at
   * its last year, or "Show all", which also brings back the pins no line
   * reaches. */

  /* {place id: the first year a line's stop there starts}. */
  function pinYears(journeys) {
    var first = {};
    (journeys || []).forEach(function (j) {
      j.stops.forEach(function (stop) {
        if (!(stop.place in first) || stop.year_from < first[stop.place]) {
          first[stop.place] = stop.year_from;
        }
      });
    });
    return first;
  }

  /* Whether something from `year` shows with the slider at `upTo`. Every
   * year shows everything; a year that is not known waits for that. */
  function shownBy(year, upTo) {
    if (upTo === null || upTo === undefined) return true;
    return year !== undefined && year !== null && year <= upTo;
  }

  /* The words beside the slider, also its aria-valuetext. At its end
   * everything shows, records past the last move included, so it says
   * "All years" and names no year the records run past. */
  function yearText(upTo, years) {
    if (upTo === null || upTo === undefined || upTo >= years[1]) {
      return 'All years';
    }
    return 'Up to ' + upTo;
  }

  var PLAY_STEP = 10;      // years per step of "Play the years"
  var PLAY_MS = 1000;      // ms per step

  /* True when the viewer has asked their system for less motion. Playing
   * the years steps the map on its own, so then it is left out and the
   * slider and "Show all" do the work. */
  function motionReduced(win) {
    try {
      return !!(win && win.matchMedia &&
                win.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (e) { return false; }
  }

  /* Where "Play the years" begins: from the slider's year, or from the
   * first year when the slider is at the end. */
  function playStart(current, years) {
    return current >= years[1] ? years[0] : current;
  }

  /* The next year Play moves to: a decade on, never past the last year;
   * null once it is there. */
  function nextPlayYear(current, years) {
    if (current >= years[1]) return null;
    return Math.min(years[1], current + PLAY_STEP);
  }

  /* What a journey's line leaves out, as a sentence, or ''. */
  function leftOutText(journey) {
    var parts = [];
    if (journey.undated) parts.push(plural(journey.undated, 'event') + ' with no date');
    if (journey.unplaced) {
      parts.push((journey.undated ? journey.unplaced : plural(journey.unplaced, 'event'))
        + ' at a place with no map position yet');
    }
    return parts.length ? 'Not on this line: ' + parts.join(' and ') + '.' : '';
  }

  /* The panel before anything is chosen (plan W6: never blank): how many
   * places and people the map holds, the busiest places and the longest
   * move any line makes. Plain data, so node can test it:
   * {places, people, busiest: [place], longest: {journey, from, to, year}
   * or null}. People are those the pins and lines name. */
  function mapSummary(data) {
    var byId = {};
    var people = {};
    data.places.forEach(function (p) {
      byId[p.id] = p;
      (p.people || []).forEach(function (person) { people[person.href] = true; });
    });
    (data.journeys || []).forEach(function (j) { people[j.href] = true; });
    var busiest = data.places.slice().sort(function (a, b) {
      return size(b) - size(a) || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
    }).slice(0, 3);
    var longest = null;
    (data.journeys || []).forEach(function (j) {
      for (var i = 1; i < j.stops.length; i++) {
        var a = byId[j.stops[i - 1].place];
        var b = byId[j.stops[i].place];
        if (!a || !b || a === b) continue;
        var far = arc(a, b);
        if (!longest || far > longest.far) {
          longest = {far: far, journey: j, from: a, to: b, year: j.stops[i].year_to};   // by the end of the stop it reaches
        }
      }
    });
    return {places: data.places.length, people: Object.keys(people).length,
            busiest: busiest, longest: longest};
  }

  /* The angle between two pins over the globe, in radians. */
  function arc(a, b) {
    var rad = Math.PI / 180;
    var dLat = (b.lat - a.lat) * rad;
    var dLon = (b.lon - a.lon) * rad;
    var h = Math.pow(Math.sin(dLat / 2), 2)
      + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.pow(Math.sin(dLon / 2), 2);
    return 2 * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  /* The people the picker offers for what she has typed: every word must
   * start a word of the name (accents and case ignored), at most `limit`,
   * in the list's own order. Empty words offer the first `limit`. */
  function fold(text) {
    var s = String(text || '').toLowerCase();
    return s.normalize ? s.normalize('NFD').replace(/[̀-ͯ]/g, '') : s;
  }
  function pickerMatches(journeys, query, limit) {
    var words = fold(query).split(/[^a-z0-9']+/).filter(Boolean);
    var out = [];
    for (var i = 0; i < journeys.length && out.length < limit; i++) {
      var parts = fold(journeys[i].name).split(/[^a-z0-9']+/);
      var ok = words.every(function (w) {
        return parts.some(function (p) { return p.indexOf(w) === 0; });
      });
      if (ok) out.push(i);
    }
    return out;
  }

  /* The key a journey has in the address (#person=...): its page's name
   * without ".html", the same id its own page uses. */
  function journeyKey(journey) {
    var name = String(journey.href || '').split('/').pop();
    return name.replace(/\.html$/, '');
  }

  function el(tag, text, cls) {
    var node = document.createElement(tag);
    if (text != null) node.appendChild(document.createTextNode(text));
    if (cls) node.className = cls;
    return node;
  }

  function link(href, text) {
    var a = el('a', text);
    a.setAttribute('href', href);
    return a;
  }

  /* Fill the panel beside the map with one place: its name, where it is,
   * how many records put family there, the people, and its page. */
  function clear(panel) {
    while (panel.firstChild) panel.removeChild(panel.firstChild);
  }

  /* `follow(href)` is given when some people have journeys: it returns a
   * function that draws that person's line, or null when they have none. */
  function showPlace(panel, place, follow) {
    clear(panel);
    panel.appendChild(el('h2', place.name));
    if (place.label && place.label !== place.name) panel.appendChild(el('p', place.label, 'note'));
    panel.appendChild(el('p', place.count != null ? sizeText(place) + " in the family’s records."
                                                  : plural(place.events, 'event') + " in the family’s records."));
    if (place.people.length) {
      var list = el('ul', null, 'map-people');
      place.people.forEach(function (person) {
        var li = el('li');
        li.appendChild(link(person.href, person.name));
        var go = follow && follow(person.href);
        if (go) {
          var button = el('button', 'Show moves', 'map-follow');
          button.setAttribute('type', 'button');
          button.setAttribute('aria-label', 'Show ' + person.name + "'s moves on the map");
          button.addEventListener('click', go);
          li.appendChild(document.createTextNode(' '));
          li.appendChild(button);
        }
        list.appendChild(li);
      });
      panel.appendChild(list);
      if (place.more_people) {
        var more = place.more_people;
        panel.appendChild(el('p', 'and ' + more + (more === 1 ? ' more person' : ' more people')
          + ' on the place page.', 'note'));
      }
    }
    var p = el('p');
    p.appendChild(link(place.href, 'Open the page for ' + place.name));
    panel.appendChild(p);
  }

  /* Fill the panel with the summary (mapSummary), each place in it a
   * button that opens that pin, the longest move one that follows it. */
  function showSummary(panel, data, choosePlace, followJourney) {
    clear(panel);
    var s = mapSummary(data);
    panel.appendChild(el('h2', 'The family on this map'));
    panel.appendChild(el('p', plural(s.places, 'place') + (s.people
      ? ', ' + s.people + (s.people === 1 ? ' person' : ' people') + ' named on the pins and lines.'
      : '.')));
    if (s.busiest.length) {
      panel.appendChild(el('h3', 'Busiest places'));
      var list = el('ul', null, 'map-busiest');
      s.busiest.forEach(function (p) {
        var li = el('li');
        var b = el('button', p.name, 'map-follow');
        b.setAttribute('type', 'button');
        b.addEventListener('click', function () { choosePlace(p); });
        li.appendChild(b);
        li.appendChild(document.createTextNode(', ' + sizeText(p)));
        list.appendChild(li);
      });
      panel.appendChild(list);
    }
    if (s.longest) {
      panel.appendChild(el('h3', 'Longest move'));
      var line = el('p');
      var go = el('button', s.longest.journey.name, 'map-follow');
      go.setAttribute('type', 'button');
      go.addEventListener('click', function () { followJourney(s.longest.journey); });
      line.appendChild(go);
      line.appendChild(document.createTextNode(', ' + s.longest.from.name + ' to '
        + s.longest.to.name + ' by ' + s.longest.year + '.'));
      panel.appendChild(line);
    }
    panel.appendChild(el('p', (data.journeys && data.journeys.length
      ? 'Choose a pin, or type a name above to follow one person.'
      : 'Choose a pin to see the place and the people the records put there.'), 'note'));
  }

  /* Fill the panel with one person's journey: who, their years, each stop
   * in order (the same numbers the map shows), what the line leaves out. */
  function showJourney(panel, journey, byId) {
    clear(panel);
    panel.appendChild(el('h2', journey.name));
    if (journey.life) panel.appendChild(el('p', journey.life, 'note'));
    var list = el('ol', null, 'map-stops');
    journey.stops.forEach(function (stop) {
      list.appendChild(el('li', stopText(stop, byId[stop.place])));
    });
    panel.appendChild(list);
    var left = leftOutText(journey);
    if (left) panel.appendChild(el('p', left, 'note'));
    var p = el('p');
    p.appendChild(link(journey.href, 'Open the page for ' + journey.name));
    panel.appendChild(p);
  }

  /* The controls under the map: the slider, its year in words, "Play the
   * years" and "Show all". Returns {start(onYear)}, which shows the controls
   * and calls onYear(year or null) whenever the year changes; null when the
   * page has no slider (no lines) or the data has no years. */
  function yearSlider(doc, years) {
    var box = doc.getElementById('fha-map-years');
    var input = doc.getElementById('fha-map-year');
    var text = doc.getElementById('fha-map-year-text');
    var play = doc.getElementById('fha-map-play');
    var all = doc.getElementById('fha-map-all');
    if (!box || !input || !years || years.length !== 2) return null;
    var onYear = function () {};
    var timer = null;

    function set(year) {
      input.value = String(year);
      var upTo = year >= years[1] ? null : year;
      var words = yearText(upTo, years);
      input.setAttribute('aria-valuetext', words);
      if (text) text.textContent = words;
      onYear(upTo);
    }

    function stop() {
      if (timer === null) return;
      clearInterval(timer);
      timer = null;
      doc.removeEventListener('click', stopOnClick, true);
      if (play) {
        play.textContent = 'Play the years';
        play.setAttribute('aria-pressed', 'false');
      }
    }

    // Any click on the page stops the playing; the Play button's own click
    // is left to the button, which stops it too.
    function stopOnClick(event) {
      if (event.target !== play) stop();
    }

    function start() {
      set(playStart(Number(input.value), years));
      timer = setInterval(function () {
        var next = nextPlayYear(Number(input.value), years);
        if (next === null) stop();
        else set(next);
      }, PLAY_MS);
      doc.addEventListener('click', stopOnClick, true);
      if (play) {
        play.textContent = 'Stop';
        play.setAttribute('aria-pressed', 'true');
      }
    }

    return {start: function (callback) {
      onYear = callback;
      input.addEventListener('input', function () {
        stop();
        set(Number(input.value));
      });
      if (play && motionReduced(doc.defaultView)) {
        play.hidden = true;
      } else if (play) {
        play.setAttribute('aria-pressed', 'false');
        play.addEventListener('click', function () {
          if (timer === null) start();
          else stop();
        });
      }
      if (all) {
        all.addEventListener('click', function () {
          stop();
          set(years[1]);
        });
      }
      box.hidden = false;
    }};
  }

  /* The world outline in `box`, fitted to `places` ({lat, lon}): the map
   * every drawing here starts from, and the one a photo gallery's Map view
   * pins its photos on (window.FhaMap). Returns {svg, layer, pins,
   * projection, path}: `layer` holds the land and borders, `pins` is an
   * empty group above them. Pan and zoom are the caller's. */
  function worldView(d3, topojson, world, places, box, w, h) {
    w = w || VIEW_W;
    h = h || VIEW_H;
    var projection = makeProjection(d3, places, w, h);
    var path = d3.geoPath(projection);
    var svg = d3.select(box).append('svg')
      .attr('class', 'map-svg')
      .attr('viewBox', '0 0 ' + w + ' ' + h)
      .attr('preserveAspectRatio', 'xMidYMid meet');
    var layer = svg.append('g');
    layer.append('path').attr('class', 'map-land')
      .attr('d', path(topojson.feature(world, world.objects.land)));
    layer.append('path').attr('class', 'map-borders')
      .attr('d', path(topojson.mesh(world, world.objects.countries, function (a, b) { return a !== b; })));
    // The drawing shrinks to fit a phone; a place's name and number keep
    // their size on screen (the stylesheet multiplies by --map-px, the
    // drawing's units per screen pixel).
    // Paper is sized by the stylesheet's own scale, never a phone's: a
    // page printed from a phone would otherwise print its words too big.
    // When the words change size the names are put back on the side
    // where they fit (`sideLabels`).
    var refit = [];
    function fitWords() {
      var shown = svg.node().getBoundingClientRect().width;
      if (shown) svg.style('--map-px', (w / shown).toFixed(3));
      refit.forEach(function (f) { f(); });
    }
    fitWords();
    if (typeof window !== 'undefined') {
      window.addEventListener('resize', fitWords);
      window.addEventListener('beforeprint', function () {
        svg.style('--map-px', null);
        refit.forEach(function (f) { f(); });
      });
      window.addEventListener('afterprint', fitWords);
    }
    return {svg: svg, layer: layer, pins: svg.append('g'), projection: projection, path: path,
            width: w, onFit: function (f) { refit.push(f); f(); }};
  }

  /* Which side of its pin a place's name goes: the right, unless there
     the name would run past the map's right edge or over another pin, and
     on the left it would not. On a phone the words keep their size while
     the drawing shrinks, so a name near the right edge was cut short
     ("Easto"), and a name could run over the next town's pin. Only a name
     that would be cut or would cover a pin moves, so two towns side by
     side never turn their names towards each other. `x` is the pin's
     position, `gap` the space between pin and name, `len` the name's
     length, `w` the map's width and `others` the positions of the other
     pins on the name's line, all in the drawing's units. */
  function labelSide(x, gap, len, w, others) {
    function covers(lo, hi) {
      return (others || []).some(function (o) { return o >= lo - 3 && o <= hi + 3; });
    }
    var right = x + gap + len <= w && !covers(x + gap, x + gap + len);
    var left = x - gap - len >= 0 && !covers(x - gap - len, x - gap);
    return !right && left ? 'end' : 'start';
  }

  var NAME_STEPS = [1.2, 2.4];   // how far out, in lines of type, a name may stand from its pin
  var NAME_REACH = 40;           // the farthest a name may stand from its pin, in screen pixels

  /* Does the segment (a-b) cross or touch the box [x0, y0, x1, y1]? */
  function segHitsBox(a, b, box) {
    var x0 = box[0], y0 = box[1], x1 = box[2], y1 = box[3];
    if (Math.max(a[0], b[0]) < x0 || Math.min(a[0], b[0]) > x1 ||
        Math.max(a[1], b[1]) < y0 || Math.min(a[1], b[1]) > y1) return false;
    function side(px, py) {
      return (b[0] - a[0]) * (py - a[1]) - (b[1] - a[1]) * (px - a[0]);
    }
    var s1 = side(x0, y0), s2 = side(x1, y0), s3 = side(x1, y1), s4 = side(x0, y1);
    return !((s1 > 0 && s2 > 0 && s3 > 0 && s4 > 0) || (s1 < 0 && s2 < 0 && s3 < 0 && s4 < 0));
  }

  /* Do the segments (a-b) and (c-d) cross? */
  function segsCross(a, b, c, d) {
    function turn(p, q, r) { return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]); }
    var d1 = turn(a, b, c), d2 = turn(a, b, d), d3 = turn(c, d, a), d4 = turn(c, d, b);
    return ((d1 > 0 && d2 < 0) || (d1 < 0 && d2 > 0)) && ((d3 > 0 && d4 < 0) || (d3 < 0 && d4 > 0));
  }

  /* Where the names of a map's pins go, by hard rules: a name is drawn only
   * if it fits beside its own pin, or a short leader line from it (never
   * longer than `reach`), without touching another name, another pin or
   * another leader; otherwise it is not drawn at all, and a pointer or the
   * lists give the name. `items` are the pins in the order they get their
   * names: {x, y, r, w} (position and radius in the drawing's units, `w`
   * the name's length). `view` is {w, h}, `font` the type's height, `reach`
   * the farthest a name may stand from its pin, in the same units, and
   * `lines` ([[x1, y1], [x2, y2]], optional) the lines a name must not
   * cover, such as the route of the person followed. Returns
   * one entry for each item: null (not drawn) or {x, y, anchor, leader:
   * {x1, y1, x2, y2} or null}, `y` the text's baseline. */
  function placeNames(items, view, font, reach, lines) {
    var boxes = [];
    // The leader lines already placed, [[x1, y1], [x2, y2]], and any line
    // already drawn that no name may sit on (a followed person's route).
    var leaders = (lines || []).slice();
    function overlaps(b, o) { return b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]; }
    function pinBox(o) { return [o.x - o.r - 1, o.y - o.r - 1, o.x + o.r + 1, o.y + o.r + 1]; }
    function free(b, q) {
      if (b[0] < 2 || b[2] > view.w - 2 || b[1] < 2 || b[3] > view.h - 2) return false;
      if (boxes.some(function (o) { return overlaps(b, o); })) return false;
      if (leaders.some(function (l) { return segHitsBox(l[0], l[1], b); })) return false;
      return !items.some(function (o) { return o !== q && overlaps(b, pinBox(o)); });
    }
    function leaderOk(a, b, q) {
      if (boxes.some(function (o) { return segHitsBox(a, b, o); })) return false;
      if (leaders.some(function (l) { return segsCross(a, b, l[0], l[1]); })) return false;
      return !items.some(function (o) { return o !== q && segHitsBox(a, b, pinBox(o)); });
    }
    function spot(q, tw, d, way) {
      var x = q.x, y = q.y, up = font * 0.85, down = font * 0.25, k = d * 0.7, ty, x0;
      if (way === 'right' || way === 'left') {
        ty = y + font * 0.35;
        x0 = way === 'right' ? x + d : x - d - tw;
      } else if (way === 'above') {
        ty = y - d - down; x0 = x - tw / 2;
      } else if (way === 'below') {
        ty = y + d + up; x0 = x - tw / 2;
      } else {
        ty = way.indexOf('above') === 0 ? y - k - down : y + k + up;
        x0 = /right$/.test(way) ? x + k : x - k - tw;
      }
      var b = [x0, ty - up, x0 + tw, ty + down], tx, anchor, end;
      if (way === 'right' || /-right$/.test(way)) { tx = b[0]; anchor = 'start'; }
      else if (way === 'left' || /-left$/.test(way)) { tx = b[2]; anchor = 'end'; }
      else { tx = x; anchor = 'middle'; }
      if (way === 'right' || way === 'left') end = [way === 'right' ? b[0] - 1 : b[2] + 1, y];
      else if (way === 'above') end = [x, b[3]];
      else if (way === 'below') end = [x, b[1]];
      else end = [tx, way.indexOf('above') === 0 ? b[3] : b[1]];
      return {box: b, x: tx, y: ty, anchor: anchor, end: end};
    }
    var sides = ['right', 'left', 'above', 'below'];
    var corners = ['above-right', 'above-left', 'below-right', 'below-left'];
    return items.map(function (q) {
      if (q.skip) return null;   // a pin that is only in the way
      var gap = q.r + 3;
      var tries = sides.map(function (w) { return [gap, w]; });
      NAME_STEPS.forEach(function (step) {
        sides.concat(corners).forEach(function (w) { tries.push([gap + font * step, w]); });
      });
      for (var i = 0; i < tries.length; i++) {
        var t = tries[i], at = spot(q, q.w, t[0], t[1]);
        if (!free(at.box, q)) continue;
        var leader = null;
        if (t[0] > gap) {
          var dist = Math.hypot(at.end[0] - q.x, at.end[1] - q.y) || 1;
          if (dist > reach) continue;
          leader = {x1: q.x + (at.end[0] - q.x) * (q.r + 1) / dist,
                    y1: q.y + (at.end[1] - q.y) * (q.r + 1) / dist,
                    x2: at.end[0], y2: at.end[1]};
          if (!leaderOk([leader.x1, leader.y1], [leader.x2, leader.y2], q)) continue;
        }
        boxes.push(at.box);
        if (leader) leaders.push([[leader.x1, leader.y1], [leader.x2, leader.y2]]);
        return {x: at.x, y: at.y, anchor: at.anchor, leader: leader};
      }
      return null;
    });
  }

  /* Put each drawn name (`text.map-label` with its gap in `data-gap`) on
     its side, measured as drawn: the pin's place on the map after any zoom
     and the name's length at its current size. A name the page has not
     shown yet is measured all the same, so it reads whole when it shows. */
  function sideLabels(labels, w) {
    var drawn = [];
    labels.each(function () {
      // The pin's place in the drawing's own units: its screen transform
      // taken back through the map's (which holds the drawing's scale).
      var pin = this.parentNode, map = this.ownerSVGElement;
      var ps = pin && pin.getScreenCTM && pin.getScreenCTM();
      var ms = map && map.getScreenCTM && map.getScreenCTM();
      if (!ps || !ms || !this.getComputedTextLength) return;
      var m = ms.inverse().multiply(ps);
      var was = this.style.display;
      this.style.display = 'inline';
      var len = this.getComputedTextLength() * m.a;
      var tall = (parseFloat(getComputedStyle(this).fontSize) || 14) * m.a;
      this.style.display = was;
      drawn.push({el: this, x: m.e, y: m.f, len: len, tall: tall,
                  gap: +this.getAttribute('data-gap'), k: m.a});
    });
    drawn.forEach(function (d) {
      var others = drawn.filter(function (o) {
        return o !== d && Math.abs(o.y - d.y) < d.tall;
      }).map(function (o) { return o.x; });
      var side = labelSide(d.x, d.gap * d.k, d.len, w, others);
      d.el.setAttribute('x', side === 'end' ? -d.gap : d.gap);
      if (side === 'end') d.el.setAttribute('text-anchor', 'end');
      else d.el.removeAttribute('text-anchor');
    });
  }

  function draw(d3, topojson, world, data, box, panel, reset, picker, years) {
    var places = data.places.slice().sort(function (a, b) { return size(b) - size(a); });
    var journeys = data.journeys || [];
    var byId = {};
    data.places.forEach(function (p) { byId[p.id] = p; });
    var view = worldView(d3, topojson, world, data.places, box);
    var projection = view.projection;
    var path = view.path;
    var svg = view.svg;
    view.pins.remove();
    // The arrow halfway along each move of a followed journey. Sized by the
    // line's width, which the zoom keeps constant on screen.
    svg.append('defs').append('marker')
      .attr('id', 'fha-map-arrow')
      .attr('viewBox', '0 0 10 10')
      .attr('refX', 5).attr('refY', 5)
      .attr('markerWidth', 4).attr('markerHeight', 4)
      .attr('orient', 'auto')
      .append('path').attr('class', 'map-arrow').attr('d', 'M0,0L10,5L0,10z');
    var layer = view.layer;
    var k = 1;   // the zoom's scale, so lines and labels drawn later match it

    // Everyone's journeys, faint, under the pins: one path per move, so
    // the year slider can hide the moves that come later.
    var faint = layer.append('g').attr('class', 'map-journeys');
    if (journeys.length <= FAINT_MAX) {
      journeys.forEach(function (j) {
        journeySegments(j, byId).forEach(function (s) {
          faint.append('path').datum(s).attr('class', 'map-journey')
            .attr('stroke-width', FAINT_WIDTH)
            .attr('d', path({type: 'LineString', coordinates: [s.from, s.to]}));
        });
      });
    }
    var upTo = null;   // the year slider's year; null is every year
    var firstYear = pinYears(journeys);
    var focus = layer.append('g').attr('class', 'map-journey-focus');

    // Biggest first, so a small pin is never hidden under a big one.
    var pins = layer.append('g').selectAll('g').data(places).enter().append('g')
      .attr('class', 'map-pin')
      .attr('tabindex', 0)
      .attr('role', 'button')
      .attr('aria-label', function (d) { return d.name + ': ' + sizeText(d); })
      .attr('transform', function (d) {
        var xy = projection([d.lon, d.lat]);
        return 'translate(' + xy[0] + ',' + xy[1] + ')';
      });
    pins.append('circle').attr('r', function (d) { return pinRadius(size(d)); });
    pins.append('title').text(function (d) { return d.name + ': ' + sizeText(d); });
    // Each pin names its place and how many people it holds; which names
    // show is `nameThePins`' call (the busiest always, the rest where there
    // is room), and a pointer or the keyboard shows the others.
    var labels = pins.append('text')
      .attr('class', 'map-label')
      .attr('x', function (d) { return pinRadius(size(d)) + 3; })
      .attr('data-gap', function (d) { return pinRadius(size(d)) + 3; })
      .attr('dy', '0.35em')
      .text(function (d) { return d.name; });
    labels.append('tspan').attr('class', 'map-label-n').text(function (d) { return ' ' + size(d); });
    // The followed journey's stop numbers, above the pins.
    var numbers = layer.append('g').attr('class', 'map-stop-numbers');

    function at(lonLat, scale) {
      var xy = projection(lonLat);
      return 'translate(' + xy[0] + ',' + xy[1] + ') scale(' + scale + ')';
    }

    var followed = -1;
    function summary() {
      showSummary(panel, data, function (p) { choose(p); },
                  function (j) { follow(journeys.indexOf(j)); });
    }
    /* Keep what is open in the address (#person=, #place=), so a link or a
     * reload opens the same view. */
    function remember(hash) {
      if (window.history && window.history.replaceState) {
        window.history.replaceState(null, '', hash ? '#' + hash : window.location.pathname
                                                + window.location.search);
      }
    }
    /* The followed journey as the slider's year leaves it: its stops up to
     * that year, numbered from 1, so the line, the numbers on the map and the
     * list under it all read the same stops. */
    function shownJourney() {
      var all = journeys[followed];
      var j = {};
      Object.keys(all).forEach(function (key) { j[key] = all[key]; });
      j.stops = all.stops.filter(function (s) { return shownBy(s.year_from, upTo); });
      return j;
    }
    function follow(index) {
      var was = followed;
      followed = index;
      svg.classed('map-following', index >= 0);
      if (picker) picker.value = index >= 0 ? journeys[index].name : '';
      drawFollowed();
      relabel();
      if (index < 0) {
        if (was >= 0) {   // the journey's text goes with its line
          summary();
          remember('');
        }
        return;
      }
      pins.classed('is-active', false);
      showJourney(panel, shownJourney(), byId);
      remember('person=' + encodeURIComponent(journeyKey(journeys[index])));
    }

    /* The followed journey's line and numbers, as far as the year slider
     * goes (the list under the map follows it too). */
    function drawFollowed() {
      focus.selectAll('*').remove();
      numbers.selectAll('*').remove();
      if (followed < 0) return;
      var j = shownJourney();
      // Each move in two halves, the first ending in an arrow, so the
      // arrow sits halfway along the route and not under a pin.
      journeySegments(j, byId).forEach(function (s) {
        var mid = d3.geoInterpolate(s.from, s.to)(0.5);
        focus.append('path').attr('class', 'map-journey is-followed')
          .attr('stroke-width', FOCUS_WIDTH / k).attr('marker-end', 'url(#fha-map-arrow)')
          .attr('d', path({type: 'LineString', coordinates: [s.from, mid]}));
        focus.append('path').attr('class', 'map-journey is-followed')
          .attr('stroke-width', FOCUS_WIDTH / k)
          .attr('d', path({type: 'LineString', coordinates: [mid, s.to]}));
      });
      stopNumbers(j).forEach(function (n) {
        var p = byId[n.place];
        if (!p) return;
        numbers.append('g').datum(p).attr('transform', at([p.lon, p.lat], 1 / k))
          .append('text').attr('class', 'map-stop-number')
          .attr('y', -(pinRadius(size(p)) + 4))
          .text(n.label);
      });
    }

    /* Show what had happened by the slider's year. A hidden pin is not
     * drawn at all, so the keyboard skips it too. */
    function showYear(year) {
      upTo = year;
      pins.classed('is-later', function (d) { return !shownBy(firstYear[d.id], upTo); });
      faint.selectAll('path').classed('is-later', function (s) { return !shownBy(s.year, upTo); });
      drawFollowed();
      relabel();
      if (followed >= 0) showJourney(panel, shownJourney(), byId);
    }

    // Who has a journey, by the href their name links to.
    var journeyOf = {};
    journeys.forEach(function (j, i) { journeyOf[j.href] = i; });
    function followButton(href) {
      if (!(href in journeyOf)) return null;
      return function () { follow(journeyOf[href]); };
    }

    /* The person picker: she types a name and chooses from a list with
     * each person's face and years (vendor/fha-search.js draws the list).
     * Emptying the box, or Escape twice, goes back to everyone. */
    function startPicker() {
      var box = picker.closest ? picker.closest('.map-journey-picker') : picker.parentNode;
      window.FhaSearch.combobox(picker, {
        focus: function (render) { render(); },
        options: function (query) {
          return pickerMatches(journeys, query, 12).map(function (i) {
            var j = journeys[i];
            return {text: j.name, detail: j.life || '', face: j.face || '', index: i};
          });
        },
        choose: function (opt) { follow(opt.index); },
        clear: function () { follow(-1); }
      });
      picker.addEventListener('input', function () {
        if (!picker.value && followed >= 0) follow(-1);
      });
      if (box) box.hidden = false;
    }
    if (picker && journeys.length) {
      if (window.FhaSearch && window.FhaSearch.combobox) {
        startPicker();
      } else {
        // The header search box may not have loaded the suggestion list
        // (a site with no search): load it once, beside this file.
        var mine = document.querySelector('script[data-src$="fha-map.js"],script[src$="fha-map.js"]');
        var src = mine && (mine.getAttribute('src') || mine.getAttribute('data-src'));
        if (src) {
          var tag = document.createElement('script');
          tag.src = src.replace(/fha-map\.js$/, 'fha-search.js');
          tag.onload = function () { if (window.FhaSearch) startPicker(); };
          document.head.appendChild(tag);
        }
      }
    }

    function choose(d) {
      if (followed >= 0) follow(-1);
      pins.classed('is-active', function (x) { return x === d; });
      showPlace(panel, d, journeys.length ? followButton : null);
      remember('place=' + encodeURIComponent(d.id));
    }
    pins.on('click', function (event, d) { choose(d); });
    pins.on('keydown', function (event, d) {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        choose(d);
      }
    });

    // Pins and lines keep their size on screen as the map zooms.
    var began = '';
    // The page always scrolls past the map, as past a picture in the viewer
    // (fha-viewer.js): a plain wheel, and one finger while the whole map is
    // showing, belong to the page. The zoom buttons, the wheel with Ctrl (or
    // Cmd) held and two fingers zoom; dragging moves the map, and so does one
    // finger once it is zoomed in.
    var byMouse = false;
    var zoom = d3.zoom().scaleExtent([1, 60]).filter(function (event) {
      byMouse = event.type === 'mousedown';
      if (event.type === 'wheel') return event.ctrlKey || event.metaKey;
      if (event.type === 'touchstart' && event.touches.length < 2 && k <= 1) return false;
      return !event.ctrlKey && !event.button;
    }).wheelDelta(function (event) {
      // d3's own step, held to half a doubling: with Ctrl held it is ten
      // times larger, and one notch of a mouse wheel jumped four times in.
      var step = -event.deltaY * (event.deltaMode === 1 ? 0.05 : event.deltaMode ? 1 : 0.002) * (event.ctrlKey ? 10 : 1);
      return Math.max(-0.5, Math.min(0.5, step));
    }).constrain(function (t) {
      // Zoomed all the way out, the map is whole and in its place again,
      // since one finger then scrolls the page and could not fetch it back.
      // The scale is a hair over 1 after steps in and out, so near 1 is 1.
      // Only a mouse, which can always drag it back, moves it at full size.
      if (t.k >= 1.001 || (byMouse && k <= 1)) return t;
      return d3.zoomIdentity;
    }).on('zoom', function (event) {
      k = event.transform.k;
      svg.classed('is-zoomed', k > 1);
      layer.attr('transform', event.transform);
      pins.attr('transform', function (d) { return at([d.lon, d.lat], 1 / k); });
      numbers.selectAll('g').attr('transform', function (d) { return at([d.lon, d.lat], 1 / k); });
      faint.selectAll('path').attr('stroke-width', FAINT_WIDTH / k);
      focus.selectAll('path').attr('stroke-width', FOCUS_WIDTH / k);
    }).on('start', function (event) {
      began = event.transform.toString();
    }).on('end', function (event) {
      // A plain click is a start and an end with nothing moved: leave the
      // names where they are, so the click lands on the node it started on.
      if (event.transform.toString() !== began) relabel();
    });
    /* Name the pins as drawn now (after a zoom, a resize, the slider or a
     * followed person), by the placer's hard rules: a name is drawn only if
     * it fits within a short reach of its own pin (NAME_REACH screen pixels)
     * touching nothing, and is otherwise left to a pointer and the lists.
     * Following a person, only their stops are named, each with its stop
     * numbers in front ("7, 13 Fairview"); stops left unnamed because they
     * crowd each other are drawn as one marker with a count ("4 stops")
     * that opens the numbered list under the map, which names every stop. */
    function relabel() {
      var node = svg.node();
      var ms = node.getScreenCTM && node.getScreenCTM();
      if (!ms) return;
      var px = ms.inverse().a || 1;   // one screen pixel, in the drawing's units
      var inv = ms.inverse();
      var stops = {};
      var nums = {};   // the followed journey's stop numbers by place, "7, 13, 17"
      if (followed >= 0) {
        var shown = shownJourney();
        shown.stops.forEach(function (stop) { stops[stop.place] = true; });
        stopNumbers(shown).forEach(function (n) { nums[n.place] = n.label; });
      }
      // The numbers live in the names and the markers, never loose over pins.
      numbers.selectAll('text').style('display', 'none');
      pins.selectAll('.map-cluster, .map-leader').remove();
      var items = [];
      var obstacles = [];   // visible pins that are not named, only avoided
      pins.each(function (d) {
        var me = d3.select(this);
        var label = this.querySelector('text.map-label');
        var old = label && label.querySelector('tspan.map-label-num');
        if (old) label.removeChild(old);
        // Back to the side a pointer shows it on, until it is placed.
        me.select('text.map-label').classed('is-named', false)
          .attr('x', d3.select(label).attr('data-gap')).attr('y', null).attr('dy', '0.35em')
          .attr('text-anchor', null);
        var ps = this.getScreenCTM && this.getScreenCTM();
        if (!ps || !label.getComputedTextLength || me.classed('is-later')) return;
        var m = inv.multiply(ps);
        if (m.e < 0 || m.e > VIEW_W || m.f < 0 || m.f > VIEW_H) return;
        if (followed >= 0 && !stops[d.id]) {
          // Not on the journey, so unnamed, but still drawn: a name must
          // never stand over it.
          obstacles.push({x: m.e, y: m.f, r: pinRadius(size(d)) * m.a, w: 0, n: 0, skip: true});
          return;
        }
        if (nums[d.id]) {
          var tag = document.createElementNS('http://www.w3.org/2000/svg', 'tspan');
          tag.setAttribute('class', 'map-label-num');
          tag.textContent = nums[d.id] + ' ';
          label.insertBefore(tag, label.firstChild);
        }
        var was = label.style.display;
        label.style.display = 'inline';
        var len = label.getComputedTextLength() * m.a;
        var tall = (parseFloat(getComputedStyle(label).fontSize) || 14) * m.a;
        label.style.display = was;
        items.push({el: this, label: label, d: d, m: m, x: m.e, y: m.f, r: pinRadius(size(d)) * m.a,
                    n: size(d), w: len + 3, tall: tall,
                    first: nums[d.id] ? parseInt(nums[d.id], 10) : 0});
      });
      // A followed person's stops in the order of the journey, else the
      // biggest places first, so a small place's name is the one that gives way.
      items.sort(function (a, b) { return followed >= 0 ? (a.first - b.first) : (b.n - a.n); });
      var font = items.length ? items[0].tall : 14;
      var reach = NAME_REACH * px;
      var view0 = {w: VIEW_W, h: VIEW_H};
      // The followed route, in the same units, so no name is struck
      // through by it.
      var route = [];
      if (followed >= 0) {
        var lm = layer.node().getScreenCTM && layer.node().getScreenCTM();
        if (lm) {
          lm = inv.multiply(lm);
          var toView = function (ll) {
            var xy = projection(ll);
            return [lm.a * xy[0] + lm.c * xy[1] + lm.e, lm.b * xy[0] + lm.d * xy[1] + lm.f];
          };
          journeySegments(shownJourney(), byId).forEach(function (s) {
            var a = toView(s.from), mid = toView(d3.geoInterpolate(s.from, s.to)(0.5)), b = toView(s.to);
            route.push([a, mid], [mid, b]);
          });
        }
      }
      var spots = placeNames(items.concat(obstacles), view0, font, reach, route).slice(0, items.length);
      // Followed stops with no room for a name: crowding ones become one
      // marker with a count, a single one keeps its numbers.
      var markers = [];
      if (followed >= 0) {
        var loose = items.filter(function (it, i) { return !spots[i]; });
        var seen = {};
        loose.forEach(function (it) {
          if (seen[it.d.id]) return;
          var group = [it];
          seen[it.d.id] = true;
          for (var g = 0; g < group.length; g++) {
            loose.forEach(function (o) {
              if (!seen[o.d.id] && Math.hypot(o.x - group[g].x, o.y - group[g].y) <= font * 1.6) {
                seen[o.d.id] = true;
                group.push(o);
              }
            });
          }
          var count = 0, cx = 0, cy = 0, rad = 0;
          group.forEach(function (o) { count += nums[o.d.id].split(',').length; cx += o.x / group.length; cy += o.y / group.length; });
          group.forEach(function (o) { rad = Math.max(rad, Math.hypot(o.x - cx, o.y - cy) + o.r); });
          var words = group.length === 1 ? nums[it.d.id] : count + ' stops';
          var text = d3.select(it.el).append('text').attr('class', 'map-label map-cluster is-named')
            .attr('role', 'button').attr('tabindex', 0)
            .attr('aria-label', words + ': open the numbered list')
            .style('display', 'inline').text(words);
          var kk = it.m.a || 1;
          var wide = (text.node().getBBox().width || 0) * kk + 3;
          text.style('display', null);
          markers.push({el: it.el, text: text, host: it, k: kk,
                        item: {x: cx, y: cy, r: rad + 1, w: wide, n: 0}});
        });
      }
      if (markers.length) {
        var again = placeNames(items.concat(markers.map(function (mk) { return mk.item; }), obstacles),
                               view0, font, reach, route);
        markers.forEach(function (mk, j) {
          var at = again[items.length + j];
          if (!at) { mk.text.remove(); return; }
          mk.text.attr('x', (at.x - mk.host.x) / mk.k).attr('y', (at.y - mk.host.y) / mk.k).attr('dy', null)
            .attr('text-anchor', at.anchor === 'start' ? null : at.anchor);
          if (at.leader) {
            d3.select(mk.el).insert('path', 'text.map-label').attr('class', 'map-leader')
              .attr('d', 'M' + (at.leader.x1 - mk.host.x) / mk.k + ' ' + (at.leader.y1 - mk.host.y) / mk.k
                     + 'L' + (at.leader.x2 - mk.host.x) / mk.k + ' ' + (at.leader.y2 - mk.host.y) / mk.k);
          }
          function open(event) {
            event.stopPropagation();
            var list = panel.querySelector('.map-stops');
            if (list) { list.setAttribute('tabindex', '-1'); list.focus(); list.scrollIntoView({block: 'nearest'}); }
          }
          mk.text.on('click', open).on('keydown', function (event) {
            if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open(event); }
          });
        });
        spots = again.slice(0, items.length);
      }
      items.forEach(function (it, i) {
        var at = spots[i];
        if (!at) {
          // No room within reach: nothing is drawn badly, the list names it.
          var plain = it.label.querySelector('tspan.map-label-num');
          if (plain) it.label.removeChild(plain);
          return;
        }
        var k = it.m.a || 1;
        d3.select(it.label).classed('is-named', true)
          .attr('x', (at.x - it.x) / k).attr('y', (at.y - it.y) / k).attr('dy', null)
          .attr('text-anchor', at.anchor === 'start' ? null : at.anchor);
        if (at.leader) {
          d3.select(it.el).insert('path', 'text.map-label').attr('class', 'map-leader')
            .attr('d', 'M' + (at.leader.x1 - it.x) / k + ' ' + (at.leader.y1 - it.y) / k
                   + 'L' + (at.leader.x2 - it.x) / k + ' ' + (at.leader.y2 - it.y) / k);
        }
      });
    }
    view.onFit(relabel);
    svg.call(zoom);
    if (years) years.start(showYear);
    var zoomButtons = document.getElementById('fha-map-zoom');
    if (zoomButtons) {
      zoomButtons.hidden = false;
      zoomButtons.addEventListener('click', function (event) {
        var b = event.target.closest && event.target.closest('[data-map-zoom]');
        if (b) svg.call(zoom.scaleBy, b.getAttribute('data-map-zoom') === 'in' ? 1.6 : 1 / 1.6);
      });
    }
    if (reset) {
      reset.hidden = false;
      reset.addEventListener('click', function () {
        svg.call(zoom.transform, d3.zoomIdentity);
      });
    }
    // Open what the address names (a link from a place page, a reload),
    // else the summary.
    var asked = /^#(person|place)=(.+)$/.exec(window.location.hash || '');
    var key = asked ? decodeURIComponent(asked[2]) : '';
    var opened = false;
    if (asked && asked[1] === 'person') {
      journeys.forEach(function (j, i) {
        if (!opened && journeyKey(j) === key) { follow(i); opened = true; }
      });
    } else if (asked) {
      places.forEach(function (p) {
        if (!opened && p.id === key) { choose(p); opened = true; }
      });
    }
    if (!opened) summary();
  }

  /* The map on a person's page: their places as numbered pins joined by
   * one line in life order. `data` is {places: [{id, name, lat, lon,
   * href}], stops: [{place, year_from, year_to}]}, written by fha site. */
  function personMap(d3, topojson, world, data, box) {
    var byId = {};
    data.places.forEach(function (p) { byId[p.id] = p; });
    var view = worldView(d3, topojson, world, data.places, box, VIEW_W, PERSON_H);
    var projection = view.projection;
    var path = view.path;
    view.svg.append('defs').append('marker')
      .attr('id', 'fha-person-map-arrow')
      .attr('viewBox', '0 0 10 10')
      .attr('refX', 5).attr('refY', 5)
      .attr('markerWidth', 4).attr('markerHeight', 4)
      .attr('orient', 'auto')
      .append('path').attr('class', 'map-arrow').attr('d', 'M0,0L10,5L0,10z');
    var line = view.layer.append('g').attr('class', 'map-journey-focus');
    journeySegments({stops: data.stops}, byId).forEach(function (s) {
      var mid = d3.geoInterpolate(s.from, s.to)(0.5);
      line.append('path').attr('class', 'map-journey is-followed')
        .attr('stroke-width', FOCUS_WIDTH).attr('marker-end', 'url(#fha-person-map-arrow)')
        .attr('d', path({type: 'LineString', coordinates: [s.from, mid]}));
      line.append('path').attr('class', 'map-journey is-followed')
        .attr('stroke-width', FOCUS_WIDTH)
        .attr('d', path({type: 'LineString', coordinates: [mid, s.to]}));
    });
    view.svg.classed('map-few', true);
    stopNumbers({stops: data.stops}).forEach(function (n) {
      var p = byId[n.place];
      if (!p) return;
      var xy = projection([p.lon, p.lat]);
      var holder = view.pins;
      // One spoken name per pin ("1. Easton"): the drawn number and name
      // say the same again, so a screen reader is told to skip them.
      if (p.href) {
        holder = view.pins.append('a').attr('href', p.href)
          .attr('aria-label', n.label + '. ' + p.name);
      }
      var g = holder.append('g').attr('class', 'map-pin')
        .attr('transform', 'translate(' + xy[0] + ',' + xy[1] + ')');
      g.append('title').text(n.label + '. ' + p.name);
      g.append('circle').attr('r', pinRadius(1));
      g.append('text').attr('class', 'map-stop-number').attr('aria-hidden', 'true')
        .attr('y', -(pinRadius(1) + 4)).text(n.label);
      g.append('text').attr('class', 'map-label').attr('aria-hidden', 'true')
        .attr('x', pinRadius(1) + 3).attr('data-gap', pinRadius(1) + 3)
        .attr('dy', '0.35em').text(p.name);
    });
    view.onFit(function () { sideLabels(view.pins.selectAll('text.map-label'), view.width); });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {bounds: bounds, projectionKind: projectionKind, fitTarget: fitTarget,
                      makeProjection: makeProjection, pinRadius: pinRadius,
                      labelSide: labelSide, placeNames: placeNames,
                      stopYears: stopYears, stopText: stopText, journeySegments: journeySegments,
                      stopNumbers: stopNumbers, leftOutText: leftOutText,
                      pinYears: pinYears, shownBy: shownBy, yearText: yearText,
                      playStart: playStart, nextPlayYear: nextPlayYear,
                      motionReduced: motionReduced, mapSummary: mapSummary,
                      pickerMatches: pickerMatches, journeyKey: journeyKey};
    return;
  }

  // A photo gallery's Map view draws on the same outline (fha-gallery.js).
  window.FhaMap = {worldView: worldView, pinRadius: pinRadius, LABEL_ALL: LABEL_ALL,
                   sideLabels: sideLabels};

  // Loaded with the page, this runs once the page is read; loaded later by
  // fha-site.js (when the map comes near the screen), it runs at once.
  function whenReady(fn) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fn);
    else fn();
  }

  // The map under the timeline on a person's page.
  whenReady(function () {
    var box = document.getElementById('fha-person-map');
    var source = document.getElementById('fha-person-map-data');
    if (!box || !source) return;
    if (!window.d3 || !window.topojson || !window.FHA_WORLD) return;
    var data;
    try {
      data = JSON.parse(source.textContent);
    } catch (e) {
      return;
    }
    if (!data || !data.places || data.places.length < 2 || !data.stops) return;
    box.hidden = false;
    personMap(window.d3, window.topojson, window.FHA_WORLD, data, box);
  });

  whenReady(function () {
    var box = document.getElementById('fha-map');
    var source = document.getElementById('fha-map-data');
    var panel = document.getElementById('fha-map-panel');
    if (!box || !source || !panel) return;
    // A copy missing a vendored file keeps the list under the map.
    if (!window.d3 || !window.topojson || !window.FHA_WORLD) return;
    var data;
    try {
      data = JSON.parse(source.textContent);
    } catch (e) {
      return;
    }
    if (!data || !data.places || !data.places.length) return;
    box.hidden = false;
    panel.hidden = false;
    draw(window.d3, window.topojson, window.FHA_WORLD, data, box, panel,
         document.getElementById('fha-map-reset'), document.getElementById('fha-map-journey'),
         data.journeys && data.journeys.length ? yearSlider(document, data.years) : null);
  });
})();
