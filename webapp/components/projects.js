// Projects card: running projects, with the ones where you are on the move
// highlighted — the same shape as the conversations card.
//
// Unlike the mock data cards, this element does not read a static JSON file. It
// queries the gateway's live endpoint:
//   GET /projects  ->  { generated, mine: [...], waiting: [...] }
// which the gateway computes on demand with a SPARQL query over the "life"
// triple store. The project frontmatter (type/currentActor/expectedBy/…) is the
// single source of truth; qlever-dir's Markdown converter indexes it as triples,
// so there is no second representation to keep in sync.
//
// Two modes, like conversations.js:
//  - default: a compact dashboard card. "Your move" projects first, each with an
//    accent bar; then a short "Waiting on others" tail, capped, plus a link to
//    the dedicated page.
//  - `full` (used on projects.html): the Desk, Shelf and Bin of issue #505.
//    One list: the Desk always (the owner's move first, then an agent's); a
//    **Shelf** checkbox, remembered per device, mixes the Shelf in, subdued,
//    each row saying why it is there (waiting on X until …, paused until …,
//    done, shelved). A **Bin** button switches to the projects in the Bin,
//    with Restore and Shred (two taps — the content survives in the
//    chamber's git history). Rows swipe like the Conversations list
//    (swipe-rows.js): right shelves a Desk row or brings a Shelf row back to
//    the Desk, left bins it (all the way, or the tray), each with Undo.
//    The places come from GET /projects (`place`, `shelf_reason`, `until`)
//    and POST /projects/place; the card mode reads none of it.
//
// Degrades gracefully offline: the fetch fails, the last rendered state stays.

import {
  esc, fmtAge, isWideFrame, onFrameChange,
  viewPref, setViewPref, viewToggleHtml, VIEW_TOGGLE_CSS,
} from './base.js';
import { deviceGet, deviceSet } from './device-store.js';
import { SwipeRows, SWIPE_CSS, offerUndo, showNotice } from './swipe-rows.js';
import { fmtDay, shelfReasonText, binProposalText } from './project-places.js';

const SRC = '/projects';
// Caps for the dashboard card in the phone layout, where every row lengthens the
// scrolling page. In the wide layout the card scrolls inside its own column, so
// they are lifted there and the column shows the full picture.
const MAX_CARD_MINE = 6;
const MAX_CARD_WAITING = 3;
// The full page's Shelf checkbox, per device (device-store.js keeps the
// retinue.view.* keys, in the Android app for every endpoint).
const SHELF_PREF = 'retinue.view.projects-shelf';

const CSS = `
  :host { display: block; }
  /* Chrome-less on phones (edge-to-edge, matching the conversations region);
     a framed card again on wide screens — same breakpoint as conversations. */
  .card { padding: 2px; }
  @media (min-width: 700px) {
    .card {
      background: var(--card, #151922);
      border: 1px solid var(--line, rgba(231, 235, 242, .08));
      border-radius: var(--radius, 16px);
      padding: 14px 16px;
    }
  }
  header { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
  h2 { font-size: .82rem; font-weight: 600; letter-spacing: .04em; text-transform: uppercase;
       color: var(--muted, #8b93a3); margin: 0 0 10px; }
  time { font-size: .72rem; color: var(--muted, #8b93a3); }
  .muted { color: var(--muted, #8b93a3); margin: 4px 0; }
  .group-label { font-size: .72rem; font-weight: 600; letter-spacing: .04em;
       text-transform: uppercase; color: var(--muted, #8b93a3); margin: 14px 0 8px; }
  .group-label:first-of-type { margin-top: 2px; }
  /* Rows reflow into as many columns as fit — one in the dashboard's narrow
     projects column or on a phone (min(100%, …) collapses the track), several on
     the full projects page, where a single stretched row per project would leave
     most of a wide window empty. */
  ul { list-style: none; margin: 0; padding: 0; display: grid; align-content: start;
       grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr)); gap: 8px; }
  /* The header's view toggle (base.js) forces a single full-width column. */
  ul.as-list { grid-template-columns: minmax(0, 1fr); }
  /* Each row links to the project's own page (view, edit, discuss). Rows are
     tap targets, not prose: suppress text selection and the iOS long-press
     callout so a finger resting on a row while scrolling never starts a
     selection drag instead of the scroll. */
  li a { display: block; padding: 8px 10px; border-radius: 10px;
         background: var(--card-2, #1c2230); text-decoration: none;
         -webkit-tap-highlight-color: transparent;
         user-select: none; -webkit-user-select: none;
         -webkit-touch-callout: none; touch-action: manipulation; }
  /* Hover affordance only where a hover pointer exists — on touch screens the
     sticky :hover outline reads as the row being "selected". */
  @media (hover: hover) {
    li a:hover { outline: 1px solid var(--accent, #6ea8fe); }
  }
  /* "Your move": accent bar on the left, like an unread/active marker. */
  li.mine a { border-left: 3px solid var(--accent, #6ea8fe); }
  li.waiting a { border-left: 3px solid transparent; }
  li.waiting { opacity: .92; }
  .title { color: var(--fg, #e7ebf2); font-weight: 600; }
  .meta { display: block; color: var(--muted, #8b93a3); font-size: .8rem; margin-top: 2px; }
  .next { display: block; color: var(--fg2, #c3cad6); font-size: .84rem; margin-top: 3px; }
  .more { display: inline-block; margin-top: 12px; color: var(--accent, #6ea8fe);
       text-decoration: none; font-size: .86rem; font-weight: 600; }
  .more:hover { text-decoration: underline; }
  /* The full page (issue #505): Desk, Shelf and Bin. */
  .places { display: flex; align-items: center; gap: 14px; margin: 0 0 10px; flex-wrap: wrap;
            font-size: .84rem; color: var(--fg2, #c3cad6); }
  .places label { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
  .places button { background: none; border: 1px solid var(--line, rgba(231, 235, 242, .16));
            color: inherit; border-radius: 8px; padding: 3px 10px; font: inherit; cursor: pointer; }
  .places button[aria-pressed="true"] { background: var(--card-2, #1c2230); color: var(--fg, #e7ebf2); }
  li.swipe { border-radius: 10px; }
  li.swipe > a.row { border-radius: 10px; }
  /* Subdued: the row's content, never the row itself, which must stay
     opaque over the swipe's layers. */
  li.swipe > a.row { border-left: 3px solid transparent; }
  li.shelf > a.row > *, li.bin > a.row > * { opacity: .6; }
  li.desk.own > a.row { border-left-color: var(--accent, #6ea8fe); }
  li.desk.agent > a.row { border-left-color: var(--muted, #8b93a3); }
  .reason { display: block; color: var(--muted, #8b93a3); font-size: .78rem; margin-top: 3px; font-style: italic; }
  .proposal { display: block; color: #ffb74d; font-size: .78rem; margin-top: 3px; }
  .quick.shelve, .quick.desk, .quick.unbin, .quick-left.bin { color: #0b0d12; }
  .quick.shelve { background: #8b93a3; }
  .quick.desk, .quick.unbin { background: #4f9e63; }
  .quick-left.bin { background: #d0564f; color: #fff; }
  .tray .shelve { background: #8b93a3; }
  .tray .desk, .tray .unbin { background: #4f9e63; }
  .tray .bin { background: #d0564f; color: #fff; }
`;

function projectLi(p, cls, opts = {}) {
  const bits = [];
  if (opts.next && p.next) bits.push(`<span class="next">${esc(p.next)}</span>`);
  const meta = [];
  if (cls === 'waiting') {
    meta.push(p.waitingOn ? `Waiting on ${esc(p.waitingOn)}` : 'Waiting');
    if (p.since) meta.push(`since ${esc(fmtAge(p.since) || p.since)}`);
  } else if (p.expected) {
    meta.push(`Due ${esc(p.expected)}`);
  }
  if (meta.length) bits.push(`<span class="meta">${meta.join(' · ')}</span>`);
  const href = `/project.html?id=${encodeURIComponent(p.id || '')}`;
  return `<li class="${cls}"><a href="${esc(href)}">` +
    `<span class="title">${esc(p.title)}</span>${bits.join('')}</a></li>`;
}

// The quick actions of a row: right (data-quick), left (data-quick-left),
// and the tray's buttons, by the row's place.
const PLACE_QUICK = { desk: 'shelve', shelf: 'desk', bin: 'unbin' };
const QUICK_LABEL = { shelve: 'Shelve', desk: 'To the Desk', unbin: 'Restore', bin: 'Bin' };
const PLACE_SAID = { shelve: 'Shelved', desk: 'Back on the Desk', bin: 'Moved to the Bin',
  unbin: 'Restored', keep: 'Kept' };

function fullLi(p) {
  const place = p.place === 'shelf' || p.place === 'bin' ? p.place : 'desk';
  const who = p.actor_kind === 'agent' ? 'agent' : 'own';
  const bits = [];
  if (p.next && place !== 'bin') bits.push(`<span class="next">${esc(p.next)}</span>`);
  const meta = [];
  if (place === 'desk' && p.actor_kind === 'agent' && p.waitingOn) meta.push(`With ${esc(p.waitingOn)}`);
  if (place === 'desk' && p.expected) meta.push(`Due ${esc(p.expected)}`);
  if (place === 'bin') {
    meta.push(`In the Bin since ${esc(fmtDay(p.binned_at))}`);
    if (p.shred_at) meta.push(`shredded ${esc(fmtDay(p.shred_at))}`);
  }
  if (meta.length) bits.push(`<span class="meta">${meta.join(' · ')}</span>`);
  if (place === 'shelf') bits.push(`<span class="reason">${esc(shelfReasonText(p))}</span>`);
  if (place !== 'bin' && p.bin_proposal) bits.push(`<span class="proposal">${esc(binProposalText(p.bin_proposal))}</span>`);
  const quick = PLACE_QUICK[place];
  const act = (a, label, title, extra = '') =>
    `<button type="button" class="${a}" data-act="${a}" title="${title}"${extra}>${label}</button>`;
  const tray = place === 'bin'
    ? act('unbin', 'Restore', 'Take it out of the Bin')
      + act('delete', 'Shred', 'Deletes the file with a commit; its content stays in the chamber\'s git history',
        ' data-confirm="Shred? Stays in git history"')
    : (place === 'desk' ? act('shelve', 'Shelve', 'Onto the Shelf until you take it back, or its date comes')
      : act('desk', 'To the Desk', 'Back on the Desk'))
      + act('bin', 'Bin', 'Into the Bin: hidden, restorable, then shredded');
  const href = `/project.html?id=${encodeURIComponent(p.id || '')}`;
  return `<li class="swipe ${place} ${who}" data-id="${esc(p.id || '')}" data-quick="${quick}"`
    + (place === 'bin' ? '' : ' data-quick-left="bin"') + '>'
    + `<div class="quick ${quick}" aria-hidden="true">${QUICK_LABEL[quick]}</div>`
    + (place === 'bin' ? '' : '<div class="quick-left bin" aria-hidden="true">Bin</div>')
    + `<div class="tray">${tray}</div>`
    + `<a class="row" href="${esc(href)}" draggable="false">`
    + `<span class="title">${esc(p.title)}</span>${bits.join('')}</a></li>`;
}

class RetinueProjects extends HTMLElement {
  connectedCallback() {
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    this._last = { state: 'loading' };
    // List rows vs reflowing tiles — a per-device choice (see base.js). The
    // listener sits on the shadow root, so it survives every innerHTML swap.
    this._view = viewPref('projects');
    this.shadowRoot.addEventListener('click', (e) => {
      const el = e.target.closest('[data-setview]');
      if (!el) return;
      this._view = el.getAttribute('data-setview');
      setViewPref('projects', this._view);
      this.render(this._last);
    });
    if (this.full) {
      // The full page's places (issue #505): the Shelf checkbox, the Bin
      // view, and the rows' swipes.
      this._shelfOn = deviceGet(SHELF_PREF) === '1';
      this._binView = false;
      this._busy = false;
      this._epoch = 0;
      if (!this._swipe) {
        this._swipe = new SwipeRows(this, {
          onQuick: (id, action, el) => this._place(id, action, el),
          isBusy: () => this._busy,
        });
      }
      this.shadowRoot.addEventListener('change', (e) => {
        if (!e.target.matches || !e.target.matches('[data-shelf]')) return;
        this._shelfOn = !!e.target.checked;
        deviceSet(SHELF_PREF, this._shelfOn ? '1' : '0');
        this.load();
      });
      this.shadowRoot.addEventListener('click', (e) => {
        const bin = e.target.closest && e.target.closest('[data-binview]');
        if (bin) {
          this._binView = !this._binView;
          this._swipe.reset();
          this.load();
          return;
        }
        const btn = e.target.closest && e.target.closest('.tray [data-act]');
        if (!btn) return;
        e.preventDefault();
        e.stopPropagation();
        const el = btn.closest('.swipe');
        const id = el && el.dataset.id;
        const act = btn.getAttribute('data-act');
        if (!id) return;
        if (act === 'delete') { if (this._swipe.confirm(id, btn)) this._place(id, 'shred', el); }
        else this._place(id, act, el);
      });
    }
    this.render(this._last);
    this.load();
    // Crossing the layout breakpoint changes how many rows the card shows, so
    // re-render from the last data when it flips.
    this._offFrame = onFrameChange(() => { if (!this.full) this.render(this._last); });
  }

  disconnectedCallback() {
    if (this._offFrame) this._offFrame();
    this._offFrame = null;
    if (this._swipe) this._swipe.disconnect();
  }

  get full() { return this.hasAttribute('full'); }
  get heading() { return this.getAttribute('heading') || 'Projects'; }

  // The card reads GET /projects as it always has; the full page asks for
  // the Shelf's rest (?shelf=1) or the Bin (?bin=1) as well.
  get _src() {
    if (!this.full) return SRC;
    if (this._binView) return `${SRC}?bin=1`;
    return this._shelfOn ? `${SRC}?shelf=1` : SRC;
  }

  async load() {
    // An answer that a place change, the Shelf box or the Bin button has
    // overtaken is dropped (the full page's epoch; the card has none).
    const epoch = this._epoch;
    try {
      const res = await fetch(this._src, { cache: 'no-store' });
      if (!res.ok) throw new Error(String(res.status));
      const data = await res.json();
      if (epoch !== this._epoch) return;
      this._last = { state: 'ok', data };
      this.render(this._last);
    } catch (_err) {
      if (epoch !== this._epoch) return;
      this._last = { state: 'offline' };
      this.render(this._last);
    }
  }

  // A place change (issue #505) from a swipe or the tray: POST
  // /projects/place, the row re-placed from the answer at once, Undo offered
  // with what the change replaced; Shred (after its second tap) has none.
  async _place(id, action, el = null, { undo = null } = {}) {
    if (!id || this._busy) return;
    this._busy = true;
    if (el) el.classList.add('busy');
    let ok = false;
    try {
      const body = undo ? { id, action: 'undo', fields: undo } : { id, action };
      const res = await fetch('/projects/place', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      if (!res.ok) {
        let reason = `The server answered ${res.status}.`;
        try { const j = await res.json(); if (j && j.error) reason = j.error; } catch (_e) { /* not JSON */ }
        throw new Error(reason);
      }
      const answer = await res.json();
      ok = true;
      this._epoch += 1;
      this._swipe.reset();
      const d = (this._last && this._last.data) || {};
      const lists = ['mine', 'waiting', 'shelf', 'bin'].filter((k) => Array.isArray(d[k]));
      const item = lists.map((k) => d[k].find((x) => x.id === id)).find(Boolean);
      for (const k of lists) {
        if (action === 'shred') d[k] = d[k].filter((x) => x.id !== id);
        else d[k] = d[k].map((x) => (x.id === id ? Object.assign({}, x, answer, { previous: undefined }) : x));
      }
      this.render(this._last);
      const title = (item && item.title) || 'Project';
      if (action === 'shred') {
        showNotice(`Shredded · ${title} — its content stays in the chamber's git history`);
      } else if (!undo && answer.previous && PLACE_SAID[action]) {
        offerUndo(`${PLACE_SAID[action]} · ${title}`, () => this._place(id, action, null, { undo: answer.previous }));
      }
      this.load();
    } catch (err) {
      showNotice(`Not changed: ${(err && err.message) || 'offline'}`);
    } finally {
      this._busy = false;
      if (!ok && el) {
        el.classList.remove('busy');
        this._swipe.slide(el, 0);
      }
    }
  }

  render({ state, data }) {
    let inner = '';
    let stamp = '';
    if (state === 'loading') {
      inner = '<p class="muted">&#8230;</p>';
    } else if (state === 'offline') {
      inner = '<p class="muted">Offline &ndash; no current data.</p>';
    } else {
      inner = this.full ? this.bodyFull(data) : this.bodyCard(data);
      if (data && data.generated) stamp = `<time>${esc(fmtAge(data.generated))}</time>`;
    }
    // On the dedicated page the way home is the navigation row above the
    // component (components/nav.js) — in every state, loading and offline
    // included, since it is plain page markup.
    // A rebuild under a finger mid-swipe would drop the row it drags: it
    // waits until the finger is off (nothing here polls to bring it later).
    if (this._swipe && this._swipe.dragging) {
      clearTimeout(this._heldRender);
      this._heldRender = setTimeout(() => this.render(this._last), 250);
      return;
    }
    this.shadowRoot.innerHTML =
      `<style>${CSS}${VIEW_TOGGLE_CSS}${this.full ? SWIPE_CSS : ''}</style>` +
      `<section class="card"><header><h2>${esc(this.heading)}</h2>` +
      `${viewToggleHtml(this._view)}${stamp}</header>` +
      `<div class="content">${inner}</div></section>`;
    if (this._swipe && state === 'ok') this._swipe.wire(this.shadowRoot);
  }

  get _ulOpen() { return this._view === 'list' ? '<ul class="as-list">' : '<ul>'; }

  bodyCard(d) {
    const mine = Array.isArray(d.mine) ? d.mine : [];
    const waiting = Array.isArray(d.waiting) ? d.waiting : [];
    if (!mine.length && !waiting.length) return '<p class="muted">No running projects.</p>';
    const wide = isWideFrame();
    const out = [];
    if (mine.length) {
      out.push(`<div class="group-label">Your move</div>${this._ulOpen}` +
        mine.slice(0, wide ? mine.length : MAX_CARD_MINE)
          .map((p) => projectLi(p, 'mine', { next: true })).join('') +
        '</ul>');
    }
    if (waiting.length) {
      out.push(`<div class="group-label">Waiting on others</div>${this._ulOpen}` +
        waiting.slice(0, wide ? waiting.length : MAX_CARD_WAITING)
          .map((p) => projectLi(p, 'waiting')).join('') +
        '</ul>');
    }
    out.push('<a class="more" href="/projects.html">All projects &rarr;</a>');
    return out.join('');
  }

  // The full page: Desk · Shelf · Bin (issue #505). An item without a place
  // (a gateway from before it) counts as on the Desk.
  bodyFull(d) {
    const controls = '<div class="places">'
      + `<label><input type="checkbox" data-shelf${this._shelfOn ? ' checked' : ''}${this._binView ? ' disabled' : ''}> Shelf</label>`
      + `<button type="button" data-binview aria-pressed="${this._binView ? 'true' : 'false'}" `
      + `title="${this._binView ? 'Back to the Desk' : 'Projects in the Bin: restore or shred'}">`
      + `${this._binView ? '&larr; Desk' : '&#128465; Bin'}</button></div>`;
    const all = [];
    const seen = new Set();
    for (const k of ['mine', 'waiting', 'shelf', 'bin']) {
      for (const p of (Array.isArray(d[k]) ? d[k] : [])) {
        if (!p || seen.has(p.id)) continue;
        seen.add(p.id);
        all.push(p);
      }
    }
    const placeOf = (p) => (p.place === 'shelf' || p.place === 'bin' ? p.place : 'desk');
    if (this._binView) {
      const bin = all.filter((p) => placeOf(p) === 'bin');
      return controls + (bin.length
        ? `${this._ulOpen}${bin.map(fullLi).join('')}</ul>`
        : '<p class="muted">The Bin is empty.</p>');
    }
    const byTitle = (a, b) => String(a.title || '').localeCompare(String(b.title || ''));
    const desk = all.filter((p) => placeOf(p) === 'desk');
    const rows = [
      ...desk.filter((p) => p.actor_kind !== 'agent').sort(byTitle),
      ...desk.filter((p) => p.actor_kind === 'agent').sort(byTitle),
      ...(this._shelfOn ? all.filter((p) => placeOf(p) === 'shelf').sort(byTitle) : []),
    ];
    if (!rows.length) {
      return controls + `<p class="muted">${this._shelfOn ? 'No projects.' : 'Nothing on the Desk.'}</p>`;
    }
    return controls + `${this._ulOpen}${rows.map(fullLi).join('')}</ul>`;
  }
}
customElements.define('retinue-projects', RetinueProjects);
