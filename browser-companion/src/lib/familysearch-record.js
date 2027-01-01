// familysearch-record.js - the pure, importable core of capturing a
// FamilySearch record: which record a page is, FamilySearch's own data for it
// (GEDCOM X, through its data service, with the signed-in session), its image,
// and what the record says about itself for filing. It also reads a tree
// person's Collaborate page (notes, discussions and comments), from the open page alone,
// and one item of FamilySearch Memories.
//
// The browser-side content.js DOES NOT import this file (it is an injected
// classic script that cannot use ES imports); it carries a copy of the block
// between `FHA-SYNC-BEGIN familysearch` / `FHA-SYNC-END familysearch`, and
// tests/test-sync.js fails if the two drift. This module is the canonical,
// tested reference - change it here first, then mirror the copy. Inside the
// block, `recordHints` and `ancDateToEdtf` are lib/ancestry-record.js's (the
// one hint rule for every site); content.js holds both blocks in one scope.
// Likewise `wvPartnerPage` is lib/wvculture-record.js's (the West Virginia
// Archives page a record's "View on wvculture.org" badge leads to).
//
// What FamilySearch exposes (verified on live pages, 2026-10):
//   - a record entry ("persona") is ark:/61903/1:1:{id}; its image is
//     ark:/61903/3:1:{id}; the image viewer opened from a record names the
//     record in its query (personArk=…1:1:{id});
//   - the pages are drawn by script, so the record is read from FamilySearch's
//     data service, as the site's own pages do, with the signed-in session
//     (the fssessionid cookie, sent as a Bearer token):
//       GET /ark:/61903/1:1:{id}   (GEDCOM X JSON)  -> the record
//       GET /ark:/61903/3:1:{id}   (GEDCOM X JSON)  -> the image's links
//       GET {its image-stream-image-dist link}      -> the full image (dist.jpg)
//   - many images are restricted to FamilySearch centers and affiliate
//     libraries: the image description has no download link, or the image
//     answers 401/403 to a signed-in session.
//
// THE LOGIN (`fsAuthHeaders`): the Bearer token is the researcher's
// FamilySearch login. It goes only to an https address on familysearch.org or
// one of its subdomains - never to an address FamilySearch's reply names
// without that check (a moved CDN, a tampered answer). It is read from whoever
// is signed in on the page at the moment of the request, passed in, and never
// stored, logged or written into anything this module returns.
//
// The network functions take `deps` - { fetch, base, token, toBase64 } - so
// tests drive every answer without a network or a login.
//
// Code map:
//   fsParseRecordPage    the record's identity from an address (record, or viewer + personArk)
//   fsParseImagePage     a bare film image (3:1, no record behind it) from an address
//   fsImageIdFromHref    an image id (3:1) named in an address
//   fsAuthHeaders        the login header, for FamilySearch https addresses only
//   fsStatusMessage      what an HTTP answer means, and what to do next
//   fsFormalToEdtf       GEDCOM X "+1957-01-07" / "A+1887" -> EDTF
//   fsOpenedPerson       the person this record entry is (by its ark), not just a principal
//   fsPartnerImageUrl    the address of the record's image at a partner archive ("View on …")
//   fsPartnerImage       that address as a page Capture can follow (FS_PARTNER_PAGES), or null
//   fsRecordFrom         the record, citation and title from FamilySearch's data
//   fsHints              recordHints over the record's own GEDCOM X facts
//   fsTitle              "{name} - {collection}", unless the human typed a title
//   fsImageLink          the full-image link in an image description
//   fsImageInfoFrom      film, image number and catalog title from the film viewer's answers
//   fsImageCitation      the citation for a bare film image
//   fsImageTitle         "{catalog title}, image {n}"
//   fsFullTextFrom       FamilySearch's own machine reading of the image, from its Full-Text panel
//   fsJson / fsRecordInfo / fsImageDescription / fsFilmData / fsImageCheck / fsImage   the data-service calls

'use strict';

const { recordHints, ancDateToEdtf } = require('./ancestry-record.js');
const { wvPartnerPage } = require('./wvculture-record.js');

// FHA-SYNC-BEGIN familysearch
const FS_HOST_RE = /(^|\.)familysearch\.org$/i;

// A FamilySearch record: ark:/61903/1:1:{id}, or the image viewer opened from
// one (ark:/61903/3:1:{image}?…personArk=…1:1:{id}) - captured as the record
// it was opened from, with this image. null for anything else.
function fsParseRecordPage(href) {
  let u;
  try {
    u = new URL(href);
  } catch (e) {
    return null;
  }
  if (!FS_HOST_RE.test(u.hostname)) return null;
  const m = /\/ark:\/61903\/1:1:([A-Z0-9-]+)/i.exec(u.pathname);
  if (m) return { fsId: m[1].toUpperCase(), viewerImageId: null };
  const img = /\/ark:\/61903\/3:1:([A-Z0-9-]+)/i.exec(u.pathname);
  if (img) {
    const p = /1:1:([A-Z0-9-]+)/i.exec(u.searchParams.get('personArk') || '');
    if (p) return { fsId: p[1].toUpperCase(), viewerImageId: img[1].toUpperCase() };
  }
  return null;
}

// A bare film image: ark:/61903/3:1:{id} with NO record behind it (no
// personArk), as reached by paging an unindexed film from the catalog. A viewer
// opened from a record is still that record (fsParseRecordPage). null for
// anything else. { imageId }.
function fsParseImagePage(href) {
  let u;
  try {
    u = new URL(href);
  } catch (e) {
    return null;
  }
  if (!FS_HOST_RE.test(u.hostname) || fsParseRecordPage(href)) return null;
  const m = /\/ark:\/61903\/3:1:([A-Z0-9-]+)/i.exec(u.pathname);
  if (!m) return null;
  let q = u.search;
  try {
    q = decodeURIComponent(q);
  } catch (e) {
    /* a stray % that is not valid encoding: read the query as it is */
  }
  // A personArk in the query, however it is written, makes it a record's image.
  if (/personArk=[^&]*1:1:[A-Z0-9-]+/i.test(q)) return null;
  return { imageId: m[1].toUpperCase() };
}

// The image (ark:/61903/3:1:{id}) an address names, in its path or query.
function fsImageIdFromHref(href) {
  let u;
  try {
    u = new URL(href);
  } catch (e) {
    return null;
  }
  if (!FS_HOST_RE.test(u.hostname)) return null;
  let query = u.search;
  try {
    query = decodeURIComponent(query);
  } catch (e) {
    /* a stray % that is not valid encoding: read the query as it is */
  }
  const m = /ark:\/61903\/3:1:([A-Z0-9-]+)/i.exec(u.pathname + query);
  return m ? m[1].toUpperCase() : null;
}

// The login header for `href` (resolved against `base`, the page's address):
// { Authorization: 'Bearer …' } only for https on familysearch.org or a
// subdomain of it, and only when someone is signed in (`token`); else {}.
function fsAuthHeaders(href, base, token) {
  let u;
  try {
    u = new URL(href, base);
  } catch (e) {
    return {};
  }
  if (u.protocol !== 'https:' || !FS_HOST_RE.test(u.hostname) || u.username || u.password) return {};
  return token ? { Authorization: 'Bearer ' + token } : {};
}

// What an HTTP answer from FamilySearch means, in words that end in what to
// do next. `what` is 'record' or 'image'; `signedIn` whether a login was sent.
// Built from the status alone: no address, header or token ever goes into it.
function fsStatusMessage(status, what, signedIn) {
  const thing = what === 'image' ? 'this image' : 'this record';
  if (status === 401 || (status === 403 && !signedIn)) {
    return 'FamilySearch asked you to sign in (HTTP ' + status + '). Sign in to FamilySearch in this tab, ' +
      'reload the page, then press Capture again';
  }
  if (status === 403) {
    return 'FamilySearch will not show ' + thing + ' here (HTTP 403): it is restricted to a FamilySearch ' +
      'center or affiliate library. It can be saved from a computer there';
  }
  if (status === 404) return 'FamilySearch has no ' + (what === 'image' ? 'image' : 'record') + ' at this address (HTTP 404) - check the page is the one you meant';
  if (status === 429) return 'FamilySearch asked us to slow down (HTTP 429). Wait a few minutes, then press Capture again';
  if (status >= 500) return 'FamilySearch is having trouble (HTTP ' + status + '). Try again in a little while';
  return 'FamilySearch answered HTTP ' + status + ' for ' + thing + '. Reload the page and press Capture again';
}

// GEDCOM X's formal date in the archive's form (EDTF): "+1957-01-07" ->
// "1957-01-07", "+1957-01" -> "1957-01", "+1957", and "A+1887" (about) ->
// "1887~". A range or open date ("+1880/+1881", "/+1900") is null: no date
// beats a wrong one.
function fsFormalToEdtf(formal) {
  const m = /^(A)?\+(\d{4})(-\d{2})?(-\d{2})?$/.exec(String(formal || '').trim());
  return m ? m[2] + (m[3] || '') + (m[4] || '') + (m[1] ? '~' : '') : null;
}

const fsTypeName = (t) => String(t || '').replace(/^.*[/#]/, '');
const fsFirstTitle = (x) => (x && x.titles && x.titles[0] && x.titles[0].value) || null;

// The person this record entry IS: the one whose persistent identifier names
// ark 1:1:{fsId}. A marriage record has two principals - the bride's entry and
// the groom's - so "the first principal" would title the bride's record with
// the groom's name (PR #214 review). Failing an identifier, the principal,
// else the first person.
function fsOpenedPerson(g, fsId) {
  const persons = (g && Array.isArray(g.persons)) ? g.persons : [];
  const want = '1:1:' + String(fsId || '').toUpperCase();
  const names = (p) => {
    const ids = (p && p.identifiers) || {};
    return [].concat(...Object.values(ids).map((v) => (Array.isArray(v) ? v : [v])))
      .map((x) => String(x || '').toUpperCase());
  };
  return (fsId && persons.find((p) => names(p).some((x) => x.indexOf(want) >= 0))) ||
    persons.find((p) => p && p.principal) || persons[0] || null;
}

function fsPersonName(p) {
  const n = p && p.names && p.names[0];
  const f = n && n.nameForms && n.nameForms[0];
  return (f && String(f.fullText || '').trim()) || null;
}

// An entry in FamilySearch's "Find a Grave Index" (collection 2221801)
// indexes one memorial. The page does not show which; the entry's data does,
// in its own ExtRecordId field. The memorial's id, when the entry is in that
// collection and names exactly one; else null.
const FS_FAG_INDEX_COLLECTION = '2221801';
function fsIndexedMemorial(g, collectionId) {
  if (collectionId !== FS_FAG_INDEX_COLLECTION) return null;
  const ids = [];
  for (const f of (g && Array.isArray(g.fields)) ? g.fields : []) {
    if (!/\/ExtRecordId$/.test(String((f && f.type) || ''))) continue;
    for (const v of (f.values || [])) {
      const t = String((v && v.text) || '').trim();
      if (/^\d{1,15}$/.test(t) && Number(t) > 0 && ids.indexOf(String(Number(t))) < 0) ids.push(String(Number(t)));
    }
  }
  return ids.length === 1 ? ids[0] : null;
}

// Some index entries have no image on FamilySearch: the image is at a partner
// archive, and the record page shows a "View on {partner}" badge instead. The
// badge's address is in the record's own data. FamilySearch's page code (read
// 2026-11-24) takes the record's image description (a DigitalArtifact source
// description: the one the opened person's first source names, else the
// first) and its `about` (else its persistent identifier); when that address
// is not on familysearch.org the image is a partner's, and "Go to {partner}"
// opens exactly that address. Same rule here: the address, or null.
const FS_ARTIFACT = 'http://gedcomx.org/DigitalArtifact';
const FS_PERSISTENT = 'http://gedcomx.org/Persistent';
function fsPartnerImageUrl(g, fsId) {
  const sds = (g && Array.isArray(g.sourceDescriptions)) ? g.sourceDescriptions : [];
  const artifacts = sds.filter((s) => s && s.resourceType === FS_ARTIFACT);
  if (!artifacts.length) return null;
  const person = fsOpenedPerson(g, fsId);
  const src = person && Array.isArray(person.sources) ? person.sources[0] : null;
  const ref = String((src && src.descriptionId) || '').replace(/^#/, '');
  const sd = (ref && artifacts.find((s) => s.id === ref)) || artifacts[0];
  const ids = (sd.identifiers && sd.identifiers[FS_PERSISTENT]) || [];
  const href = String(sd.about || (Array.isArray(ids) ? ids[0] : ids) || '').trim();
  let u;
  try {
    u = new URL(href);
  } catch (e) {
    return null;
  }
  if (u.protocol !== 'https:' && u.protocol !== 'http:') return null;
  if (FS_HOST_RE.test(u.hostname)) return null;
  return u.href;
}

// The partner archives whose image pages Capture follows from a record's
// badge, one reader each. A reader takes the badge's address and returns the
// page to fetch ({ site, archive, pageUrl, cite, … }) or null. Only archives
// seen on a live record are listed; another state archive is a second entry.
const FS_PARTNER_PAGES = [wvPartnerPage];
function fsPartnerImage(url) {
  if (!url) return null;
  for (const read of FS_PARTNER_PAGES) {
    const page = read(url);
    if (page) return page;
  }
  return null;
}

// The record from FamilySearch's data for it (`g`, GEDCOM X) and its identity
// (`ids`, from fsParseRecordPage). Everything comes from the data, not the
// page: a single-page site's title tags can still describe an earlier record.
function fsRecordFrom(g, ids) {
  const sds = (g && Array.isArray(g.sourceDescriptions)) ? g.sourceDescriptions : [];
  const about = (s) => String((s && s.about) || '');
  const persona = sds.find((s) => /ark:\/61903\/1:1:/i.test(about(s)) &&
    about(s).toUpperCase().indexOf('1:1:' + ids.fsId) >= 0) || {};
  const image = sds.find((s) => /DigitalArtifact/.test(String(s.resourceType || '')) && /3:1:/i.test(about(s)));
  const coll = sds.find((s) => /Collection/.test(String(s.resourceType || '')) && /\/collections\/\d+$/.test(about(s)));
  const rec = sds.find((s) => /\/Record$/.test(String(s.resourceType || '')));
  const imageId = (image && ((/3:1:([A-Z0-9-]+)/i.exec(about(image)) || [])[1] || '').toUpperCase()) ||
    ids.viewerImageId || null;
  const cite = persona.citations && persona.citations[0] && persona.citations[0].value;
  const partnerImageUrl = imageId ? null : fsPartnerImageUrl(g, ids.fsId);
  const collectionId = coll ? (/collections\/(\d+)$/.exec(about(coll)) || [])[1] || null : null;
  const out = {
    record: {
      fsId: ids.fsId,
      url: 'https://www.familysearch.org/ark:/61903/1:1:' + ids.fsId,
      imageId,
      recordArk: rec ? (/1:2:[A-Z0-9-]+/i.exec(about(rec)) || [])[0] || null : null,
      collectionId,
      collection: fsFirstTitle(coll),
      name: fsPersonName(fsOpenedPerson(g, ids.fsId)),
    },
    citation: cite ? String(cite).replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim() || null : null,
    title: fsFirstTitle(persona),
  };
  // The image at a partner archive (no image on FamilySearch): the badge's
  // address, and the page Capture follows when it can read that archive.
  if (partnerImageUrl) {
    out.record.partnerImageUrl = partnerImageUrl;
    const partner = fsPartnerImage(partnerImageUrl);
    if (partner) out.record.partnerImage = partner;
  }
  // A Find a Grave Index entry: the memorial it indexes (only then).
  const memorialId = fsIndexedMemorial(g, collectionId);
  if (memorialId) out.record.memorialId = memorialId;
  return out;
}

// recordHints over the record's own events: the opened person's facts (and
// the couple's, for a marriage), by GEDCOM X type ("http://gedcomx.org/Death").
function fsHints(record, g) {
  const main = fsOpenedPerson(g, record && record.fsId);
  const facts = [].concat((main && main.facts) || []);
  for (const r of (g && g.relationships) || []) {
    const ids = [r.person1, r.person2].map((x) => String((x && (x.resource || x.resourceId)) || '').replace(/^#/, ''));
    if (!main || !main.id || ids.indexOf(main.id) >= 0) facts.push(...(r.facts || []));
  }
  return recordHints((record && record.collection) || '', (word) => {
    for (const f of facts) {
      if (fsTypeName(f.type).toLowerCase() !== word.toLowerCase()) continue;
      const d = f.date || {};
      const v = fsFormalToEdtf(d.formal) || ancDateToEdtf(d.original);
      if (v) return v;
    }
    return null;
  });
}

// The bundle's title from the form's UNTOUCHED prefill: that title, unless it
// is the page's own title (`pageTitle`, the tab's - on FamilySearch often an
// earlier record's) or looks like one, or is empty; then "{name} -
// {collection}" from FamilySearch's data. A title she typed never comes here:
// the panel uses it as typed (PR #214 review).
function fsTitle(record, formTitle, pageTitle) {
  const r = record || {};
  const auto = [r.name, r.collection].filter(Boolean).join(' - ') || 'FamilySearch record ' + r.fsId;
  const typed = String(formTitle || '').trim();
  const page = String(pageTitle || '').trim();
  return !typed || typed === page || /\bFamilySearch\s*$|•/.test(typed) ? auto : typed;
}

// Where a film image sits, from the two answers FamilySearch's own film viewer
// asks for (fsFilmData): `film.imageData` names the image's film by its DGS
// number, and `film.filmData` holds the film's catalog entry (title, film
// numbers) and its images in order. The image's GEDCOM X description says
// none of this (checked on a live film image, 2026-11-22). `page.title` is the
// page's own title ("Deeds, 1785-1851; ark:/61903/3:1:…"), used for the
// catalog title only when FamilySearch's answer did not come.
// { imageId, dgs, imageNumber, imageCount, filmNumber, filmNote, catalogTitle,
// catalogUrl, arkUrl }. A value not found is null, never guessed.
function fsImageInfoFrom(imageId, film, page) {
  const id = String(imageId || '').toUpperCase();
  const f = film || {};
  const fd = f.filmData && typeof f.filmData === 'object' ? f.filmData : {};
  const text = (v) => (v == null || typeof v === 'object' ? '' : String(v).replace(/\s+/g, ' ').trim());
  const unpad = (v) => text(v).replace(/^0+(?=\d)/, '');
  const rawDgs = text((f.imageData && f.imageData.dgsNum) || fd.dgsNum);
  // The viewer pads the DGS to nine digits ("008129459"); the catalog does not.
  const dgs = /^\d+$/.test(rawDgs) ? unpad(rawDgs) : null;
  const cats = Array.isArray(fd.catalogs) ? fd.catalogs.filter((c) => c && c.data && typeof c.data === 'object') : [];
  const notesOf = (c) => (Array.isArray(c.data.film_note) ? c.data.film_note : []);
  const isOurs = (n) => !!dgs && !!n && unpad(n.digital_film_no) === dgs;
  // A film can sit under more than one catalog entry: the one that lists this film.
  const cat = cats.find((c) => notesOf(c).some(isOurs)) || cats[0] || null;
  const note = cat ? notesOf(cat).find(isOurs) || null : null;
  const fromPage = text(page && page.title).replace(/\s*;\s*ark:\/61903\/.*$/i, '')
    .replace(/\s*[|–—]\s*(?:Film\s*#.*|FamilySearch)\s*$/i, '').trim();
  const catalogId = cat && /^\/(?:[a-z]{2}\/)?search\/catalog\/(?:info\/)?([A-Za-z0-9:._-]+)$/.exec(text(cat.path));
  const images = Array.isArray(fd.images) ? fd.images : [];
  const at = images.findIndex((u) => {
    const m = /\/3:1:([A-Z0-9-]+)/i.exec(text(u));
    return !!m && m[1].toUpperCase() === id;
  });
  return {
    imageId: id,
    dgs,
    imageNumber: at >= 0 ? at + 1 : null,
    imageCount: at >= 0 ? images.length : null,
    filmNumber: (note && /^\d+$/.test(text(note.filmno)) && text(note.filmno)) || null,
    filmNote: (note && (text(note.text) || text(note.public_note))) || null,
    catalogTitle: (cat && (text(cat.data.title) || text(cat.data.display_title))) || fromPage || null,
    catalogUrl: catalogId ? 'https://www.familysearch.org/search/catalog/' + catalogId[1] : null,
    arkUrl: 'https://www.familysearch.org/ark:/61903/3:1:' + id,
  };
}

// The citation for a bare film image; a part that is not known is left out.
// `accessed` is the date text (YYYY-MM-DD).
function fsImageCitation(info, accessed) {
  const i = info || {};
  const where = 'FamilySearch (' + [i.arkUrl, accessed ? 'accessed ' + accessed : ''].filter(Boolean).join(' : ') + ')';
  const lead = i.catalogTitle ? '"' + i.catalogTitle + ',"' : '';
  const n = i.imageNumber ? 'image ' + i.imageNumber + (i.imageCount ? ' of ' + i.imageCount : '') : '';
  const from = [i.filmNumber ? 'film ' + i.filmNumber : '', i.dgs ? 'DGS ' + i.dgs : ''].filter(Boolean).join(', ');
  return [[lead, 'images,', where].filter(Boolean).join(' '), n, from ? 'citing ' + from : ''].filter(Boolean).join('; ') + '.';
}

// The panel's title for a bare film image: "{catalog title}, image {n}".
function fsImageTitle(info) {
  const i = info || {};
  const parts = [i.catalogTitle, i.imageNumber ? 'image ' + i.imageNumber : ''].filter(Boolean);
  return parts.length ? parts.join(', ') : 'FamilySearch image ' + (i.imageId || '');
}

// FamilySearch's own machine reading of the image, when the page the human has
// open shows it (the viewer's Full-Text panel, `?view=fullText`). Checked on a
// live page 2026-11-23: the page makes no data call the panel can repeat from
// a page script (its transcript service is on another host that refuses the
// page's origin), so the text is read from the panel itself, by its own
// test id. FamilySearch draws it one word to a span with no line breaks, so
// the text comes back as one run of words. Nothing is clicked or fetched: no
// panel on the page, or a panel for another image, is `{ ok: true, text: null }`,
// never a failed capture. `href` is the page's address; `imageId` the image the
// capture is of, so the text of a different image is never filed with this one.
function fsFullTextFrom(doc, href, imageId) {
  const none = { ok: true, text: null };
  const id = String(imageId || '').toUpperCase();
  const m = /\/ark:\/61903\/3:1:([A-Z0-9-]+)/i.exec(String(href || ''));
  if (!id || !m || m[1].toUpperCase() !== id) return none;
  let el = null;
  try {
    el = doc && doc.querySelector('[data-testid="full-text-transcript"]');
  } catch (e) {
    return none;
  }
  const text = el ? String(el.textContent || '').replace(/\s+/g, ' ').trim() : '';
  return { ok: true, text: text || null };
}

// The full-image link in an image description; null when there is none
// (a restricted image often has none).
function fsImageLink(j) {
  const links = (j && j.links) || {};
  const l = links['image-stream-image-dist'] || links.image;
  return l && typeof l.href === 'string' && l.href ? l.href : null;
}

// An Error in fsStatusMessage's words, saying whether its cause passes
// (`transient`: no connection, a "slow down", a failing server) and whether
// FamilySearch said slow down or busy (`slowDown`: 429/503). `status` null
// means no answer at all.
function fsFailure(message, status) {
  const e = new Error(message);
  e.transient = status == null || status === 429 || status >= 500;
  e.slowDown = status === 429 || status === 503;
  e.status = status;
  return e;
}

// One GET of FamilySearch's data service. Throws an Error with
// fsStatusMessage's words (never the token or the address). `what` is what
// she is told was refused: 'record' (the default) or 'image' (an image's
// description), so a refused image is never reported as a refused record.
// `body`, when given, makes it a POST of that JSON (the film viewer's own
// questions, fsFilmData), under the same login rule.
async function fsJson(path, accept, d, what, body) {
  const headers = Object.assign({ Accept: accept || 'application/x-gedcomx-v1+json' },
    body ? { 'Content-Type': 'application/json' } : {}, fsAuthHeaders(path, d.base, d.token));
  const init = body ? { method: 'POST', credentials: 'include', headers, body: JSON.stringify(body) }
    : { credentials: 'include', headers };
  let r;
  try {
    r = await d.fetch(new URL(path, d.base).href, init);
  } catch (e) {
    throw fsFailure('could not reach FamilySearch - check your internet connection, then press Capture again', null);
  }
  if (!r.ok) throw fsFailure(fsStatusMessage(r.status, what || 'record', !!d.token), r.status);
  if (r.status === 204) return {};
  let text;
  try {
    text = await r.text();
  } catch (e) {
    // The answer began and then broke off: a cause that passes.
    throw fsFailure('the connection to FamilySearch broke off while its answer was coming down - press Capture again', null);
  }
  try {
    return text ? JSON.parse(text) : {};
  } catch (e) {
    throw new Error('FamilySearch sent something other than ' +
      (what === 'image' ? 'the image\u2019s description' : 'its record data') +
      ' - reload the page and press Capture again');
  }
}

// The record on the page at `href`: { ok, record, citation, title, hints,
// gedcomx } or { ok:false, error }.
async function fsRecordInfo(href, d) {
  const ids = fsParseRecordPage(href);
  if (!ids) return { ok: false, error: 'this is not a FamilySearch record page' };
  try {
    const g = await fsJson('/ark:/61903/1:1:' + ids.fsId, null, d);
    const info = fsRecordFrom(g, ids);
    return Object.assign({ ok: true }, info, { hints: fsHints(info.record, g), gedcomx: g });
  } catch (e) {
    return { ok: false, error: e.message, slowDown: !!e.slowDown, transient: !!e.transient };
  }
}

// An image's description (GEDCOM X), once. The check before Capture reads it
// and hands it to fsImageCheck and fsImage rather than asking again.
async function fsImageDescription(imageId, d) {
  return fsJson('/ark:/61903/3:1:' + imageId, null, d, 'image');
}

// Which film a bare image is on, and where on it: the same two questions
// FamilySearch's own film viewer asks when it shows the image (image-data
// names the film's DGS; film-data, for that DGS, its catalog entry and its
// images in order). Checked on a live film image, 2026-11-22. Never throws:
// { imageData, filmData, error, slowDown }, a part not answered is null and
// `error` says why, so the image and its link are still saved without them.
async function fsFilmData(imageId, d) {
  const out = { imageData: null, filmData: null, error: null, slowDown: false };
  const ask = (type, args) => fsJson('/search/filmdatainfo/' + type, 'application/json', d, 'image',
    { type, args: Object.assign(args, { state: {}, locale: 'en' }) });
  try {
    out.imageData = await ask('image-data', { imageURL: 'https://familysearch.org/ark:/61903/3:1:' + imageId });
    const dgs = String((out.imageData && out.imageData.dgsNum) || '');
    if (!/^\d+$/.test(dgs)) {
      out.error = 'FamilySearch did not say which film this image is on';
      return out;
    }
    out.filmData = await ask('film-data', { dgsNum: dgs });
  } catch (e) {
    out.error = e.message;
    out.slowDown = !!e.slowDown;
  }
  return out;
}

// Before Capture: can this page's image be saved from here? Reads the image's
// description and asks for its first kilobyte, never the whole picture.
// `imageId` is the record's or the viewer's. { ok, imageId, available, reason? }.
async function fsImageCheck(imageId, d, desc) {
  if (!imageId) return { ok: true, imageId: null, available: false, reason: 'there is no image for it on FamilySearch' };
  let link;
  try {
    link = fsImageLink(desc || await fsImageDescription(imageId, d));
  } catch (e) {
    // `slowDown`: FamilySearch said slow down or busy even before Capture;
    // the owner's batch downloads take their break (PR #224 Codex 4504294846).
    return { ok: true, imageId, available: false, reason: e.message, slowDown: !!e.slowDown };
  }
  if (!link) {
    return { ok: true, imageId, available: false,
      reason: 'it is restricted: FamilySearch shows it only at a FamilySearch center or affiliate library' };
  }
  let r;
  try {
    r = await d.fetch(new URL(link, d.base).href.split('?')[0], {
      headers: Object.assign({ Accept: 'image/jpeg', Range: 'bytes=0-1023' }, fsAuthHeaders(link, d.base, d.token)),
    });
  } catch (e) {
    return { ok: true, imageId, available: false, reason: 'could not reach FamilySearch for the image' };
  }
  try {
    if (r.body && r.body.cancel) r.body.cancel();
  } catch (e) {
    /* nothing to stop */
  }
  return r.ok ? { ok: true, imageId, available: true }
    : { ok: true, imageId, available: false, reason: fsStatusMessage(r.status, 'image', !!d.token),
      slowDown: r.status === 429 || r.status === 503 };
}

// The full image behind ark:/61903/3:1:{imageId}: { ok, base64, ext,
// contentType } or { ok:false, error }.
async function fsImage(imageId, d, desc) {
  if (!imageId) return { ok: false, error: 'no image named' };
  let link;
  try {
    link = fsImageLink(desc || await fsImageDescription(imageId, d));
  } catch (e) {
    return { ok: false, error: e.message, transient: !!e.transient, slowDown: !!e.slowDown };
  }
  if (!link) {
    return { ok: false, error: 'FamilySearch offers no download of this image: it is restricted to a ' +
      'FamilySearch center or affiliate library' };
  }
  let r;
  try {
    r = await d.fetch(new URL(link, d.base).href.split('?')[0], {
      headers: Object.assign({ Accept: 'image/jpeg' }, fsAuthHeaders(link, d.base, d.token)),
    });
  } catch (e) {
    return { ok: false, transient: true, error: 'could not reach FamilySearch for the image - check your internet connection' };
  }
  if (!r.ok) {
    const f = fsFailure(fsStatusMessage(r.status, 'image', !!d.token), r.status);
    return { ok: false, error: f.message, transient: f.transient, slowDown: f.slowDown };
  }
  let blob;
  try {
    blob = await r.blob();
  } catch (e) {
    // The headers came and then the picture broke off (PR #224 Codex 4504508005).
    return { ok: false, transient: true,
      error: 'the image broke off while it was coming down from FamilySearch - press Capture again later' };
  }
  if (!/^image\//.test(blob.type || '') || blob.size < 30 * 1024) {
    return { ok: false, error: 'the image came back too small to be the full record (' +
      Math.round((blob.size || 0) / 1024) + ' KB) - use FamilySearch’s Download button and drop the file in' };
  }
  let base64;
  try {
    base64 = await d.toBase64(blob);
  } catch (e) {
    return { ok: false, transient: true, error: 'the image could not be read once it came - press Capture again later' };
  }
  return { ok: true, base64, ext: 'jpg', contentType: blob.type || 'image/jpeg' };
}

// ── a tree person's Collaborate page ──────────────────────────────────────
// What other people wrote about a tree person: notes, and discussions with
// their comments. The page is read as it stands (checked on a saved page); only
// a discussion's own "View Comments" button is pressed, at Capture, because its
// comments are not on the page before that (fsOpenComments). The class names are
// generated, so the reader goes by the page's own test ids and attributes and
// the order of its parts.

// The Collaborate page an address is: { pid, url }, or null.
function fsParseCollaboratePage(href) {
  let u;
  try {
    u = new URL(href);
  } catch (e) {
    return null;
  }
  if (!FS_HOST_RE.test(u.hostname)) return null;
  const m = /^\/(?:[a-z]{2}\/)?tree\/person\/collaborate\/([A-Z0-9]{4}-[A-Z0-9]{2,4})\/?$/i.exec(u.pathname);
  if (!m) return null;
  const pid = m[1].toUpperCase();
  return { pid, url: 'https://www.familysearch.org/tree/person/collaborate/' + pid };
}

// Every element under `root` that `pred` accepts, in page order.
function fsAll(root, pred, out) {
  const found = out || [];
  for (const c of (root && root.childNodes) || []) {
    if (c.nodeType !== 1) continue;
    if (pred(c)) found.push(c);
    fsAll(c, pred, found);
  }
  return found;
}
const fsByTest = (root, id) => fsAll(root, (e) => e.getAttribute('data-testid') === id)[0] || null;
const fsByTag = (root, tag) => fsAll(root, (e) => String(e.tagName).toUpperCase() === tag);

// An element's words with its line breaks kept; `skip` leaves a part out.
function fsWords(el, skip) {
  const raw = (n) => {
    if (n.nodeType === 3) return n.nodeValue || '';
    if (n.nodeType !== 1 || (skip && skip(n))) return '';
    return String(n.tagName).toUpperCase() === 'BR' ? '\n' : Array.from(n.childNodes || []).map(raw).join('');
  };
  return el ? raw(el).replace(/\u00a0/g, ' ').split('\n').map((l) => l.replace(/[ \t\r]+/g, ' ').trim()).join('\n')
    .replace(/\n{3,}/g, '\n\n').trim() : '';
}

// The contributor named on a note or discussion: the chip's text without the
// initial or picture drawn before it.
function fsContributor(item) {
  const chip = fsAll(item, (e) => e.getAttribute('data-gray-chip') !== null)[0];
  return fsWords(chip, (e) => e.getAttribute('data-position') === 'start') || null;
}

// How many entries a person's tab counts, "Memories (6)": { count, pid } of the
// tab `id`, whose link names a person. `count` is null when it gives no number
// (yet). Null when the page has no such tab.
function fsTabCount(doc, id, href) {
  const tab = fsByTest(doc, id);
  if (!tab) return null;
  let path = '';
  try {
    path = new URL(tab.getAttribute('href') || '', href).pathname;
  } catch (e) {
    /* no person named */
  }
  const pid = /\/([A-Z0-9]{4}-[A-Z0-9]{2,4})\/?$/i.exec(path);
  const count = fsCountIn(fsWords(tab));
  return { count, pid: pid ? pid[1].toUpperCase() : null };
}
// The number at the end of "Collaborate (1,204)", or null.
function fsCountIn(words) {
  const m = /\((\d+)\)\s*$/.exec(words.replace(/(\d)[,.\s](?=\d{3})/g, '$1'));
  return m ? Number(m[1]) : null;
}

// The parts of a list, without the lines and spaces drawn between them.
function fsListItems(list) {
  return Array.from((list && list.childNodes) || []).filter((c) => c.nodeType === 1 && fsWords(c));
}

function fsNoteFrom(item) {
  const ps = fsByTag(item, 'P').map((p) => fsWords(p)).filter(Boolean);
  if (!ps.length) return null;
  const button = fsAll(item, (e) => /^note_/.test(e.getAttribute('data-testid') || ''))[0];
  return {
    id: button ? button.getAttribute('data-testid').slice(5) : null,
    // FamilySearch fills an untitled note's title with the start of its text.
    title: ps.length > 1 ? ps[0] : null,
    text: ps.length > 1 ? ps.slice(1).join('\n\n') : ps[0],
    author: fsContributor(item),
    // "Last Changed: 4 May 2016": the day, as the page writes it.
    lastChanged: fsWords(fsByTest(item, 'attribution:last-changed')).replace(/^[^:]*:\s*/, '') || null,
  };
}

function fsDiscussionFrom(item) {
  // The first part holds the discussion itself; its comments come after it.
  const main = Array.from(item.childNodes || []).filter((c) => c.nodeType === 1)[0];
  const head = main ? fsByTag(main, 'H2')[0] : null;
  if (!head) return null;
  const part = fsCommentsPart(item);
  return {
    title: fsWords(head),
    text: fsByTag(main, 'P').map((p) => fsWords(p)).filter(Boolean).join('\n\n'),
    author: fsContributor(main),
    date: fsWords(fsAll(main, (e) => e.getAttribute('data-secondary') !== null)[0]) || null,
    // How many comments the page counts (null: it gives no number), and the
    // ones on the page. Their words are not there until they are opened.
    commentCount: part ? part.count : null,
    comments: part ? fsCommentBoxes(part.panel).map(fsCommentFrom).filter(Boolean) : [],
  };
}

// A discussion's comments: { button, count, panel, closed }. `panel` is what the
// button opens, the part after the button's own row; the page marks it inert
// while it is closed. Null when the discussion has no such button.
function fsCommentsPart(item) {
  const button = fsByTest(item, 'toggle-comments-button');
  if (!button) return null;
  const parts = Array.from(item.childNodes || []).filter((c) => c.nodeType === 1);
  const panel = parts.slice(parts.findIndex((c) => fsAll(c, (e) => e === button).length) + 1)
    .find((c) => c.getAttribute('aria-hidden') !== 'true') || null;
  const words = fsWords(button);
  return { button, count: fsCountIn(words), panel,
    closed: /^View\b/i.test(words) || (!!panel && fsAll(panel, (e) => e.getAttribute('inert') !== null).length > 0) };
}

// The comments drawn in a discussion's panel, one element each.
const fsCommentBoxes = (panel) => fsAll(panel, (e) => e.getAttribute('right-aligned') !== null);

// One comment: { text, author, date }, or null when it has no words. Its writer
// and the time stand over it; the day stands once, over all of that day's.
function fsCommentFrom(box) {
  const bubble = fsAll(box, (e) => e.getAttribute('current-is-author') !== null)[0];
  const text = fsByTag(bubble, 'P').map((p) => fsWords(p)).filter(Boolean).join('\n\n');
  if (!text) return null;
  const isTime = (w) => /^\d{1,2}[:.]\d{2}(\s*[ap]\.?m\.?)?$/i.test(w);
  const head = Array.from(box.childNodes || []).filter((c) => c.nodeType === 1)[0];
  const over = (fsAll(head, (e) => e === bubble).length ? [] : fsByTag(head, 'SPAN')).map((e) => fsWords(e)).filter(Boolean);
  const row = box.parentNode;
  const before = Array.from(row.parentNode.childNodes).filter((c) => c.nodeType === 1);
  const day = before.slice(0, before.indexOf(row)).reverse().find((c) => String(c.tagName).toUpperCase() === 'SPAN');
  return { text, author: over.find((w) => !isTime(w)) || null,
    // As the page writes them: "16 March 2019, 2:05 PM".
    date: [fsWords(day), over.find(isTime)].filter(Boolean).join(', ') || null };
}

const fsNotSaved = (d) => Math.max(0, (d.commentCount || 0) - d.comments.length);

// Open the comments of each discussion that counts some, one after another, and
// wait for them to be drawn. Only "View Comments" is pressed, once for each. One
// that shows nothing in FS_COMMENT_TRIES looks is left (its number is said as not
// saved); after two such in a row no more are opened. `d`: { click(el),
// sleep(ms), refused() }, where refused() is the HTTP status of a FamilySearch
// refusal met meanwhile: it ends the opening. Answers that status, or null.
const FS_COMMENT_TRIES = 24;
async function fsOpenComments(doc, d) {
  const pid = fsWords(fsByTest(doc, 'pid'));
  const items = () => fsListItems(fsByTest(doc, 'discussions-list'));
  let missed = 0;
  for (let i = 0; i < items().length && missed < 2; i++) {
    // Read anew each time: the page may draw the list again.
    const part = () => (fsWords(fsByTest(doc, 'pid')) === pid && items()[i] && fsCommentsPart(items()[i])) || null;
    const short = () => {
      const p = part();
      return !!p && p.count > 0 && fsCommentBoxes(p.panel).length < p.count;
    };
    if (!short()) continue;
    if (part().closed) d.click(part().button);
    for (let n = 0; n < FS_COMMENT_TRIES && short() && !d.refused(); n++) await d.sleep(500);
    if (d.refused()) return d.refused();
    missed = short() ? missed + 1 : 0;
    await d.sleep(1000);
  }
  return null;
}

// The notes and discussions on the page at `href`: { ok, record, notes,
// discussions, missing, title } or { ok:false, error }. `missing` says in
// words which entries could not be read. `nothing` is true when FamilySearch
// counts none for this person.
function fsCollaborateFrom(doc, href) {
  const page = fsParseCollaboratePage(href);
  if (!page) return { ok: false, error: 'this is not a FamilySearch Collaborate page' };
  const again = '. Wait until the page shows them, then press Capture again';
  const shown = fsWords(fsByTest(doc, 'pid')).toUpperCase();
  const name = fsWords(fsByTest(doc, 'fullName'));
  // FamilySearch changes the page without reloading it: the person drawn must
  // be the one in the address, or their notes would be filed as another's.
  // The Collaborate tab is drawn for that person too, and counts their notes and
  // discussions: "Collaborate (31)".
  const tab = fsByTest(doc, 'collaborate-tab');
  const tabPage = tab && fsParseCollaboratePage(new URL(tab.getAttribute('href') || '', href).href);
  if (shown !== page.pid || !name || !tabPage || tabPage.pid !== page.pid) {
    return { ok: false, error: 'FamilySearch has not finished showing this person’s notes and discussions' + again };
  }
  const missing = [];
  let seen = 0;
  let closedPart = '';
  const read = (word, one) => {
    const card = fsByTest(doc, 'section-card-' + word);
    const list = card && fsByTest(card, word + '-list');
    if (!list) {
      // The section's own heading button, not a note's "More" button after it.
      const heading = card && fsAll(card, (e) => e.getAttribute('aria-expanded') !== null)[0];
      if (heading && heading.getAttribute('aria-expanded') === 'false') {
        closedPart += ' The ' + word[0].toUpperCase() + word.slice(1) + ' part of the page is closed: open it.';
      }
      return [];
    }
    const items = fsListItems(list);
    const got = items.map(one).filter(Boolean);
    seen += items.length;
    if (got.length < items.length) missing.push((items.length - got.length) + ' of the ' + items.length + ' ' + word);
    return got;
  };
  const notes = read('notes', fsNoteFrom);
  const discussions = read('discussions', fsDiscussionFrom);
  // Fewer than the tab counts: still loading. Another number: the lists may be
  // the last person's, left on the page. Neither is saved as this person's.
  const count = fsCountIn(fsWords(tab));
  if (!seen && count === 0) {
    return { ok: false, nothing: true, error: 'there is nothing to save for this person: FamilySearch counts no notes or ' +
      'discussions (its tab reads “Collaborate (0)”)' };
  }
  if (seen && count !== seen) {
    return { ok: false, error: 'the page has not finished loading: its Collaborate tab ' +
      (count !== null ? 'counts ' + count + ' notes and discussions, and ' + seen + (seen === 1 ? ' is' : ' are') + ' shown'
        : 'does not say yet how many notes and discussions there are') + '.' + closedPart +
      ' Wait a moment, then try again. If it stays like this, reload the page' };
  }
  if (!notes.length && !discussions.length) {
    return { ok: false, error: 'the page shows no notes or discussions to save. If the Notes or Discussions part ' +
      'is closed, open it; if it is still loading, wait. Then press Capture again' };
  }
  return { ok: true, record: { pid: page.pid, name, url: page.url }, notes, discussions, missing,
    title: name + ' (' + page.pid + ') - FamilySearch notes and discussions' };
}

function fsCollaborateCitation(record, accessed) {
  return 'FamilySearch Family Tree, "' + record.name + ' (' + record.pid + ')," notes and discussions written by ' +
    'FamilySearch users (' + record.url + ' : accessed ' + accessed + ').';
}

// The page's notes and discussions as one text file, each with who wrote it
// and when. Comment marks are escaped, so nothing in the text can hide a part.
function fsCollaborateText(info, accessed) {
  const by = (who, when) => [who || 'Contributor not shown', when].filter(Boolean).join(', ');
  const out = ['# ' + info.record.name + ' (FamilySearch ' + info.record.pid + '): notes and discussions',
    'What FamilySearch users wrote on ' + info.record.url + ', as it read on ' + accessed +
      '. These are other people’s statements, not evidence: look for the records they name.'];
  if (info.notes.length) out.push('## Notes');
  info.notes.forEach((n, i) => {
    // A title that is only the start of the text is not said twice.
    const own = n.title && n.text.indexOf(n.title) !== 0 ? ': ' + n.title : '';
    out.push('### Note ' + (i + 1) + own, by(n.author, n.lastChanged && 'last changed ' + n.lastChanged), n.text);
  });
  if (info.discussions.length) out.push('## Discussions');
  info.discussions.forEach((d, i) => {
    out.push('### Discussion ' + (i + 1) + ': ' + d.title, by(d.author, d.date), d.text);
    d.comments.forEach((c, n) => out.push('#### Comment ' + (n + 1), by(c.author, c.date), c.text));
    const left = fsNotSaved(d);
    if (left) out.push('(' + left + (left === 1 ? ' comment' : ' comments') + ' on FamilySearch, not saved here.)');
  });
  return out.filter(Boolean).join('\n\n').replace(/<!--/g, '&lt;!--').replace(/-->/g, '--&gt;') + '\n';
}

// ── one item of FamilySearch Memories ─────────────────────────────────────
// A photo, document or other item someone shared: its file, title and
// description, where and when it is from, who added it and who is tagged.
// Opened from a person's Memories tab it lies over the list and the address
// does not change, so its number is taken from the requests the page has just
// made, and trusted only when FamilySearch's answer for that number names the
// very file the page is showing: its picture, or for a story its own words. At
// the item's own address the number is there.

// The item an address is: { memoryId, url }, or null.
function fsParseMemoryPage(href) {
  let u;
  try {
    u = new URL(href);
  } catch (e) {
    return null;
  }
  if (!FS_HOST_RE.test(u.hostname)) return null;
  const m = /^\/(?:[a-z]{2}\/)?memories\/memory\/(\d+)\/?$/i.exec(u.pathname);
  return m ? { memoryId: m[1], url: 'https://www.familysearch.org/memories/memory/' + m[1] } : null;
}

// A tree person's Memories tab, where items open over the list.
function fsIsMemoriesList(href) {
  let u;
  try {
    u = new URL(href);
  } catch (e) {
    return false;
  }
  return FS_HOST_RE.test(u.hostname) &&
    /^\/(?:[a-z]{2}\/)?tree\/person\/memories\/[A-Z0-9]{4}-[A-Z0-9]{2,4}\/?$/i.test(u.pathname);
}

// The number of the item the page last asked about, from the browser's list of
// the page's own requests ([{ name, startTime }]), or null. That list stops
// growing when it is full, so this can be an earlier item: check it.
function fsNewestMemory(entries) {
  let last = null;
  for (const e of entries || []) {
    const m = /^https:\/\/[^/]*familysearch\.org\/service\/memories\/manager\/artifacts\/(\d+)\/(?:tags|comments|albums|visits)(?:\?|$)/i
      .exec(String(e.name || ''));
    if (m && (!last || e.startTime >= last.at)) last = { id: m[1], at: e.startTime };
  }
  return last;
}
const fsLastMemoryAsked = (entries) => (fsNewestMemory(entries) || { id: null }).id;

// What the open item's panel shows: { title, description, place, date,
// contributor, fileName, stored }, null when no item is open. `stored` is
// FamilySearch's storage name for the picture, from the addresses of the
// pieces it is drawn in. A field the page marks as empty is null; `unread` names
// the ones it does not show, and `info` is false when its Info tab is not open.
// `said` is the text beside the panel (a story's own), piece by piece (fsSaid).
function fsMemoryDrawn(doc) {
  const tile = /\/deepzoomcloud\/dzpatron\/v1\/([^/?]+)\/image_files\//;
  const isPanel = (e) => String(e.tagName).toUpperCase() === 'ASIDE' && e.getAttribute('aria-label') === 'Details';
  const tiles = (root) => fsByTag(root, 'IMG').map((i) => tile.exec(i.getAttribute('src') || '')).filter(Boolean).map((m) => m[1]);
  const root = fsAll(doc, (e) => e.getAttribute('role') === 'dialog').find((e) => fsAll(e, isPanel).length || tiles(e).length) ||
    (fsAll(doc, isPanel).length ? doc : null);
  if (!root) return null;
  const all = fsAll(fsAll(root, isPanel)[0], () => true);
  const at = (label) => all.findIndex((e) => String(e.tagName).toUpperCase() === 'STRONG' && fsWords(e) === label);
  // A labelled field: the words of its box without the label.
  const field = (label) => {
    const strong = all[at(label)];
    if (!strong || fsByTag(strong.parentNode, 'EM').length) return null;
    return fsWords(strong.parentNode, (e) => e === strong || String(e.tagName).toUpperCase() === 'BUTTON') || null;
  };
  const after = (label, pred) => {
    const i = at(label);
    const el = i < 0 ? null : all.slice(i + 1).find(pred);
    return el || null;
  };
  const chip = after('Contributed By', (e) => e.getAttribute('data-gray-chip') !== null);
  const file = after('Upload File Name', (e) => String(e.tagName).toUpperCase() === 'P');
  const stored = Array.from(new Set(tiles(root)));
  const place = field('Place');
  const date = field('Date');
  const contributor = fsWords(chip, (e) => e.getAttribute('data-position') === 'start') || null;
  const markedEmpty = (label) => at(label) >= 0 && fsByTag(all[at(label)].parentNode, 'EM').length > 0;
  return {
    title: field('Title'), description: field('Description'), place, date, contributor,
    info: ['Place', 'Date', 'Contributed By'].some((label) => at(label) >= 0),
    unread: [!place && !markedEmpty('Place') && 'the place', !date && !markedEmpty('Date') && 'the date',
      !contributor && 'who added it'].filter(Boolean),
    fileName: fsWords(file) || null,
    said: fsSaid(root, isPanel),
    // Pieces of two pictures: the page is changing from one item to the next.
    stored: stored.length === 1 ? stored[0] : null,
    changing: stored.length > 1,
  };
}

// Is the item drawn the one FamilySearch describes? Only the picture proves it:
// two items may both be called scan.jpg. true, false, or null when no picture
// is drawn to tell by.
function fsMemoryIsDrawn(drawn, artifact) {
  if (drawn && drawn.changing) return false;
  if (!drawn || !drawn.stored || !artifact) return null;
  return drawn.stored === artifact.apid;
}

// A text's letters and numbers alone, to compare words however they are laid out.
function fsLetters(text) {
  return String(text || '').normalize('NFC').replace(/[^\p{L}\p{N}]+/gu, '');
}

// The pieces of text under `root`, in order: [{ node, letters }]. Left out:
// `skip`, the pop-up's own header (the title is there, twice), headings, buttons.
function fsSaid(root, skip) {
  const out = [];
  const walk = (n) => {
    if (n.nodeType === 3) {
      const letters = fsLetters(n.nodeValue);
      if (letters) out.push({ node: n, letters });
    } else if (n.nodeType === 1 && !skip(n) && !/^(?:SCRIPT|STYLE|HEADER|NAV|BUTTON|H[1-6])$/i.test(n.tagName) &&
      n.getAttribute('role') !== 'button') {
      for (const c of Array.from(n.childNodes || [])) walk(c);
    }
  };
  for (const c of Array.from(root.childNodes || [])) walk(c);
  return out;
}

// Is the text `story` (as fsLetters) the story on the page, whole? 'whole', or
// 'start' when the page shows its first 200 letters or more and no other words,
// or null. A longer story can hold this one, so what is drawn must also begin
// and end where it does: no words before or after it in the same block, nor in a
// block drawn the same way beside it (the next paragraph). Words the page draws
// in another way, such as a caption, do not count, and neither do links.
function fsStoryOnPage(story, said) {
  const shown = said.map((s) => s.letters).join('');
  const holds = new Set();
  for (const s of said) {
    const line = [];
    let n = s.node;
    for (; n && String(n.tagName).toUpperCase() !== 'A'; n = n.parentNode) line.push(n);
    if (!n) line.forEach((x) => holds.add(x));
  }
  const ownWords = (e) => Array.from(e.childNodes || []).some((c) => c.nodeType === 3 && holds.has(c));
  const alike = (a, b) => a.nodeType === 1 && a.tagName === b.tagName &&
    (a.getAttribute('class') || '') === (b.getAttribute('class') || '') &&
    (!!a.getAttribute('class') || String(a.tagName).toUpperCase() === 'P' || (ownWords(a) && ownWords(b)));
  // Do words go on beside the piece `node`, after it or before it?
  const goesOn = (node, after) => {
    for (let n = node; n && n.parentNode; n = n.parentNode) {
      const all = Array.from(n.parentNode.childNodes);
      const i = all.indexOf(n);
      if ((after ? all.slice(i + 1) : all.slice(0, i)).some((s) => holds.has(s) && (s.nodeType === 3 || alike(n, s)))) return true;
    }
    return false;
  };
  // The piece holding letter `at`, and whether `at` is its first or last.
  const pieceAt = (at) => {
    let from = 0;
    for (const s of said) {
      if (at < from + s.letters.length) return { node: s.node, first: at === from, last: at === from + s.letters.length - 1 };
      from += s.letters.length;
    }
    return null;
  };
  const lead = story.slice(0, 200);
  for (let i = shown.indexOf(lead); lead && i >= 0; i = shown.indexOf(lead, i + 1)) {
    const begin = pieceAt(i);
    if (!begin.first || goesOn(begin.node, false)) continue;
    let n = lead.length;
    while (n < story.length && shown[i + n] === story[n]) n++;
    const end = pieceAt(i + n - 1);
    if (end.last && !goesOn(end.node, true)) return n === story.length ? 'whole' : 'start';
  }
  return null;
}

// Do a story's words prove it is the one on the page? When the page shows only
// the start, or the story is a few words that could be on any page, `agrees` must
// hold too: FamilySearch's own title for this number is the one shown. The file
// name is no help: every story is called story.txt.
function fsStoryShown(text, drawn, agrees) {
  const story = fsLetters(text);
  const how = fsStoryOnPage(story, drawn.said);
  return how === 'whole' ? story.length >= 40 || !!agrees : how === 'start' && !!agrees;
}

// Is the newest item number in the list surely the last one the page asked about?
// Not when the browser's list was full: later items then left no trace. Since
// `d.requestsFrom` it has kept everything again (content.js keepMoreRequests).
function fsNewestIsSure(entries, d) {
  const list = Array.from(entries || []);
  if (list.length < (d.requestLimit || 250)) return true;
  const newest = fsNewestMemory(list);
  return !!newest && d.requestsFrom > 0 && list.length < 10000 && newest.at >= d.requestsFrom;
}

// Are the words in the panel about the item FamilySearch describes? Going from
// one item to the next, the picture can change before they do. The title and
// the file name must agree wherever both give one, and at least one must be there.
function fsPanelIsOf(drawn, artifact) {
  const words = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const pairs = [[words(drawn.title), words(artifact.title)], [words(drawn.fileName), words(artifact.originalFilename)]]
    .filter((p) => p[0] && p[1]);
  return pairs.length > 0 && pairs.every((p) => p[0] === p[1]);
}

// Has the page asked about this item and no other since it was opened? Pressing
// Next asks about the next one. A browser keeps 250 requests unless it is asked
// for more (`limit`): a list that long may have missed it, so it proves nothing.
function fsAskedOnly(entries, memoryId, limit) {
  const list = Array.from(entries || []);
  return list.length < (limit || 250) && fsLastMemoryAsked(list) === memoryId && !fsAskedOther(list, memoryId);
}
function fsAskedOther(entries, memoryId) {
  return Array.from(entries || []).some((e) => {
    const id = fsLastMemoryAsked([e]);
    return id && id !== memoryId;
  });
}

// Is the item read before the save still the one on the page? `was` is what the
// page showed then (fsMemoryInfo's `shown`).
function fsMemoryStill(doc, entries, memoryId, was) {
  const now = fsMemoryDrawn(doc);
  if (!was) return !now || !fsAskedOther(entries, memoryId);
  if (!now || now.changing || now.stored !== was.stored) return false;
  // A story read over a list: other items may have been opened before it.
  if (was.story) {
    return now.title === was.title && fsStoryShown(was.story.text, now, was.story.agrees) && fsLastMemoryAsked(entries) === memoryId;
  }
  return !!now.stored || (now.fileName === was.fileName && now.title === was.title && !fsAskedOther(entries, memoryId));
}

// At most this many tagged people are looked up (20 to a question, as the page asks).
const FS_MEMORY_TAGS = 100;

// The item open on the page at `href`: { ok, memory, tagged, people, missing,
// file, shown } or { ok:false, error }. It asks FamilySearch the questions its own
// page asks when an item opens: who is tagged, the item those tags are on, and
// whether each tagged tree person is living. `entries` as fsLastMemoryAsked,
// `d.requestLimit` how many of them the browser keeps; `d.requestsFrom`, when its
// list was full, the time since when it has kept them all (fsNewestIsSure).
async function fsMemoryInfo(doc, href, entries, d) {
  const page = fsParseMemoryPage(href);
  const drawn = fsMemoryDrawn(doc);
  const byAddress = page ? '. Reload the page, then press Capture'
    : '. Press Share on the item, copy its link, open that link in this tab, then press Capture there';
  // Opened again, the item is asked about anew, and the page then says its number.
  const reopen = page ? byAddress : '. Close the item, open it again, then press Capture. If that does not help, press Share ' +
    'on the item, copy its link, open that link in this tab, then press Capture there';
  if (!page && !fsIsMemoriesList(href)) return { ok: false, error: 'this is not a FamilySearch Memories page' };
  if (!page && !drawn) {
    return { ok: false, error: 'no item is open. Open the photo, document or story to save, then press Capture. To save ' +
      'the list itself, choose “No, the page copy is the record”' };
  }
  if (!drawn || !drawn.info) {
    return { ok: false, error: 'the page is not showing the item’s place, date and who added it, so nothing was saved. ' +
      'Click the Info tab beside the item (open its details first if they are closed), then press Capture again. ' +
      'The panel can read them only when FamilySearch is in English' };
  }
  const memoryId = page ? page.memoryId : fsLastMemoryAsked(entries);
  if (!memoryId) return { ok: false, error: 'the page does not say which item this is' + reopen };

  const list = (v) => (Array.isArray(v) ? v : []);
  const path = '/memories/orchestration/personTags/';
  const inTwenties = async (kind, ids) => {
    const got = [];
    for (let i = 0; i < ids.length; i += 20) {
      const j = await fsJson(path + kind + '/' + ids.slice(i, i + 20).join(','), 'application/json', d);
      got.push(...list(j && j.fulfilled));
    }
    return got;
  };
  let tags;
  let personas;
  let tree;
  const unique = (a) => Array.from(new Set(a.filter(Boolean)));
  const pidOf = (p) => ((list(p && p.treePersonInfo)[0] || {}).treePersonId) || null;
  try {
    const j = await fsJson('/service/memories/manager/artifacts/' + memoryId + '/tags', 'application/json', d);
    tags = list(j && j.photoTag).filter((t) => String(t.artifactId) === memoryId);
    personas = await inTwenties('personas', unique(tags.map((t) => t.personaId)).slice(0, FS_MEMORY_TAGS));
    tree = await inTwenties('treePersons', unique(personas.map(pidOf)));
  } catch (e) {
    return { ok: false, error: e.message, transient: !!e.transient, slowDown: !!e.slowDown };
  }
  const a = personas.map((p) => p.memoryArtifact).find((x) => x && String(x.id) === memoryId) || null;
  const same = fsMemoryIsDrawn(drawn, a);
  // Pressing Next can show another item than the address names. The picture
  // proves the item; at an address just opened, so does a page that has asked
  // about no other. Anything else is refused, never guessed.
  if (page && same === false) {
    return { ok: false, error: 'the page shows another item than the one in its address. Reload the page, check it is ' +
      'the item you mean, then press Capture again' };
  }
  if (drawn.changing) return { ok: false, error: 'the page is still changing to this item' + byAddress };
  const agrees = !!a && fsPanelIsOf(drawn, a);
  // A story has no picture to go by. Its words, as FamilySearch gives them for
  // this number, are its file and also the proof that it is the one on the page.
  const file = fsMemoryFileOf(memoryId, a, drawn, d.base);
  let story = null;
  let proven = same === true || !!(page && fsAskedOnly(entries, memoryId, d.requestLimit));
  if (!proven && same === null && file && file.story && !drawn.stored && (!a || agrees)) {
    if (!page && !fsNewestIsSure(entries, d)) { // an address names its own number
      return { ok: false, error: 'could not make sure which item is open: the page has asked for more than the browser ' +
        'keeps track of, so nothing was saved' + reopen };
    }
    const got = await fsMemoryStory(file, d);
    if (!got.ok) {
      return { ok: false, transient: !!got.transient, slowDown: !!got.slowDown,
        error: 'could not read this story’s words from FamilySearch, so nothing was saved: ' + got.error };
    }
    if (fsStoryShown(got.text, drawn, agrees)) story = { text: got.text, agrees };
    if (!story) {
      return { ok: false, error: 'could not make sure which item is open: the words on the page are not the ones ' +
        'FamilySearch gives for this story, so nothing was saved' + reopen };
    }
    proven = true;
    file.got = got; // read once, saved as it is
  }
  if (!proven) return { ok: false, error: 'could not make sure which item is open, so nothing was saved' + byAddress };
  if (a && !agrees) {
    return { ok: false, error: 'could not make sure the details on the page are this item’s, so nothing was saved' + byAddress };
  }
  const missing = drawn.unread.map((what) => what + ' (the page did not show it)');
  const living = new Map(tree.map((p) => [p.id, typeof p.living === 'boolean' ? p.living : null]));
  const byPersona = new Map(personas.map((p) => [p.id, p]));
  const tagged = unique(tags.map((t) => t.personaId || t.title)).map((id) => {
    const t = tags.find((x) => (x.personaId || x.title) === id);
    const pid = pidOf(byPersona.get(t.personaId));
    return { name: String(t.title || '').trim(), pid, living: living.has(pid) ? living.get(pid) : null };
  }).filter((t) => t.name);
  const words = (v) => String(v || '').trim() || null;
  const memory = {
    memoryId, url: 'https://www.familysearch.org/memories/memory/' + memoryId,
    title: a ? words(a.title) : words(drawn.title),
    description: a ? words(a.description) : words(drawn.description),
    place: words(drawn.place),
    date: words(drawn.date),
    contributor: words(drawn.contributor),
    fileName: a ? words(a.originalFilename) : words(drawn.fileName),
    mimeType: a ? words(a.mimeType) : null,
    category: a ? words(a.contentCategory) || words(a.category) : null,
    // FamilySearch's storage name, in every address of its picture: Seen It
    // knows a thumbnail by it, where the page gives no number.
    storageName: a ? words(a.apid) : drawn.stored,
  };
  return {
    ok: true, memory, tagged, missing,
    // Only someone FamilySearch says has died is offered as a name.
    people: unique(tagged.filter((t) => t.living === false).map((t) => t.name)),
    sourceDate: ancDateToEdtf(memory.date) || '',
    file,
    // Whether FamilySearch described the item: it does so only through a tag.
    described: !!a,
    // What the page showed, to check before saving that it still does.
    shown: { stored: drawn.stored, fileName: drawn.fileName, title: drawn.title, story },
  };
}

// Where the item's own file is: { url, size, download } for a picture or PDF,
// `url` from FamilySearch's description of it; { url, story: true } for a story;
// null when there is none to fetch. `download` is the address the page's own
// Download button asks. It goes by the item's number and has the file even when
// nothing is at the described address, as happens with some scanned pages.
function fsMemoryFileOf(memoryId, a, drawn, base) {
  const type = (a && a.mimeType) || '';
  const download = new URL('/memories/orchestration/download/' + memoryId, base).href;
  if (/^(image\/|application\/pdf$)/.test(type)) {
    return { url: a.originalUrl ? String(a.originalUrl) : download, size: Number(a.size) || 0, download };
  }
  const story = a ? /^text\//.test(type) || a.category === 'STORY' || a.contentCategory === 'STORY'
    : /\.txt$/i.test(drawn.fileName || '');
  return story ? { url: download, story: true } : null;
}

// Asked as the page's own Download button asks, with the login of fsAuthHeaders.
function fsAskDownload(url, d) {
  return d.fetch(url, { credentials: 'include',
    headers: Object.assign({ Accept: 'application/json' }, fsAuthHeaders(url, d.base, d.token)) });
}

// A story's words, as Download gives them: { ok, text, base64, ext, contentType }
// or { ok:false, error }.
async function fsMemoryStory(file, d) {
  let r;
  try {
    r = await fsAskDownload(file.url, d);
  } catch (e) {
    return { ok: false, transient: true, error: 'could not reach FamilySearch - check your internet connection' };
  }
  if (!r.ok) {
    const f = fsFailure(fsStatusMessage(r.status, 'record', !!d.token), r.status);
    return { ok: false, error: f.message, transient: f.transient, slowDown: f.slowDown };
  }
  try {
    const blob = await r.blob();
    const type = String(blob.type || '');
    if (!/^text\/plain\s*(?:;|$)/i.test(type)) return { ok: false, error: 'FamilySearch sent something other than the story' };
    if (!blob.size) return { ok: false, error: 'FamilySearch sent an empty story' };
    return { ok: true, text: await blob.text(), base64: await d.toBase64(blob), ext: 'txt', contentType: type };
  } catch (e) {
    return { ok: false, transient: true, error: 'the story broke off while it was coming down from FamilySearch' };
  }
}

function fsMemoryCitation(memory, accessed) {
  return (memory.title ? '"' + memory.title + '," ' : 'Untitled item, ') + 'FamilySearch Memories' +
    (memory.contributor ? ', contributed by ' + memory.contributor : '') + ' (' + memory.url + ' : accessed ' + accessed + ').';
}

// The item's file as it was uploaded: { ok, base64, ext, contentType, sizeNote }
// or { ok:false, error }. `sizeNote` is set when it is not the size stated. `file`
// is fsMemoryInfo's. Only https on familysearch.org. When nothing is at the
// described address (404), Download's address is asked, once; no other refusal
// leads there.
async function fsMemoryFile(file, d) {
  if (file.story) {
    const got = file.got || await fsMemoryStory(file, d);
    return got.ok ? { ok: true, base64: got.base64, ext: got.ext, contentType: got.contentType } : got;
  }
  let u;
  try {
    u = new URL(file.url);
  } catch (e) {
    return { ok: false, error: 'FamilySearch gave no address for the file' };
  }
  if (u.protocol !== 'https:' || u.username || u.password || !FS_HOST_RE.test(u.hostname)) {
    return { ok: false, error: 'the file is not at a FamilySearch address, so it was not fetched' };
  }
  let r;
  try {
    const described = file.url !== file.download;
    r = described ? await d.fetch(u.href, { headers: fsAuthHeaders(u.href, d.base, d.token) }) : await fsAskDownload(file.url, d);
    if (r.status === 404 && described && file.download) {
      file.url = file.download;
      r = await fsAskDownload(file.url, d);
    }
  } catch (e) {
    return { ok: false, transient: true, error: 'could not reach FamilySearch for the file - check your internet connection' };
  }
  if (!r.ok) {
    const f = fsFailure(r.status === 404 ? 'FamilySearch has no file for this item (HTTP 404)'
      : fsStatusMessage(r.status, 'image', !!d.token), r.status);
    return { ok: false, error: f.message, transient: f.transient, slowDown: f.slowDown };
  }
  try {
    const blob = await r.blob();
    const type = String(blob.type || '').split(';')[0].trim().toLowerCase();
    const ext = { 'image/jpeg': 'jpg', 'image/png': 'png', 'image/tiff': 'tif', 'image/gif': 'gif', 'image/bmp': 'bmp',
      'image/webp': 'webp', 'image/heic': 'heic', 'application/pdf': 'pdf' }[type];
    if (!ext) return { ok: false, error: 'FamilySearch sent something other than a picture or a PDF' };
    if (blob.size < 30 * 1024 && blob.size !== file.size) {
      return { ok: false, error: 'the file came back too small to be the original (' + Math.round(blob.size / 1024) + ' KB)' };
    }
    const bytes = (n) => String(n).replace(/\B(?=(\d{3})+$)/g, ',') + ' bytes';
    return { ok: true, base64: await d.toBase64(blob), ext, contentType: type,
      sizeNote: file.size && blob.size !== file.size ? 'The saved file is ' + bytes(blob.size) + ', and FamilySearch says ' +
        'the original is ' + bytes(file.size) + '. Compare it with the one on FamilySearch.' : undefined };
  } catch (e) {
    return { ok: false, transient: true, error: 'the file broke off while it was coming down from FamilySearch' };
  }
}
// FHA-SYNC-END familysearch

module.exports = {
  fsParseMemoryPage,
  fsIsMemoriesList,
  fsLastMemoryAsked,
  fsMemoryDrawn,
  fsMemoryInfo,
  fsMemoryCitation,
  fsMemoryFile,
  fsParseCollaboratePage,
  fsWords,
  fsByTest,
  fsTabCount,
  fsOpenComments,
  fsCollaborateFrom,
  fsCollaborateCitation,
  fsCollaborateText,
  fsIndexedMemorial,
  fsParseRecordPage,
  fsParseImagePage,
  fsImageInfoFrom,
  fsImageCitation,
  fsImageTitle,
  fsFullTextFrom,
  fsImageDescription,
  fsFilmData,
  fsImageIdFromHref,
  fsAuthHeaders,
  fsStatusMessage,
  fsFormalToEdtf,
  fsPartnerImageUrl,
  fsPartnerImage,
  fsRecordFrom,
  fsHints,
  fsTitle,
  fsImageLink,
  fsJson,
  fsRecordInfo,
  fsImageCheck,
  fsImage,
};
