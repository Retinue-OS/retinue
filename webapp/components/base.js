// Shared base for Retinue dashboard cards.
//
// A card fetches one JSON document (its `src` attribute), renders it inside a
// styled <section>, and degrades gracefully: it shows a relative timestamp from
// the document's `generated` field and falls back to "offline" when the fetch
// fails (the service worker still serves the last cached copy when possible).
//
// Subclasses override body(data) -> HTML string, and optionally css() -> extra
// CSS string.

import { deviceGet, deviceSet } from './device-store.js';

export function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

export function fmtAge(iso) {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return '';
  const mins = Math.round((Date.now() - t) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs} h ago`;
  return `${Math.round(hrs / 24)} d ago`;
}

// The dashboard has two layouts (see styles.css — keep this query in sync):
//  - the phone layout, where the PAGE scrolls and every card contributes its
//    full height to it, so a card must cap its list or the dashboard becomes an
//    endless scroll;
//  - the wide layout, a fixed app frame whose columns scroll internally, where a
//    card's list is bounded by its own scroll box. There a cap only wastes the
//    space it was meant to protect, so cards show everything they have.
export const WIDE_FRAME = '(min-width: 1000px) and (min-height: 480px)';

export function isWideFrame() {
  return typeof matchMedia === 'function' && matchMedia(WIDE_FRAME).matches;
}

// Run `fn` whenever the layout flips between the two modes (window resize,
// device rotation). Returns an unsubscribe function for disconnectedCallback.
export function onFrameChange(fn) {
  if (typeof matchMedia !== 'function') return () => {};
  const mq = matchMedia(WIDE_FRAME);
  const handler = () => fn(mq.matches);
  mq.addEventListener('change', handler);
  return () => mq.removeEventListener('change', handler);
}

// ── The star ──────────────────────────────────────────────────────────────────
// Starred rows first, each group in the order it came (the lists' recency).
// The one thing a star does to a list — threads, chats and a project's threads
// alike; the APIs keep their documented order and the client does this.
export function starredFirst(list) {
  const rows = Array.isArray(list) ? list : [];
  return rows.filter((r) => r && r.starred).concat(rows.filter((r) => !(r && r.starred)));
}

// ── Links from outside ────────────────────────────────────────────────────────
// A link that came from outside (a news item's, a chat attachment's) as a page
// may use it: an absolute http(s) URL with a host, or '' for none. That way it
// leads to a web page and to nothing else — never into the dashboard itself,
// as a relative reference would, and never to another kind of address. The
// gateway holds such links to the same rule (web_link in
// scripts/news_store.py).
const WEB_LINK_RE = /^https?:\/\/[^\s/?#\\]+(?:[/?#]|$)/i;
const CONTROL_RE = /[\u0000-\u001f\u007f]/;

export function webLink(url) {
  const s = typeof url === 'string' ? url.trim() : '';
  if (!WEB_LINK_RE.test(s) || CONTROL_RE.test(s)) return '';
  try {
    return new URL(s).host ? s : '';
  } catch (_err) {
    return '';
  }
}

// ── Files ─────────────────────────────────────────────────────────────────────
// Whether the gateway will serve a type with `Content-Disposition: inline`,
// i.e. that the browser shows in place instead of saving. Mirrors
// _inline_safe_essence in web-gateway.py — offering "view" for anything else
// would just download it. The exact inline-safe list, widened by audio and
// video: a player loads what it is handed and runs nothing, the same way the
// chat's media proxy treats them. A `+xml` subtype is no medium a player
// loads, so it stays a download. Kept as one predicate for the thread's file
// rows (conversation.js) and the file viewer (viewer-page.js), so the viewer
// accepts every type a row sends it.
export function isInlineSafeType(type) {
  const essence = String(type || '').split(';')[0].trim().toLowerCase();
  if (INLINE_SAFE_TYPES.has(essence)) return true;
  const slash = essence.indexOf('/');
  if (slash < 0) return false;
  const major = essence.slice(0, slash);
  const minor = essence.slice(slash + 1);
  // `xml` itself as a subtype is the XML document type, not a medium.
  return (major === 'audio' || major === 'video') && minor !== 'xml' && !minor.endsWith('+xml');
}
export const INLINE_SAFE_TYPES = new Set([
  'image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/avif',
  'application/pdf', 'text/plain',
]);

// Whether a PDF in a frame of a page (an <iframe>) shows the whole document, as
// the browser's own viewer would — what the file viewer (viewer.html) needs to
// be worth opening. Not where the browser has no PDF viewer of its own
// (navigator.pdfViewerEnabled false), and not on two systems that say they
// have one but draw no whole PDF in a frame:
//  - Android: no Android build of Chromium draws a PDF in a frame. Chrome
//    there reports no viewer, except with AndroidHandlePdfInIframe (on by
//    default on Android laptops), where the frame gets an "Open" placeholder
//    instead. Android laptops send a ChromeOS user agent, but their client
//    hints name the platform.
//  - iOS and iPadOS: WebKit draws a framed PDF as a picture of its first page
//    (UseImageDocumentForSubframePDF), and every browser there is WebKit.
//    iPadOS asks for desktop sites with a Mac user agent, so a "Macintosh"
//    with a touch screen is an iPad.
export function framesWholePdf() {
  if (typeof navigator === 'undefined') return false;
  if (navigator.pdfViewerEnabled === false) return false;
  const ua = navigator.userAgent || '';
  const platform = (navigator.userAgentData && navigator.userAgentData.platform) || '';
  if (/\bAndroid\b/.test(ua) || platform === 'Android') return false;
  const appleTouch = /\biP(?:hone|ad|od)\b/.test(ua) ||
    (/\bMacintosh\b/.test(ua) && navigator.maxTouchPoints > 1);
  return !appleTouch;
}

// ── Focus and presses ─────────────────────────────────────────────────────────
// The element that actually has focus, followed through shadow roots (every
// card and page component renders into one).
export function deepActiveElement(doc = document) {
  let el = doc.activeElement;
  while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
  return el;
}

// Whether text entry raises an on-screen keyboard: a touch-first device, where
// a focused field costs half the screen. Sending a message there puts the
// keyboard away so the thread — and the reply arriving in it — is what shows;
// with a physical keyboard the field keeps focus for the next line.
export function softKeyboard() {
  return typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
}

// The height the user can actually see: the visual viewport, which the
// on-screen keyboard shrinks on every platform (window.innerHeight does not on
// iOS, nor where the browser resizes only the visual viewport). A growing text
// field caps itself against this, so its cap leaves room for the rest of the
// frame with the keyboard up. While pinch-zoomed the visual viewport is a
// magnified crop, so the layout height stands in.
export function visibleHeight() {
  const vv = window.visualViewport;
  return vv && vv.scale === 1 ? vv.height : window.innerHeight;
}

// Input types that do not raise a keyboard: everything else is text entry.
const NON_TEXT_INPUTS = new Set(['button', 'checkbox', 'color', 'file', 'hidden', 'image',
  'radio', 'range', 'reset', 'submit']);

// Whether `el` is somewhere the user types — the one definition of "typing"
// behind the update check's reload guard and the phone keyboard detection.
export function isTextEntry(el) {
  if (!el) return false;
  if (el.tagName === 'TEXTAREA' || el.isContentEditable) return true;
  return el.tagName === 'INPUT' && !NON_TEXT_INPUTS.has((el.getAttribute('type') || 'text').toLowerCase());
}

// Call `fn` on any pointer press outside `el` (shadow-aware: composedPath sees
// through the shadow roots a press lands in). Returns an unsubscribe function.
// `capture` runs it before the pressed element's own handlers see the press.
export function onPressOutside(el, fn, { capture = false } = {}) {
  const handler = (e) => { if (!e.composedPath().includes(el)) fn(e); };
  document.addEventListener('pointerdown', handler, capture);
  return () => document.removeEventListener('pointerdown', handler, capture);
}

// ── List/cards view preference ────────────────────────────────────────────────
// Each list card (conversations, projects, news) can present its rows either as
// reflowing tiles ("cards") or as a single full-width column ("list"). The
// choice is a per-device preference, persisted per card key (in localStorage,
// or inside the Android app by the app, for every endpoint: device-store.js).
// On phones the tile grid collapses to one column anyway, so the toggle is only
// rendered in the wide layout (see VIEW_TOGGLE_CSS) — small devices keep the
// one presentation that makes sense there.
export function viewPref(key) {
  try { return deviceGet(`retinue.view.${key}`) || 'cards'; }
  catch (_e) { return 'cards'; }
}

export function setViewPref(key, view) {
  try { deviceSet(`retinue.view.${key}`, view); } catch (_e) { /* private mode */ }
}

// The header control both list cards share. Clicks carry data-setview; the
// component wires them (setViewPref + re-render). Glyphs, not words, so the
// control stays discrete next to the card heading.
export function viewToggleHtml(view) {
  const btn = (v, glyph, label) =>
    `<button type="button" class="vt${view === v ? ' on' : ''}" data-setview="${v}" ` +
    `title="${label}" aria-label="${label}" aria-pressed="${view === v}">${glyph}</button>`;
  return `<span class="viewtoggle">${btn('list', '&#9776;', 'Show as list')}` +
    `${btn('cards', '&#8862;', 'Show as cards')}</span>`;
}

export const VIEW_TOGGLE_CSS = `
  .viewtoggle { display: none; margin-left: auto; gap: 2px; }
  @media ${WIDE_FRAME} {
    .viewtoggle { display: inline-flex; }
  }
  .viewtoggle .vt { font: inherit; font-size: .78rem; line-height: 1; cursor: pointer;
    background: transparent; color: var(--muted, #8b93a3);
    border: 1px solid transparent; border-radius: 6px; padding: 3px 6px;
    -webkit-tap-highlight-color: transparent; }
  .viewtoggle .vt:hover { color: var(--fg, #e7ebf2); }
  .viewtoggle .vt.on { color: var(--accent, #6ea8fe);
    border-color: var(--line, rgba(231, 235, 242, .12)); background: var(--card-2, #1c2230); }
`;

const CARD_CSS = `
  :host { display: block; }
  .card {
    background: var(--card, #151922);
    border-radius: var(--radius, 16px);
    padding: 14px 16px;
  }
  header { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
  h2 { font-size: .82rem; font-weight: 600; letter-spacing: .04em; text-transform: uppercase;
       color: var(--muted, #8b93a3); margin: 0 0 10px; }
  time { font-size: .72rem; color: var(--muted, #8b93a3); }
  .content { color: var(--fg, #e7ebf2); }
  .muted { color: var(--muted, #8b93a3); margin: 4px 0; }
  ul.list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
  small { display: block; color: var(--muted, #8b93a3); font-size: .8rem; }
`;

export class RetinueCard extends HTMLElement {
  connectedCallback() {
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    this.renderState({ state: 'loading' });
    this.load();
  }

  get dataUrl() { return this.getAttribute('src'); }
  get heading() { return this.getAttribute('heading') || ''; }

  async load() {
    if (!this.dataUrl) { this.renderState({ state: 'ok', data: {} }); return; }
    try {
      const res = await fetch(this.dataUrl, { cache: 'no-store' });
      if (!res.ok) throw new Error(String(res.status));
      const data = await res.json();
      this.renderState({ state: 'ok', data });
    } catch (_err) {
      this.renderState({ state: 'offline' });
    }
  }

  // Override in subclasses.
  body(_data) { return ''; }
  css() { return ''; }

  renderState({ state, data }) {
    let inner;
    let stamp = '';
    if (state === 'loading') {
      inner = '<p class="muted">&#8230;</p>';
    } else if (state === 'offline') {
      inner = '<p class="muted">Offline &ndash; no current data.</p>';
    } else {
      inner = this.body(data || {});
      if (data && data.generated) stamp = `<time>${esc(fmtAge(data.generated))}</time>`;
    }
    this.shadowRoot.innerHTML =
      `<style>${CARD_CSS}${this.css()}</style>` +
      `<section class="card"><header><h2>${esc(this.heading)}</h2>${stamp}</header>` +
      `<div class="content">${inner}</div></section>`;
  }
}
