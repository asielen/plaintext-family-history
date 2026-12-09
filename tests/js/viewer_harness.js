/*
 * viewer_harness.js - runs the photo pop-up (vendor/fha-popup.js) outside a
 * browser so tests/test_site_gallery_map.py can check that the keyboard
 * keeps working: after opening the last photo or the only one, after Next
 * becomes disabled while it has focus, and after a click on the picture
 * leaves focus on the page; and that the versions and the link to the
 * photo's page follow the photo shown.
 *
 *   node tests/js/viewer_harness.js
 *
 * A stand-in DOM with just what the viewer uses: elements with attributes,
 * children, focus, listeners and disabled; a document with body,
 * activeElement and its own listeners. Prints one JSON object of results.
 */
'use strict';
const path = require('path');
const popup = require(path.join(__dirname, '..', '..', 'tools', 'templates', 'vendor', 'fha-popup.js'));

class El {
  constructor(doc, tag) {
    this.doc = doc; this.tagName = tag.toUpperCase(); this.attrs = {}; this.children = [];
    this.listeners = {}; this.hidden = false; this.disabled = false; this.textContent = '';
    this.className = ''; this.parent = null;
    this.classList = { add() {}, remove() {} };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  appendChild(c) { c.parent = this; this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter(n => n !== c); c.parent = null; return c; }
  get firstChild() { return this.children[0] || null; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  removeEventListener(t, f) { this.listeners[t] = (this.listeners[t] || []).filter(g => g !== f); }
  focusable() {
    if (this.hidden || this.disabled) return false;
    if (this.tagName === 'BUTTON') return true;
    if (this.tagName === 'A') return !!this.href;
    return this.getAttribute('tabindex') !== null;
  }
  focus() { if (this.focusable()) this.doc.activeElement = this; }
  descendants() { return this.children.flatMap(c => [c].concat(c.descendants ? c.descendants() : [])); }
  querySelectorAll(sel) {
    // Only the one selector the viewer asks for.
    if (sel !== 'button, a[href]') throw new Error('unexpected selector ' + sel);
    return this.descendants().filter(n => n.tagName === 'BUTTON' || (n.tagName === 'A' && n.href));
  }
  click() { (this.listeners.click || []).forEach(f => f({ target: this })); }
}

class Doc {
  constructor() {
    this.listeners = {};
    this.body = new El(this, 'body');
    this.activeElement = this.body;
  }
  createElement(tag) { return new El(this, tag); }
  createTextNode(text) { return { text, descendants: () => [] }; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  removeEventListener(t, f) { this.listeners[t] = (this.listeners[t] || []).filter(g => g !== f); }
  key(key, shift) {
    const ev = { key, shiftKey: !!shift, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
    (this.listeners.keydown || []).slice().forEach(f => f(ev));
    return ev.defaultPrevented;
  }
}

function setup(count) {
  const doc = new Doc();
  const rows = Array.from({ length: count }, (_, i) => ({
    h: `p${i}.html`, w: `w${i}.jpg`, c: `Photo ${i}`,
    v: i === 0 ? [['Front', `w${i}.jpg`], ['Back', `b${i}.jpg`]] : undefined }));
  const v = popup.popup(doc);
  const open = (at, opts) => v.open(() => rows, at, null, opts);
  const byLabel = t => v.box.descendants().find(n => n.getAttribute && n.getAttribute('aria-label') === t);
  const byText = t => v.box.descendants().find(n => n.textContent === t);
  return { doc, v, open, byLabel, byText };
}

function focusName(doc, v) {
  const a = doc.activeElement;
  if (a === v.box) return 'viewer';
  if (a === doc.body) return 'page';
  return a.getAttribute('aria-label') || a.textContent || a.tagName;
}

const out = {};

// Opening the last of three photos: focus is on something that can hold it,
// and the arrows and Escape work.
{
  const { doc, v, open } = setup(3);
  open(2);
  out.lastFocus = focusName(doc, v);
  doc.key('ArrowLeft');
  out.lastAfterLeft = v.state().at;
  doc.key('Escape');
  out.lastClosed = !v.state().open;
}

// A one-photo gallery: nothing to step to, Escape still closes.
{
  const { doc, v, open } = setup(1);
  open(0);
  out.oneFocus = focusName(doc, v);
  out.oneFocusDisabled = !!doc.activeElement.disabled;
  doc.key('Escape');
  out.oneClosed = !v.state().open;
}

// Next pressed until it disables itself while it has focus.
{
  const { doc, v, open, byLabel } = setup(3);
  open(1);
  const next = byLabel('Next photo');
  next.focus();
  next.click();
  out.nextAt = v.state().at;
  out.nextFocus = focusName(doc, v);
  doc.key('ArrowLeft');
  out.nextAfterLeft = v.state().at;
}

// A click on the picture leaves focus on the page: the keys still work,
// and Tab goes back into the viewer.
{
  const { doc, v, open } = setup(3);
  open(1);
  doc.activeElement = doc.body;
  doc.key('ArrowRight');
  out.clickAt = v.state().at;
  doc.key('Tab');
  out.clickTab = focusName(doc, v);
  doc.key('Escape');
  out.clickClosed = !v.state().open;
  // Closed: the keys belong to the page again.
  out.closedKeyHandled = doc.key('ArrowLeft');
}

// A photo with a front and a back: a button each, the back shows on its
// press, and the link to the photo's page keeps the gallery it came from.
{
  const { v, open, byText } = setup(2);
  open(0, { title: 'Old Fairview', gallery: 'album-1' });
  out.versionButtons = ['Front', 'Back'].map(t => !!byText(t));
  byText('Back').click();
  out.backShown = v.state().version;
  out.pageLink = v.state().href;
  out.where = byText('1 of 2 · Old Fairview') ? 'named' : 'missing';
  v.close();
  open(1, { title: 'Old Fairview', gallery: 'album-1' });
  out.noVersionButtons = !byText('Front');
}

// The browser's Back button closes the pop-up and leaves the reader on the
// page; closing it with Escape or Close takes its history step off again,
// so the next Back leaves the page as it should.
{
  const win = {
    listeners: {}, pushed: 0, backs: 0,
    history: { pushState() { win.pushed += 1; }, back() { win.backs += 1; } },
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
    popstate() { (this.listeners.popstate || []).forEach(f => f({})); }
  };
  const doc = new Doc();
  const rows = [{ h: 'a.html', w: 'a.jpg' }, { h: 'b.html', w: 'b.jpg' }];
  const v = popup.popup(doc, win);
  v.open(() => rows, 0);
  doc.key('ArrowRight');
  out.historyPushedOnce = win.pushed;
  win.popstate();
  out.historyBackCloses = !v.state().open;
  out.historyBackCallsBack = win.backs;
  v.open(() => rows, 1);
  doc.key('Escape');
  out.historyEscapeBacks = win.backs;
  out.historyEscapeClosed = !v.state().open;
  win.popstate();   // the step Escape took off arrives: nothing more happens
  out.historyAfterBacks = win.backs;
  out.historyPushedTotal = win.pushed;
}

// A link followed from inside the pop-up ("See the photo's page"): the
// pop-up's step comes off first and the page opens once Back is heard, so
// Back from the photo's page returns here in one press.
{
  const win = {
    listeners: {}, pushed: 0, backs: 0, assigned: [], timers: [],
    history: { pushState() { win.pushed += 1; }, back() { win.backs += 1; } },
    location: { assign(h) { win.assigned.push(h); } },
    setTimeout(f) { win.timers.push(f); },
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
    popstate() { (this.listeners.popstate || []).forEach(f => f({})); }
  };
  const doc = new Doc();
  const rows = [{ h: 'a.html', w: 'a.jpg' }];
  const v = popup.popup(doc, win);
  const click = (target, extra) => {
    const ev = Object.assign({ target, button: 0, defaultPrevented: false,
                               preventDefault() { this.defaultPrevented = true; } }, extra || {});
    (v.box.listeners.click || []).forEach(f => f(ev));
    return ev.defaultPrevented;
  };
  v.open(() => rows, 0, null, { gallery: 'album-1' });
  const link = v.box.descendants().find(n => n.tagName === 'A' && n.href);
  out.followCtrlLeft = click(link, { ctrlKey: true });
  out.followPrevented = click(link);
  out.followClosed = !v.state().open;
  out.followBacks = win.backs;
  out.followAssignedEarly = win.assigned.length;
  win.popstate();
  out.followAssigned = win.assigned;
  win.timers.forEach(f => f());
  out.followAssignedOnce = win.assigned.length;
}

console.log(JSON.stringify(out));
