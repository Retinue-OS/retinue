// <retinue-companions> — the side panel of conversations with Ara about a
// conversation (issue #505): one open conversation, a cross at its top right
// that closes it to a summary line, and — once one is closed — those lines in
// a list of limited height above it, the most recently closed first. A click
// on a line makes that conversation the open one; the one that was open
// joins the list, or simply goes when nothing was said in it.
//
// The chat page has this panel built in (chat-page.js, beside its own pane
// logic); this element is the same panel for a dashboard thread, where the
// conversations are about the thread itself — "why did you propose that?",
// "why did that take so long?". Attributes:
//
//   parent    the thread id the companions are about. The panel reads
//             GET /conversations/<parent>/companion ({companion,
//             companions_closed}), mints the open one on the first question
//             (POST …/companion, as the conversation element's create-url),
//             and closes and opens with POST …/companion/close|open.
//
// The open conversation is <retinue-conversation> itself (conversation.js),
// in its actions-only bar, with the cross in its `bar-end` slot.
import './conversation.js';

const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[c]));

const CSS = `
  :host { display: flex; flex-direction: column; min-height: 0; height: 100%; }
  .closed-wrap { flex: none; }
  .closed { list-style: none; margin: 0 0 6px; padding: 0; max-height: 9.5rem; overflow-y: auto;
            border-bottom: 1px solid var(--line, rgba(231, 235, 242, .08)); }
  .row { display: flex; align-items: center; gap: 8px; width: 100%; text-align: left;
         background: transparent; border: 0; color: var(--muted, #8b93a3); font: inherit;
         font-size: .82rem; padding: 7px 4px; cursor: pointer; border-radius: 6px;
         -webkit-tap-highlight-color: transparent; }
  .row:hover, .row:focus-visible { background: rgba(110, 168, 254, .08); color: var(--text, #e7ebf2); }
  .row.unread { color: var(--text, #e7ebf2); font-weight: 600; }
  .sum { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .mark { flex: none; }
  .mark.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--accent, #6ea8fe); }
  retinue-conversation { flex: 1 1 auto; min-height: 0; }
  .who { font-weight: 650; font-size: .85rem; }
  .close { flex: none; width: 28px; height: 28px; border-radius: 50%; background: transparent;
           border: 0; color: var(--muted, #8b93a3); cursor: pointer; font: inherit; font-size: .9rem;
           padding: 0; display: inline-flex; align-items: center; justify-content: center;
           -webkit-tap-highlight-color: transparent; }
  .close:hover, .close:focus-visible { color: var(--text, #e7ebf2); }
  .close[hidden] { display: none; }
`;

export class RetinueCompanions extends HTMLElement {
  static get observedAttributes() { return ['parent']; }

  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._open = '';        // the open companion's id; '' before the first question
    this._closed = [];      // [{id, summary, unread, pending}], most recently closed first
    this._placing = false;  // a close or open is on the wire
    this._parent = '';
    this._onCreated = (e) => {
      const id = e.detail && e.detail.id;
      if (!id) return;
      this._open = String(id);
      this._refreshClose();
    };
  }

  connectedCallback() {
    this.addEventListener('retinue-created', this._onCreated);
    this._parent = this.getAttribute('parent') || '';
    this.render();
    this._load();
  }

  disconnectedCallback() {
    this.removeEventListener('retinue-created', this._onCreated);
  }

  attributeChangedCallback(name, was, now) {
    if (name !== 'parent' || was === now || !this.isConnected) return;
    this._parent = now || '';
    this._open = '';
    this._closed = [];
    this.render();
    this._load();
  }

  _base() { return `/conversations/${encodeURIComponent(this._parent)}/companion`; }

  async _load() {
    if (!this._parent) return;
    try {
      const res = await fetch(this._base());
      if (!res.ok) return;
      const doc = await res.json();
      this._open = doc.companion || '';
      this._closed = Array.isArray(doc.companions_closed) ? doc.companions_closed : [];
      this.render();
    } catch (_err) {
      // Offline: the panel stays as it is; the next open reads it again.
    }
  }

  closedHtml() {
    if (!this._closed.length) return '';
    return `<ul class="closed" aria-label="Closed conversations about this one">` +
      this._closed.map((c) => `<li><button type="button" class="row${c.unread ? ' unread' : ''}" ` +
        `data-open="${esc(c.id)}" title="Open this conversation again">` +
        `<span class="sum">${esc(c.summary || 'Conversation with Ara')}</span>` +
        (c.pending ? '<span class="mark" aria-label="Ara is working">&#8230;</span>'
          : c.unread ? '<span class="mark dot" aria-label="Unread reply"></span>' : '') +
        `</button></li>`).join('') + `</ul>`;
  }

  conversationHtml() {
    const at = this._open
      ? ` conversation-id="${esc(this._open)}"`
      : ` create-url="${esc(this._base())}"`;
    return `<retinue-conversation bar="actions" stamp="clock" placeholder="Ask Ara about this conversation …" ` +
      `no-autofocus${at}><span slot="bar-start" class="who">About this</span>` +
      `<button type="button" slot="bar-end" class="close" data-close ` +
      `title="Close this conversation: it stays above, one tap away" aria-label="Close this conversation"` +
      `${this._open ? '' : ' hidden'}>&#10005;</button></retinue-conversation>`;
  }

  render() {
    this.shadowRoot.innerHTML = `<style>${CSS}</style>` +
      `<div class="closed-wrap" data-closed-wrap>${this.closedHtml()}</div>` + this.conversationHtml();
    this._wire();
  }

  _wire() {
    const root = this.shadowRoot;
    root.querySelectorAll('[data-open]').forEach((b) =>
      b.addEventListener('click', () => this.place('open', b.getAttribute('data-open'))));
    const close = this.querySelector('[data-close]') || root.querySelector('[data-close]');
    if (close) close.addEventListener('click', () => this.place('close'));
  }

  _refreshClose() {
    const btn = this.shadowRoot.querySelector('[data-close]');
    if (btn) btn.hidden = !this._open;
  }

  _refreshClosed() {
    const wrap = this.shadowRoot.querySelector('[data-closed-wrap]');
    if (!wrap) return;
    wrap.innerHTML = this.closedHtml();
    wrap.querySelectorAll('[data-open]').forEach((b) =>
      b.addEventListener('click', () => this.place('open', b.getAttribute('data-open'))));
  }

  // The cross (close) and a click on a closed one (open). The element is
  // pointed at the open conversation — at none after a close, so the next
  // question starts a fresh one.
  async place(action, id) {
    if (this._placing || !this._parent) return;
    this._placing = true;
    try {
      const res = await fetch(`${this._base()}/${action}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(action === 'open' ? { id } : {}),
      });
      const doc = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (Array.isArray(doc.companions_closed)) this._closed = doc.companions_closed;
        this._refreshClosed();
        return;
      }
      this._open = doc.companion || '';
      this._closed = Array.isArray(doc.companions_closed) ? doc.companions_closed : [];
      this._refreshClosed();
      const el = this.shadowRoot.querySelector('retinue-conversation');
      if (el) {
        if (this._open) {
          el.removeAttribute('create-url');
          el.setAttribute('conversation-id', this._open);
        } else {
          el.setAttribute('create-url', this._base());
          el.removeAttribute('conversation-id');
        }
      }
      this._refreshClose();
    } catch (_err) {
      // Offline: nothing moved; the next press tries again.
    } finally {
      this._placing = false;
    }
  }
}

if (!customElements.get('retinue-companions')) customElements.define('retinue-companions', RetinueCompanions);
