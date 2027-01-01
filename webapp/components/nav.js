// The dashboard's navigation: one row at the top of every page — the home
// (the attention list), the pages beside it, the pending sends and settings,
// and the drill-downs (a chat, a project, an open thread) as well.
//
// The way home used to be a "← Back to dashboard" link at the end of each list
// page, so a long list had to be scrolled to its tail to leave it, and the
// home's own links to those pages sat at the foot of the attention list. An
// installed PWA has no browser chrome to fall back on, so this row is the way
// out of a page, not a convenience: it is the first thing on the page and
// stays pinned while a list page scrolls (the sticky placement is styles.css's,
// which owns page layout).
//
// The drill-downs used to be immersive, with no row and only a back button
// in their own bar, so a chat opened from a push was a dead end: back to the
// home, then across. They carry the row now, and their back button moved into
// it: `back` puts a ‹ at the row's start. The row does not decide where back
// goes — that differs per page (a chat opened cold goes home, a thread on the
// home closes in place) — it dispatches `retinue-back` (bubbling, composed) on
// itself, and the page listening on this element does the going. A modified
// click follows the button's href, the home, like any link.
//
//   <retinue-nav current="conversations"></retinue-nav>
//   <retinue-nav back current="conversations"></retinue-nav>   (a drill-down)
//
// `current` names the page (home · conversations · projects · contacts ·
// news · apps · sends · settings; `chats` and `threads` are old names of
// conversations); without it the page is recognised by its
// path. `back` may come and go (the thread viewer on the home sets it while a
// thread is open). Plain links, so the row works offline from the service
// worker's shell cache (the sends page is the gateway's own, so it needs the
// network). One exception: inside the Android app with a settings page of its
// own (RetinueShell/4), a plain press on the gear opens that page, which has
// the phone's settings and this instance's (components/shell.js).
//
// The tabs' order, and which are shown, are this instance's (Settings › This
// instance › Navigation; scripts/nav_layout.py). The gateway writes the
// layout in force into LAYOUT below as it serves this file, so the row needs
// no request of its own and works offline from the service worker's cache;
// served as baked (or opened off disk) it is the default.
//
// The home — the attention list, the tab labelled Zen — has a fixed address
// of its own, `/zen`. `/` is "home" in the other sense: the first visible
// tab, whichever it is. The start address, the Android shell's Home press and
// every back link that goes to `/` therefore land on the tab the user put
// first; when that is not Zen, `/` sends them on (root.js, which runs before
// the home's modules). While Zen is first its tab links to `/`, so links to
// a thread (/#conversation-…) stay a change of the hash there. With another
// tab first, an address of `/` that links to one thread or to the composer
// (only a #conversation-… or #new hash — notifications, the attention
// list and Ara's messages use them) goes to the thread's own page,
// /conversations.html, which closes back to where the user came from or to
// the first tab; one carrying another deep link (?item=, ?digest=, ?wake=1)
// is the attention list's, and goes to `/zen` with it intact.
//
// Contacts and the sends queue used to sit in an app dock at the foot of the
// home, beside the phone's own dialer, SMS, mail and map buttons. Those four
// are the Android shell's launcher bar now (they are the OS's, not Retinue's),
// and the two that are Retinue's moved here: the address book is a place you
// browse, like the chats, so it is a tab; the sends waiting for approval are
// a queue that wants action, so they are an icon one tap away, beside the gear.

import { esc } from './base.js';
// Every page carries this row, so it brings the Android shell's
// fallback with it: a wake or Home press on a page that is not the home
// goes there (components/shell.js). Its links are plain links and always go:
// a typed message, an unsaved project edit or a dictation on its way stays
// where it is, kept on the device, and is in its field again when the user
// comes back (components/drafts.js, components/dictation.js). A tap on a tab
// used to be held on such a page, with a note at the bottom asking for a
// second tap — which the phone keyboard, coming up with the note, hid along
// with the row.
import { hasShellSettingsPage, openShellSettings } from './shell.js';
import { adoptMoveUndo } from './move-undo.js';

const PAGES = [
  { id: 'home', href: '/zen', label: 'Zen', paths: ['/zen', '/', '/index.html'] },
  // One list for messenger chats, mail threads and conversations with Ara
  // (issue #505): a chat's page and a thread's are its drill-downs. `chats`
  // and `threads` are the names `current` had before, still understood.
  { id: 'conversations', href: '/chats.html', label: 'Conversations',
    paths: ['/chats.html', '/chat.html', '/conversations.html'], aliases: ['chats', 'threads'] },
  { id: 'projects', href: '/projects.html', label: 'Projects', paths: ['/projects.html', '/project.html'] },
  // The address book before News and Apps: it is browsed like the chats.
  { id: 'contacts', href: '/contacts.html', label: 'Contacts', paths: ['/contacts.html'] },
  { id: 'news', href: '/news.html', label: 'News', paths: ['/news.html'] },
  // The chambers' own apps (docs/chamber-apps.md): the list is a page of
  // the dashboard; an app opens on its own page, /apps/<chamber>/<app>/.
  { id: 'apps', href: '/apps.html', label: 'Apps', paths: ['/apps.html'] },
];

// The instance's layout, {order, hidden} — filled in by the gateway
// (scripts/nav_layout.py, inject()); null is the default.
const LAYOUT = /*__NAV_LAYOUT__*/null;

// The tabs as the layout puts them: in its order (a tab it does not name
// keeps its default place after its default predecessor, as the server
// completes it), without the hidden ones, never none. Exported for the tests.
export function arrangeTabs(layout = LAYOUT) {
  const byId = new Map(PAGES.map((p) => [p.id, p]));
  const order = [];
  for (const id of (layout && Array.isArray(layout.order) ? layout.order : [])) {
    if (byId.has(id) && !order.includes(id)) order.push(id);
  }
  PAGES.forEach((p, i) => {
    if (order.includes(p.id)) return;
    const before = PAGES.slice(0, i).map((q) => q.id).filter((id) => order.includes(id));
    order.splice(before.length ? order.indexOf(before[before.length - 1]) + 1 : 0, 0, p.id);
  });
  const hidden = new Set(layout && Array.isArray(layout.hidden) ? layout.hidden : []);
  let shown = order.filter((id) => !hidden.has(id));
  if (!shown.length) shown = order.slice(0, 1);
  // While Zen is first, `/` is the home itself, and its tab links there: the
  // threads' links (/#conversation-…, from notifications, the attention list
  // and Ara's messages) then stay a change of the hash on the home, not a
  // load of another page. With another tab first, Zen is `/zen`.
  return shown.map((id) => {
    const p = byId.get(id);
    return id === 'home' && shown[0] === 'home' ? { ...p, href: '/' } : p;
  });
}

// The page the start address opens: the first visible tab.
export function defaultPage(layout = LAYOUT) { return arrangeTabs(layout)[0]; }

// A link to one thread or to the composer: the thread page's own hashes
// (components/conversations.js), which root.js matches the same way.
const THREAD_LINK_RE = /^#(conversation-[0-9a-f]{32}|new(\?.*)?)$/;

// Where an address of `/` goes, or null to stay: nowhere while Zen is the
// first tab (`/` is then the home itself); otherwise a bare `/` to the first
// tab, a link to a thread or the composer to /conversations.html, and one
// carrying another deep link to `/zen`, with the link. The going is
// root.js's, which runs before the home's modules; this is the same rule,
// for the tests and for anyone asking.
export function rootTarget(loc, layout = LAYOUT) {
  if (!loc || (loc.pathname !== '/' && loc.pathname !== '/index.html')) return null;
  const first = defaultPage(layout);
  if (first.id === 'home') return null;
  const search = loc.search || '';
  const hash = loc.hash || '';
  if (!search && THREAD_LINK_RE.test(hash)) return `/conversations.html${hash}`;
  return search || hash ? `/zen${search}${hash}` : first.href;
}

// Whether a page of the app opened this one — so its back is a step back
// there — rather than a link from outside, a notification or a bookmark
// (back then goes home). A referrer of `/` while another tab is first is
// root.js's hop, no page the user saw: the referrer it had counts instead
// (root.js keeps it for the page it sends on to, for a few seconds).
const HOP_KEY = 'retinue-root-hop';
const HOP_MS = 30000;
let hopRef = null; // read once per page: the record is for this load only
function takeHop(loc) {
  if (hopRef !== null) return hopRef;
  hopRef = '';
  try {
    const raw = sessionStorage.getItem(HOP_KEY);
    if (raw === null) return hopRef;
    sessionStorage.removeItem(HOP_KEY);
    const hop = JSON.parse(raw);
    const fresh = hop && Math.abs(Date.now() - Number(hop.at || 0)) < HOP_MS;
    if (fresh && hop.to === loc.pathname && typeof hop.ref === 'string') hopRef = hop.ref;
  } catch (_e) { /* no record: cold */ }
  return hopRef;
}

export function openedFromApp(loc = location, referrer = document.referrer, layout = LAYOUT) {
  try {
    const here = new URL(loc.href);
    let ref = referrer || '';
    let url = ref ? new URL(ref, here) : null;
    if (url && url.origin === here.origin && (url.pathname === '/' || url.pathname === '/index.html')
        && defaultPage(layout).id !== 'home') {
      ref = takeHop(loc);
      url = ref ? new URL(ref, here) : null;
      if (url && (url.pathname === '/' || url.pathname === '/index.html')) return false;
      // Through the hop, the same path was another document (a link from one
      // thread to another): a page of the app like any other.
      return !!url && url.origin === here.origin;
    }
    return !!url && url.origin === here.origin && url.pathname !== here.pathname;
  } catch (_e) { return false; }
}


// A Bin pressed on a conversation's page leaves an Undo for the page the
// user lands on (move-undo.js). The Conversations list takes it up with a
// refresh of its own (chats.js); every other page — a project, the home,
// whichever tab comes first — offers it here, once per load.
let undoAdopted = false;
let pageshowWired = false;

// For the tests: a fresh page load, as far as this module keeps state.
export function newPageForTests() { hopRef = null; undoAdopted = false; }
function adoptUndoHere() {
  if (undoAdopted) return;
  undoAdopted = true;
  try {
    const path = location.pathname;
    if (path === '/chats.html' || path === '/conversations.html') return;
    adoptMoveUndo();
  } catch (_e) { /* no toast: the move stands */ }
}

// The icons at the right end: the outbox, then the gear.
const SENDS = { id: 'sends', href: '/sends', label: 'Pending sends', paths: ['/sends'] };
const SETTINGS = { id: 'settings', href: '/settings.html', label: 'Settings', paths: ['/settings.html'] };
// An outbox tray with its arrow leaving it — drawn rather than an emoji, so
// it takes the row's colour like the gear beside it.
const OUTBOX_SVG = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" ' +
  'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
  '<path d="M12 14V3"/><path d="M8 7l4-4 4 4"/>' +
  '<path d="M3 13h5l1.5 3h5L16 13h5v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>';

const CSS = `
  :host { display: block; }
  * { box-sizing: border-box; }
  nav { display: flex; align-items: stretch; gap: 4px;
        border-bottom: 1px solid var(--line, rgba(231, 235, 242, .08)); }
  /* Text tabs with an accent rule under the page you are on: they read as
     places, not as a filter — the segmented Active/Archived controls on the
     list pages below are filters, and two filled bars stacked would blur the
     difference. A phone narrower than the labels scrolls the row
     sideways rather than truncating a word. */
  .tabs { flex: 1; min-width: 0; display: flex; gap: 2px; overflow-x: auto;
          scrollbar-width: none; -webkit-overflow-scrolling: touch; }
  .tabs::-webkit-scrollbar { display: none; }
  a { color: var(--muted, #8b93a3); text-decoration: none; white-space: nowrap;
      -webkit-tap-highlight-color: transparent; }
  a:focus-visible { outline: 2px solid var(--accent, #6ea8fe); outline-offset: -2px; border-radius: 8px; }
  .tab { flex: 1 0 auto; text-align: center; padding: 8px 5px 9px; font-size: .86rem;
         font-weight: 500; border-bottom: 2px solid transparent; margin-bottom: -1px; }
  .tab:hover { color: var(--fg, #e7ebf2); }
  .tab[aria-current="page"] { color: var(--fg, #e7ebf2); font-weight: 650;
                              border-bottom-color: var(--accent, #6ea8fe); }
  /* The icon links at the right end — the pending sends and the gear. */
  .icon { flex: none; display: inline-flex; align-items: center; justify-content: center;
          width: 32px; font-size: 1.05rem; border-bottom: 2px solid transparent; margin-bottom: -1px; }
  .icon:hover { color: var(--accent, #6ea8fe); }
  .icon[aria-current="page"] { color: var(--fg, #e7ebf2); border-bottom-color: var(--accent, #6ea8fe); }
  /* The drill-downs' back button, at the row's start — the same round ‹ their
     own bars carried before it moved here. */
  .back { flex: none; align-self: center; width: 34px; height: 34px; margin: 0 6px 2px 0;
          border-radius: 50%; background: var(--card-2, #1c2230); color: var(--fg, #e7ebf2);
          font-size: 1.35rem; line-height: 1; display: inline-flex; align-items: center;
          justify-content: center; padding: 0 2px 2px 0; }
  .back:hover { color: var(--accent, #6ea8fe); }
  /* Wide screens have the room: the places sit together on the left instead
     of spreading across a 1600px frame. */
  @media (min-width: 700px) { .tab { flex: 0 0 auto; padding: 8px 14px 9px; } }
`;

function currentPage(attr) {
  if (attr) {
    const named = PAGES.find((p) => (p.aliases || []).includes(attr));
    return named ? named.id : attr;
  }
  const path = location.pathname;
  const hit = [...PAGES, SENDS, SETTINGS].find((p) => p.paths.includes(path));
  return hit ? hit.id : '';
}

class RetinueNav extends HTMLElement {
  static get observedAttributes() { return ['back', 'current']; }

  connectedCallback() {
    this._render();
    adoptUndoHere();
    // A step back lands on a page the browser may restore as it was left
    // (back-forward cache), without connecting anything again.
    if (!pageshowWired && typeof window !== 'undefined' && window.addEventListener) {
      pageshowWired = true;
      window.addEventListener('pageshow', (e) => { if (e && e.persisted) { undoAdopted = false; adoptUndoHere(); } });
    }
  }

  attributeChangedCallback(name, before, after) {
    if (before !== after && this.shadowRoot) this._render();
  }

  _render() {
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    const cur = currentPage(this.getAttribute('current'));
    const link = (p, cls, inner) =>
      `<a class="${cls}" href="${p.href}"${p.id === cur ? ' aria-current="page"' : ''}` +
      `${cls === 'icon' ? ` title="${p.label}" aria-label="${p.label}"` : ''}>${inner}</a>`;
    const back = this.hasAttribute('back')
      ? '<a class="back" href="/" data-back title="Back" aria-label="Back">&#8249;</a>' : '';
    this.shadowRoot.innerHTML = `<style>${CSS}</style>` +
      `<nav aria-label="Dashboard">${back}<div class="tabs">` +
      arrangeTabs().map((p) => link(p, 'tab', esc(p.label))).join('') +
      `</div>${link(SENDS, 'icon', OUTBOX_SVG)}${link(SETTINGS, 'icon', '&#9881;')}</nav>`;
    const btn = this.shadowRoot.querySelector('[data-back]');
    if (btn) btn.addEventListener('click', (e) => this._onBack(e));
    const gear = this.shadowRoot.querySelector(`a[href="${SETTINGS.href}"]`);
    if (gear) gear.addEventListener('click', (e) => this._onSettings(e));
  }

  // Inside the app with its own settings page, the gear opens that page; a
  // modified press, or a page the app cannot open, follows the link.
  _onSettings(e) {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
    if (!hasShellSettingsPage()) return;
    if (openShellSettings()) e.preventDefault();
  }

  // A plain press hands back to the page; a modified one (new tab, new
  // window) follows the link to the home, as any link would.
  _onBack(e) {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
    e.preventDefault();
    this.dispatchEvent(new CustomEvent('retinue-back', { bubbles: true, composed: true }));
  }
}

customElements.define('retinue-nav', RetinueNav);
