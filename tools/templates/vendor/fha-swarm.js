/* fha-swarm.js: who shares records with a person, on their page.
 *
 * A relative reading Thomas's page sees, under his family tree, a bubble
 * for each person named in the same records or tagged in the same
 * photographs as him: his wife on forty records is a large bubble, a
 * witness on one is a small dot. Colour says how they are related, in four
 * groups (immediate family, close family, other family, other
 * connections); hovering or focusing a bubble gives the name, the
 * relationship and the counts, and clicking it (or pressing Enter) opens
 * that person's page. A finger cannot hover, so its first tap gives the
 * same words and a second tap on the bubble opens the page. A bubble with
 * no page is faded and does nothing. The ten who share most are also
 * named in a fold under the bubbles, which the page itself carries.
 *
 * The data sits in the page itself, in a <script type="application/json"
 * class="swarm-data"> written by fha site: {name, nodes: [{id, n name,
 * rel relationship words, g group, s shared sources, p shared photographs,
 * u page link or null}]}. It has already been through the site's privacy
 * rules, so nothing here decides what is private. Nothing is fetched, so
 * the page works from file://.
 *
 * Layout: rings by group, packed. Each group leans toward its own ring
 * (immediate family nearest), and the more records someone shares the
 * harder they are pulled toward the middle, so the chart is dense. The
 * pure parts (`sized`, `layout`) are exported for node so the tests can
 * run them with the vendored D3. */
(function (global) {
  'use strict';

  var W = 900, H = 640, CX = W / 2, CY = H / 2, HUB = 58;
  var GROUPS = [
    { id: 'immediate', label: 'Immediate family', ring: 96 },
    { id: 'close', label: 'Close family', ring: 144 },
    { id: 'family', label: 'Other family', ring: 186 },
    { id: 'other', label: 'Other connections', ring: 186 }
  ];
  var RINGS = [96, 144, 186];
  // The smallest bubble each group may be: a parent on one record is still
  // easy to see; anyone else can be small but never a pinprick.
  var FLOOR = { immediate: 12, close: 8, family: 4.5, other: 4.5 };
  // The count a bubble needs before it can reach the top size. Without it
  // sixty people who each share one lodge roll would all be the largest
  // bubble, because one is then the most anyone shares.
  var FULL = 8;

  function ringOf(group) {
    for (var i = 0; i < GROUPS.length; i++) if (GROUPS[i].id === group) return GROUPS[i].ring;
    return GROUPS[GROUPS.length - 1].ring;
  }

  /* Copies of the nodes with their total and radius. The radius grows
     straight with the shared count, so one record beside fifty is a dot;
     each group starts from its floor. The top size goes to the person who
     shares the most, but only once that is at least FULL records, so a
     chart where everyone shares one record is small dots. A crowded chart
     (over 20 people) has a smaller largest bubble so it still fits. */
  function sized(nodes) {
    var people = nodes.map(function (d) {
      var c = {};
      for (var k in d) if (Object.prototype.hasOwnProperty.call(d, k)) c[k] = d[k];
      // `w` weighs each shared record by how much it says about the two
      // of them (a fact naming both counts in full, a crowded interview
      // for less); a chart drawn without it counts records and photos.
      c.total = typeof d.w === 'number' ? d.w : (d.s || 0) + (d.p || 0);
      return c;
    });
    var max = 1;
    people.forEach(function (d) { if (d.total > max) max = d.total; });
    var top = people.length > 20 ? 40 : 46;
    var scale = Math.max(max, FULL);
    people.forEach(function (d) {
      var f = FLOOR[d.g] || FLOOR.other;
      d.r = f + (top - f) * (d.total / scale);
      d.share = d.total / max;
    });
    return people;
  }

  /* The packed-rings simulation over sized nodes. The box's edges are one
     of its forces, applied last in each tick: a bubble's step is cut short
     where it would cross an edge, so the bubbles settle apart inside the
     box instead of being pushed onto its edge afterwards. */
  function simulation(d3, people) {
    people.forEach(function (d, i) {
      var a = d.g === 'other' ? Math.PI * (1.2 + 0.6 * (i % 7) / 7) : (i / people.length) * Math.PI * 2;
      var rr = ringOf(d.g);
      d.x = CX + Math.cos(a) * rr;
      d.y = CY + Math.sin(a) * rr;
    });
    var sim = d3.forceSimulation(people)
      .force('radial', d3.forceRadial(function (d) { return ringOf(d.g); }, CX, CY).strength(0.26))
      .force('x', d3.forceX(CX).strength(function (d) { return 0.03 + d.share * 0.06; }))
      .force('y', d3.forceY(CY).strength(function (d) { return 0.03 + d.share * 0.06; }))
      .force('collide', d3.forceCollide(function (d) { return d.r + 0.5; }).iterations(5))
      .force('keepOut', function () {
        // Nobody sits on the person in the middle.
        people.forEach(function (d) {
          var dx = d.x - CX, dy = d.y - CY, dist = Math.hypot(dx, dy) || 1, min = HUB + 4 + d.r;
          if (dist < min) { d.x = CX + dx / dist * min; d.y = CY + dy / dist * min; }
        });
      });
    // d3 moves each bubble by its velocity times (1 - velocityDecay) after
    // the forces run, so this last force limits that step to the box.
    sim.force('bounds', function () {
      var k = 1 - sim.velocityDecay();
      people.forEach(function (d) {
        var nx = d.x + d.vx * k, ny = d.y + d.vy * k;
        if (nx < d.r) d.vx = (d.r - d.x) / k;
        else if (nx > W - d.r) d.vx = (W - d.r - d.x) / k;
        if (ny < d.r) d.vy = (d.r - d.y) / k;
        else if (ny > H - d.r) d.vy = (H - d.r - d.y) / k;
      });
    });
    return sim;
  }

  /* Run the layout to rest and return the sized nodes with x and y inside
     the 900 by 640 box. `ticks` defaults to 300, enough to settle; the page
     animates the same simulation instead. */
  function layout(d3, nodes, ticks) {
    var people = sized(nodes);
    var sim = simulation(d3, people).stop();
    for (var i = 0; i < (ticks || 300); i++) sim.tick();
    return people;
  }

  /* The part of the 900 by 640 box the chart needs, as [top, height]: the
     settled bubbles and the drawn rings, with a little paper round them, so
     a person with four small dots does not sit in a tall empty drawing. */
  function extent(people) {
    var top = CY - RINGS[RINGS.length - 1] - 8, bottom = CY + RINGS[RINGS.length - 1] + 8;
    people.forEach(function (d) {
      top = Math.min(top, d.y - d.r - 8);
      bottom = Math.max(bottom, d.y + d.r + 8);
    });
    top = Math.max(0, Math.floor(top));
    return [top, Math.min(H, Math.ceil(bottom)) - top];
  }

  /* Room left either side of the rings for a name set beside a bubble. */
  var SIDE = 70;

  /* The drawing's frame, as [left, top, width, height]: `extent` cut at the
     sides as well, keeping SIDE units either side for names. The rings fill
     about 400 of the box's 900 units, so on a phone, where the chart takes
     the column's width, cutting the empty sides more than doubles the size
     of every bubble and name. */
  function frame(people) {
    var e = extent(people), ring = RINGS[RINGS.length - 1];
    var left = CX - ring - 8, right = CX + ring + 8;
    people.forEach(function (d) {
      left = Math.min(left, d.x - d.r - 8);
      right = Math.max(right, d.x + d.r + 8);
    });
    left = Math.max(0, Math.floor(left - SIDE));
    right = Math.min(W, Math.ceil(right + SIDE));
    return [left, e[0], right - left, e[1]];
  }

  /* The most bubbles that get a name in the drawing: the largest first. */
  var MOST_NAMES = 10;

  /* Which of the settled bubbles get a name, and where, by the rule the
     map's place names follow: a name is drawn only where it fits whole,
     across its bubble or just beside it (right, left, above or below),
     inside the frame and touching no other bubble, no other name and not
     the person in the middle; otherwise it is left to the tip, the screen
     reader's words and the list without script. The largest bubbles are
     tried first, up to MOST_NAMES; a long name that does not fit is tried
     again as its first and last names. `font` is the type's height and
     `widthOf(text)` its length, both in the drawing's units; `view` is the
     frame [left, top, width, height]. Returns one entry for each bubble:
     null, or {text, dx, dy, anchor}, the offset from the bubble's middle to
     the text's baseline. */
  function placeLabels(people, font, widthOf, view, most) {
    var x0 = view[0], y0 = view[1], x1 = view[0] + view[2], y1 = view[1] + view[3];
    var hub = { x: CX, y: CY, r: HUB };
    var boxes = [], out = people.map(function () { return null; });
    function hitsCircle(c, b) {
      var nx = Math.max(b[0], Math.min(c.x, b[2])), ny = Math.max(b[1], Math.min(c.y, b[3]));
      return Math.hypot(c.x - nx, c.y - ny) < c.r + 1;
    }
    function free(b, own) {
      if (b[0] < x0 + 2 || b[2] > x1 - 2 || b[1] < y0 + 2 || b[3] > y1 - 2) return false;
      if (boxes.some(function (o) { return b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]; })) return false;
      if (hitsCircle(hub, b)) return false;
      return !people.some(function (o) { return o !== own && hitsCircle(o, b); });
    }
    var up = font * 0.85, down = font * 0.3;
    var order = people.map(function (d, i) { return i; })
      .sort(function (a, b) { return people[b].r - people[a].r || a - b; })
      .slice(0, most || MOST_NAMES);
    order.forEach(function (i) {
      var d = people[i], words = String(d.n || '').split(/\s+/).filter(Boolean);
      var names = [words.join(' ')];
      if (words.length > 2) names.push(words[0] + ' ' + words[words.length - 1]);
      names.some(function (text) {
        var tw = widthOf(text), gap = d.r + 3;
        var spots = [];
        if (fitsBubble(tw, d.r) && 2 * d.r - 6 >= font * 1.2) spots.push({ dx: 0, dy: font * 0.35, anchor: 'middle', inside: true });
        spots.push({ dx: gap, dy: font * 0.35, anchor: 'start' },
                   { dx: -gap, dy: font * 0.35, anchor: 'end' },
                   { dx: 0, dy: -gap - down, anchor: 'middle' },
                   { dx: 0, dy: gap + up, anchor: 'middle' });
        return spots.some(function (s) {
          var left = s.anchor === 'start' ? d.x + s.dx : s.anchor === 'end' ? d.x + s.dx - tw : d.x - tw / 2;
          var b = [left, d.y + s.dy - up, left + tw, d.y + s.dy + down];
          if (s.inside) {
            if (boxes.some(function (o) { return b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]; })) return false;
          } else if (!free(b, d)) return false;
          boxes.push(b);
          out[i] = { text: text, dx: s.dx, dy: s.dy, anchor: s.anchor };
          return true;
        });
      });
    });
    return out;
  }

  /* The person's name in the middle circle, as up to three lines that fit
     it: words are kept whole where they fit (about 14 letters a line) and a
     long double-barrelled name breaks after its hyphen. A name that needs
     more lines shows its first and last names only (the full name is the
     page's title and the chart's label). The page shrinks a line that is
     still too wide. */
  function hubLines(name) {
    var parts = [];
    String(name || '').split(/\s+/).filter(Boolean).forEach(function (w) {
      var bits = w.length > 14 ? w.replace(/-/g, '-|').split('|').filter(Boolean) : [w];
      bits.forEach(function (b) { parts.push(b); });
    });
    var lines = [];
    parts.forEach(function (w) {
      var last = lines.length - 1;
      var glue = last >= 0 && /-$/.test(lines[last]) ? '' : ' ';
      if (last >= 0 && (lines[last] + glue + w).length <= 14) lines[last] += glue + w;
      else lines.push(w);
    });
    var words = String(name || '').split(/\s+/).filter(Boolean);
    if (lines.length > 3 && words.length > 2) return hubLines(words[0] + ' ' + words[words.length - 1]);
    while (lines.length > 3) {
      var a = lines.splice(lines.length - 2, 2);
      lines.push(a[0] + (/-$/.test(a[0]) ? '' : ' ') + a[1]);
    }
    return lines;
  }

  /* The smallest a name inside the chart may be drawn on the screen, in
     CSS pixels: anything smaller is not drawn (the tip, the screen
     reader's words and the list without script name everyone). */
  var MIN_LABEL_PX = 12;

  /* The font size, in the drawing's own units, that comes out `px` CSS
     pixels tall when a drawing `wide` units across (the whole 900 unless
     given) is shown `shown` pixels wide. */
  function unitsFor(px, shown, wide) { return px * (wide || W) / Math.max(1, shown || wide || W); }

  /* Whether a name `width` units long fits across a bubble of radius `r`,
     with a little room each side. */
  function fitsBubble(width, r) { return width <= 2 * r - 6; }

  function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }

  /* "3 shared sources, 1 photograph", as the list without script says it. */
  function countsText(d) {
    var parts = [];
    if (d.s) parts.push(plural(d.s, 'shared source'));
    if (d.p) parts.push(plural(d.p, 'photograph'));
    return parts.join(', ');
  }

  /* How a bubble is related to the page's person, in words, for its tip. */
  function relText(d) { return d.rel || 'named in the same records'; }

  /* The tip's lines: the name in bold, the relationship, the counts and,
     for a bubble with no page, "No page yet". */
  function tipLines(d) {
    return { name: d.n, rel: relText(d), counts: countsText(d), nopage: d.u ? null : 'No page yet' };
  }

  /* How a bubble takes part in the page. Every bubble is reachable with
     the keyboard, so focusing one with no page still shows its tip and a
     screen reader still says its name, relationship and counts; only a
     bubble with a page is a link. */
  function bubbleAttrs(d) {
    return { tabindex: 0, role: d.u ? 'link' : 'img' };
  }

  /* Where a click or Enter on a bubble goes: its page, or nowhere. */
  function target(d) { return d.u || null; }

  /* What a screen reader says for a bubble: "Margaret Cole, wife, 3 shared
     sources". */
  function ariaLabel(d) {
    return d.n + (d.rel ? ', ' + d.rel : '') + ', ' + countsText(d) + (d.u ? '' : ', no page yet');
  }

  function draw(d3, box) {
    var holder = box.querySelector('.swarm-data');
    var chart = box.querySelector('.swarm-chart');
    if (!holder || !chart) return;
    var data;
    try { data = JSON.parse(holder.textContent); } catch (e) { return; }
    if (!data.nodes || !data.nodes.length) return;
    chart.hidden = false;
    box.querySelectorAll('.swarm-key, .swarm-size').forEach(function (el) { el.hidden = false; });

    // The layout is the same every run, so it is settled once here to size
    // the drawing. A reader who asks for less motion gets that settled
    // picture as it is; anyone else sees the same layout played out from
    // the start.
    var still = global.matchMedia && global.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var settled = layout(d3, data.nodes);
    var people = still ? settled : sized(data.nodes);
    var view = frame(settled);
    // Drawn no larger than one pixel a unit, so a wide column does not blow
    // a small family up; narrower, it takes the column's width.
    var svg = d3.select(chart).append('svg')
      .attr('viewBox', view.join(' '))
      .style('max-width', view[2] + 'px')
      .attr('role', 'group')
      .attr('aria-label', 'Who shares records with ' + data.name);
    var tip = document.createElement('div');
    tip.className = 'swarm-tip';
    tip.hidden = true;
    chart.appendChild(tip);

    svg.append('g').selectAll('circle').data(RINGS).join('circle')
      .attr('class', 'swarm-ring').attr('cx', CX).attr('cy', CY).attr('r', function (d) { return d; });
    var hub = svg.append('g').attr('class', 'swarm-hub').attr('transform', 'translate(' + CX + ',' + CY + ')');
    hub.append('circle').attr('r', HUB);
    // Names are drawn at least 12px tall on the screen, whatever width the
    // chart is shown at; one that would then not fit is left off.
    var shown = Math.min(view[2], chart.getBoundingClientRect ? chart.getBoundingClientRect().width : view[2]);
    var least = unitsFor(MIN_LABEL_PX, shown, view[2]);
    var room = HUB * 2 - 16;
    var hubSize = Math.max(13, least);
    // The whole name as it wraps, then a word a line, then the first and
    // last names, then the first name alone: the first that fits at 12px.
    var words = String(data.name || '').split(/\s+/).filter(Boolean);
    var tries = [hubLines(data.name)];
    if (words.length > 1 && words.length <= 3) tries.push(words);
    if (words.length > 2) tries.push([words[0], words[words.length - 1]]);
    if (words.length > 1) tries.push([words[0]]);
    tries.some(function (lines) {
      var hubTexts = lines.map(function (line, i) {
        return hub.append('text').attr('y', (0.35 + (i - (lines.length - 1) / 2) * 1.1) * hubSize + 'px')
          .attr('font-size', hubSize).text(line);
      });
      var widest = hubTexts.reduce(function (m, t) {
        return Math.max(m, t.node().getComputedTextLength ? t.node().getComputedTextLength() : 0);
      }, 0);
      if (widest <= room && lines.length * hubSize * 1.1 <= room) return true;
      var fit = Math.min(hubSize * room / Math.max(widest, 1), room / (lines.length * 1.1));
      if (fit < least) { hubTexts.forEach(function (t) { t.remove(); }); return false; }
      hubTexts.forEach(function (t, i) {
        t.attr('font-size', fit).attr('y', (0.35 + (i - (lines.length - 1) / 2) * 1.1) * fit + 'px');
      });
      return true;
    });

    var node = svg.append('g').selectAll('g').data(people).join('g')
      .attr('class', function (d) { return 'swarm-node swarm-' + d.g + (d.u ? '' : ' swarm-nopage'); })
      .attr('tabindex', function (d) { return bubbleAttrs(d).tabindex; })
      .attr('role', function (d) { return bubbleAttrs(d).role; })
      .attr('aria-label', ariaLabel);
    node.append('circle').attr('r', function (d) { return d.r; });
    // The names, measured in the page's own type the way the map measures
    // its place names, and placed on the settled layout, which the moving
    // one comes to rest on.
    var labelSize = least;
    var probe = svg.append('g').attr('class', 'swarm-node').attr('aria-hidden', 'true')
      .append('text').attr('font-size', labelSize);
    var widthOf = function (text) {
      probe.text(text);
      return probe.node().getComputedTextLength ? probe.node().getComputedTextLength() : text.length * labelSize * 0.6;
    };
    var spots = placeLabels(settled, labelSize, widthOf, view);
    probe.node().parentNode.remove();
    var spotOf = {};
    settled.forEach(function (d, i) { if (spots[i]) spotOf[i] = spots[i]; });
    node.each(function (d, i) {
      var s = spotOf[i];
      if (!s) return;
      d3.select(this).append('text').attr('font-size', labelSize)
        .attr('x', s.dx).attr('y', s.dy).style('text-anchor', s.anchor).text(s.text);
    });

    function show(ev, d, tapped) {
      var lines = tipLines(d);
      tip.textContent = '';
      var b = document.createElement('b');
      b.textContent = lines.name;
      tip.appendChild(b);
      var rel = document.createElement('span');
      rel.className = 'swarm-rel';
      rel.textContent = lines.rel;
      tip.appendChild(rel);
      tip.appendChild(document.createElement('br'));
      tip.appendChild(document.createTextNode(lines.counts));
      if (lines.nopage) {
        tip.appendChild(document.createElement('br'));
        var i = document.createElement('i');
        i.textContent = lines.nopage;
        tip.appendChild(i);
      }
      if (tapped && d.u) {
        tip.appendChild(document.createElement('br'));
        var again = document.createElement('i');
        again.textContent = 'Tap again to open the page';
        tip.appendChild(again);
      }
      tip.hidden = false;
      var rect = chart.getBoundingClientRect();
      var x = ev.clientX - rect.left, y = ev.clientY - rect.top;
      tip.style.left = Math.max(0, Math.min(x + 14, rect.width - 260)) + 'px';
      tip.style.top = (y + 14) + 'px';
    }
    function open(d) { var href = target(d); if (href) global.location.href = href; }
    // Under a bubble, for a reader with no pointer over it.
    function showAt(el, d, tapped) {
      var r = el.getBoundingClientRect();
      show({ clientX: r.left + r.width / 2, clientY: r.bottom }, d, tapped);
    }
    // The bubble a finger has named, and whether the last press was a finger's.
    var named = null, finger = false;
    document.addEventListener('pointerdown', function (ev) {
      finger = ev.pointerType === 'touch';
      if (named && !(ev.target.closest && ev.target.closest('.swarm-node') === named)) { named = null; tip.hidden = true; }
    }, true);
    node.on('mousemove', function (ev, d) { if (!finger) show(ev, d); })
      .on('mouseleave', function () { tip.hidden = true; })
      .on('focus', function (ev, d) { if (!finger) showAt(ev.currentTarget, d); })
      .on('blur', function () { tip.hidden = true; })
      .on('click', function (ev, d) {
        if (finger && named !== ev.currentTarget) {
          named = ev.currentTarget;
          showAt(named, d, true);
          return;
        }
        open(d);
      })
      .on('keydown', function (ev, d) {
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(d); }
      });

    function place() {
      node.attr('transform', function (d) { return 'translate(' + d.x + ',' + d.y + ')'; });
    }
    if (still) place();
    else simulation(d3, people).on('tick', place);
  }

  var api = { GROUPS: GROUPS, FLOOR: FLOOR, RINGS: RINGS, W: W, H: H, HUB: HUB,
              sized: sized, simulation: simulation, layout: layout, extent: extent, frame: frame,
              placeLabels: placeLabels, MOST_NAMES: MOST_NAMES, hubLines: hubLines,
              countsText: countsText, unitsFor: unitsFor, fitsBubble: fitsBubble,
              MIN_LABEL_PX: MIN_LABEL_PX,
              relText: relText, ariaLabel: ariaLabel, tipLines: tipLines,
              bubbleAttrs: bubbleAttrs, target: target };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;

  if (typeof document !== 'undefined' && global.d3) {
    var start = function () {
      document.querySelectorAll('[data-swarm]').forEach(function (box) { draw(global.d3, box); });
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
  }
})(typeof window !== 'undefined' ? window : this);
