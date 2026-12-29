// The user's rules for the Conversations page (docs/chat-rules.md): "every
// mail from X / with this subject goes to the Shelf / the Bin". A rule moves
// what it catches now (after a preview) and whatever arrives later, before
// anything rings or is sorted; a starred conversation is never moved by one.
//
//   <retinue-chat-rules></retinue-chat-rules>
//       every rule — what it catches, where it puts it, how many
//       conversations are still where it put them — with Remove and
//       "Restore what it moved", and a form to make one: kind, value, target,
//       Preview (the count, a few examples, and for a subject or domain rule
//       the conversations with people it would also catch, behind an
//       "include them" checkbox), then Create.
//
//   <retinue-chat-rules contact="<id>" contact-name="…"></retinue-chat-rules>
//       on a contact card: only the rules that concern that person
//       (`.handles` — their e-mail addresses and messenger handles — set as a
//       property), read-only with Remove, and "Shelve / Bin everything from
//       them", which opens the form as a contact rule with its preview.
//
// Live endpoints (never cached by the service worker):
//   GET  /chats/rules                     -> { rules: [rule + {moved, describe}] }
//   POST /chats/rules/preview             -> { count, examples, protected_count, … }
//   POST /chats/rules        {…, apply}   -> { rule, moved }
//   POST /chats/rules/<id>/delete         -> { removed }
//   POST /chats/rules/<id>/restore        -> { restored }

import { esc } from './base.js';
import { dictateButtonHtml, wireDictation, DICTATE_CSS } from './dictate-field.js';

export const KINDS = [
  ['sender', 'From an address or handle'],
  ['domain', 'From a domain'],
  ['contact', 'From a contact'],
  ['subject', 'Subject contains'],
  ['sender_subject', 'From an address, subject contains'],
];
const TARGET_LABEL = { shelf: 'the Shelf', bin: 'the Bin' };

// The request body of a form: {match, target, include_protected}, or
// {error} where something is missing. Values are sent as typed; the server
// normalizes (and refuses what is no address or domain, in its own words).
export function ruleBody(form) {
  const f = form || {};
  const v = (x) => String(x == null ? '' : x).trim();
  const match = {};
  switch (f.kind) {
    case 'sender': if (!v(f.sender)) return { error: 'An address or handle.' }; match.sender = v(f.sender); break;
    case 'domain': if (!v(f.domain)) return { error: 'A domain, like example.org.' }; match.domain = v(f.domain); break;
    case 'contact':
      if (!v(f.contact)) return { error: 'Pick a contact.' };
      match.contact = v(f.contact); match.messengers = Boolean(f.messengers); break;
    case 'subject': if (!v(f.subject)) return { error: 'A phrase from the subject.' }; match.subject = v(f.subject); break;
    case 'sender_subject':
      if (!v(f.sender) || !v(f.subject)) return { error: 'An address and a phrase from the subject.' };
      match.sender = v(f.sender); match.subject = v(f.subject); break;
    default: return { error: 'Pick what the rule matches.' };
  }
  if (f.target !== 'shelf' && f.target !== 'bin') return { error: 'Shelf or Bin.' };
  const body = { match, target: f.target, include_protected: Boolean(f.includeProtected) };
  if (v(f.note)) body.note = v(f.note);
  return { body };
}

// Whether a subject or domain rule: one that skips conversations with
// people unless told to include them.
export function guardedKind(kind) {
  return kind === 'subject' || kind === 'domain';
}

// The rules that concern one person: a contact rule for them, or a sender
// rule naming one of their handles.
export function rulesForContact(rules, id, handles) {
  const mine = new Set((handles || []).map((h) => String(h || '').trim().toLowerCase()).filter(Boolean));
  return (rules || []).filter((r) => {
    const m = (r && r.match) || {};
    return (id && m.contact === id) || (m.sender && mine.has(String(m.sender).toLowerCase()));
  });
}

// A rule in words, where the server gave none.
export function describeRule(r) {
  if (r && r.describe) return r.describe;
  const m = (r && r.match) || {};
  const to = TARGET_LABEL[r && r.target] || '?';
  if (m.sender && m.subject) return `mail from ${m.sender} with “${m.subject}” in the subject → ${to}`;
  if (m.sender) return `everything from ${m.sender} → ${to}`;
  if (m.domain) return `everything from @${m.domain} → ${to}`;
  if (m.contact) return `everything from a contact → ${to}`;
  if (m.subject) return `mail with “${m.subject}” in the subject → ${to}`;
  return `→ ${to}`;
}

function when(ts) {
  const d = new Date(ts);
  if (!ts || Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString([], { day: 'numeric', month: 'short' });
}

const CSS = `
  :host { display: block; }
  * { box-sizing: border-box; }
  h3 { font-size: .82rem; font-weight: 600; letter-spacing: .04em; text-transform: uppercase;
       color: var(--muted, #8b93a3); margin: 12px 0 8px; }
  .muted, .note { color: var(--muted, #8b93a3); font-size: .78rem; }
  .err { color: #ff8a8a; font-size: .85rem; margin: 6px 0; }
  .warn { color: var(--outbound, #f0b45e); font-size: .82rem; }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
  li.rule { padding: 9px 12px; border-radius: 12px; background: var(--card-2, #1c2230); display: grid; gap: 4px; }
  .what { color: var(--fg, #e7ebf2); font-size: .88rem; overflow-wrap: anywhere; }
  .meta { color: var(--muted, #8b93a3); font-size: .74rem; }
  .actions { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .btn { font: inherit; font-size: .8rem; color: var(--fg, #e7ebf2); background: var(--card, #151922);
         border: 1px solid var(--line, rgba(231, 235, 242, .12)); border-radius: 999px; padding: 5px 11px; cursor: pointer; }
  .btn.primary { background: var(--accent, #6ea8fe); color: #0b0d12; border-color: transparent; font-weight: 600; }
  .btn.danger { color: #ff8a80; }
  .btn[disabled] { opacity: .5; cursor: default; }
  .btn:focus-visible { outline: 2px solid var(--accent, #6ea8fe); outline-offset: 1px; }
  .form { margin-top: 10px; padding: 12px; border-radius: 14px; background: var(--card, #151922);
          border: 1px solid var(--line, rgba(231, 235, 242, .12)); display: grid; gap: 10px;
          grid-template-columns: minmax(0, 1fr); }
  .form > * { min-width: 0; }
  .k { font-size: .7rem; font-weight: 600; letter-spacing: .05em; text-transform: uppercase;
       color: var(--muted, #8b93a3); margin-bottom: 4px; }
  input[type=text], select { font: inherit; color: var(--fg, #e7ebf2); background: var(--card-2, #1c2230);
    border: 1px solid var(--line, rgba(231, 235, 242, .12)); border-radius: 10px; padding: 7px 10px;
    width: 100%; max-width: 100%; min-width: 0; }
  .seg { display: inline-flex; background: var(--card-2, #1c2230); border-radius: 12px; padding: 3px; gap: 2px; }
  .seg button { border: 0; background: transparent; color: var(--muted, #8b93a3); font: inherit; font-size: .82rem;
                padding: 5px 12px; border-radius: 9px; cursor: pointer; }
  .seg button.on { background: var(--accent, #6ea8fe); color: #0b0d12; font-weight: 600; }
  label.check { display: flex; gap: 8px; align-items: flex-start; font-size: .84rem; }
  .preview { padding: 10px; border-radius: 12px; background: var(--card-2, #1c2230); display: grid; gap: 6px; }
  .ex { font-size: .8rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ex .meta { margin-left: 6px; }
`;

const EMPTY_FORM = () => ({ kind: 'sender', sender: '', domain: '', contact: '', subject: '', messengers: false,
  target: 'bin', includeProtected: false, apply: true, note: '' });

class RetinueChatRules extends HTMLElement {
  static get observedAttributes() { return ['contact', 'contact-name']; }

  constructor() {
    super();
    this._rules = null;
    this._contacts = null;   // [{id, name}] for the contact select (full mode)
    this._handles = [];      // the card's person's handles (scoped mode)
    this._form = null;       // open form, or null
    this._preview = null;    // the server's preview for the form as it stands
    this._previewKey = '';   // the body it was made for
    this._busy = false;
    this._error = '';
    this._msg = '';
  }

  set handles(list) { this._handles = Array.isArray(list) ? list : []; this.render(); }
  get handles() { return this._handles; }

  get _contactId() { return this.getAttribute('contact') || ''; }

  attributeChangedCallback() { if (this.shadowRoot) this.render(); }

  connectedCallback() {
    // A host may set `handles` before this module has loaded (the contact
    // card imports it lazily): that left an own property in front of the
    // setter, taken in here.
    if (Object.prototype.hasOwnProperty.call(this, 'handles')) {
      const value = this.handles;
      delete this.handles;
      this._handles = Array.isArray(value) ? value : [];
    }
    if (!this.shadowRoot) {
      this.attachShadow({ mode: 'open' });
      this.shadowRoot.addEventListener('click', (e) => this._onClick(e));
      this.shadowRoot.addEventListener('input', (e) => this._onInput(e));
      this.shadowRoot.addEventListener('change', (e) => this._onInput(e));
    }
    this.render();
    // Once: a host that moves the element (the contact card re-slots it
    // after each of its renders) connects it again, and that is no reason
    // to ask again.
    if (this._rules === null && !this._loading) { this._loading = true; this.load(); }
  }

  async load() {
    try {
      const res = await fetch('/chats/rules', { cache: 'no-store' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      this._rules = Array.isArray(data.rules) ? data.rules : [];
      this._error = '';
    } catch (err) {
      this._error = `Could not load the rules (${String((err && err.message) || err)}).`;
    }
    this.render();
  }

  async _loadContacts() {
    if (this._contacts || this._contactId) return;
    try {
      const res = await fetch('/contacts', { cache: 'no-store' });
      const data = await res.json().catch(() => ({}));
      this._contacts = ((data && data.contacts) || []).map((c) => ({ id: c.id, name: c.name }));
    } catch (_) {
      this._contacts = [];
    }
    this.render();
  }

  _open(patch = {}) {
    this._form = { ...EMPTY_FORM(), ...patch };
    this._preview = null;
    this._previewKey = '';
    this._error = '';
    this._msg = '';
    if (this._form.kind === 'contact') this._loadContacts();
    this.render();
  }

  _onInput(e) {
    const el = e.target && e.target.closest ? e.target.closest('[data-set]') : null;
    if (!el || !this._form) return;
    const what = el.getAttribute('data-set');
    const f = this._form;
    if (what === 'kind') { f.kind = el.value; if (f.kind === 'contact') this._loadContacts(); this.render(); return; }
    if (what === 'messengers' || what === 'include' || what === 'apply') {
      const key = { messengers: 'messengers', include: 'includeProtected', apply: 'apply' }[what];
      f[key] = Boolean(el.checked);
      if (what === 'include') return;   // the preview stands; Create sends it
      if (what === 'messengers') this.render();
      return;
    }
    if (what in f) f[what] = el.value;
    if (e.type === 'change' && what === 'contact') this.render();
  }

  _onClick(e) {
    const el = e.target && e.target.closest ? e.target.closest('[data-act]') : null;
    if (!el) return;
    const act = el.getAttribute('data-act');
    const id = el.getAttribute('data-id');
    if (this._busy) return;
    switch (act) {
      case 'new': this._open(); break;
      case 'from-contact':
        this._open({ kind: 'contact', contact: this._contactId, target: el.getAttribute('data-v') || 'bin' });
        this._doPreview();
        break;
      case 'cancel': this._form = null; this._preview = null; this._error = ''; this.render(); break;
      case 'target': if (this._form) { this._form.target = el.getAttribute('data-v'); this.render(); } break;
      case 'preview': this._doPreview(); break;
      case 'create': this._create(); break;
      case 'remove': this._post(`/chats/rules/${encodeURIComponent(id)}/delete`, 'The rule is removed; nothing was moved back.'); break;
      case 'restore': this._post(`/chats/rules/${encodeURIComponent(id)}/restore`, null); break;
      default: break;
    }
  }

  async _doPreview() {
    const got = ruleBody(this._form);
    if (got.error) { this._error = got.error; this.render(); return; }
    this._busy = true;
    this._error = '';
    this.render();
    try {
      const res = await fetch('/chats/rules/preview', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(got.body),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      this._preview = data;
      this._previewKey = JSON.stringify({ ...got.body, include_protected: false });
    } catch (err) {
      this._preview = null;
      this._error = `No preview (${String((err && err.message) || err)}).`;
    } finally {
      this._busy = false;
      this.render();
    }
  }

  // Create needs a preview of the rule as it stands now: change the value
  // and the preview has to be made again.
  _previewFresh() {
    const got = ruleBody(this._form);
    return Boolean(this._preview && !got.error
      && JSON.stringify({ ...got.body, include_protected: false }) === this._previewKey);
  }

  async _create() {
    if (!this._previewFresh()) { this._doPreview(); return; }
    const { body } = ruleBody(this._form);
    body.apply = Boolean(this._form.apply);
    this._busy = true;
    this.render();
    try {
      const res = await fetch('/chats/rules', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      this._form = null;
      this._preview = null;
      this._msg = body.apply
        ? `Rule made; ${data.moved || 0} conversation${data.moved === 1 ? '' : 's'} moved.`
        : 'Rule made; it acts on what arrives from now on.';
      if (data.error) this._msg += ` ${data.error}`;
      await this.load();
    } catch (err) {
      this._error = `Could not make the rule (${String((err && err.message) || err)}).`;
    } finally {
      this._busy = false;
      this.render();
    }
  }

  async _post(url, done) {
    this._busy = true;
    this.render();
    try {
      const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      this._msg = done || `${data.restored || 0} conversation${data.restored === 1 ? '' : 's'} back on the Desk.`;
      this._error = '';
      await this.load();
    } catch (err) {
      this._error = String((err && err.message) || err);
    } finally {
      this._busy = false;
      this.render();
    }
  }

  _ruleHtml(r, scoped) {
    const busy = this._busy ? ' disabled' : '';
    const moved = Number(r.moved || 0);
    const meta = [`→ ${TARGET_LABEL[r.target] || r.target}`,
      `${moved} moved`, r.created_at ? `since ${when(r.created_at)}` : '', r.note || '']
      .filter(Boolean).map(esc).join(' · ');
    return `<li class="rule"><div class="what">${esc(describeRule(r))}</div><div class="meta">${meta}</div>` +
      `<div class="actions"><button class="btn danger" data-act="remove" data-id="${esc(r.id)}"${busy}>Remove</button>` +
      (!scoped && moved ? `<button class="btn" data-act="restore" data-id="${esc(r.id)}"${busy}>Restore what it moved</button>` : '') +
      `</div></li>`;
  }

  _exampleHtml(e) {
    const last = (e && e.last) || {};
    const who = last.sender_name ? `${last.sender_name}: ` : '';
    // Which address matched (a mail thread on the list: the address its
    // latest mail is shown as from — docs/chat-rules.md, "Retroactive").
    const by = e && e.matched ? `<span class="meta matched">matched ${esc(e.matched)}</span>` : '';
    return `<div class="ex">${esc(e.name || e.id)}${by}<span class="meta">${esc(who + (last.text || ''))}</span></div>`;
  }

  _previewHtml() {
    const p = this._preview;
    if (!p) return '';
    const f = this._form;
    const n = Number(p.count || 0);
    const prot = Number(p.protected_count || 0);
    let html = `<div class="preview" aria-live="polite"><div>${n} conversation${n === 1 ? '' : 's'} on the Desk or the Shelf match now` +
      `${n ? ':' : '.'}</div>${(p.examples || []).map((e) => this._exampleHtml(e)).join('')}`;
    if (prot) {
      html += `<div class="warn">${prot} more ${prot === 1 ? 'is a conversation' : 'are conversations'} with people ` +
        `(a contact, a one-to-one chat, or one you wrote in):</div>` +
        (p.protected_examples || []).map((e) => this._exampleHtml(e)).join('') +
        `<label class="check"><input type="checkbox" data-set="include"${f.includeProtected ? ' checked' : ''}> ` +
        `<span>Include them — now and when they write again</span></label>`;
    } else if (guardedKind(f.kind)) {
      html += `<div class="note">Conversations with people are left alone by this rule.</div>`;
    }
    if (p.starred_count) html += `<div class="note">${Number(p.starred_count)} starred ${p.starred_count === 1 ? 'stays' : 'stay'} where ${p.starred_count === 1 ? 'it is' : 'they are'}.</div>`;
    return `${html}</div>`;
  }

  _formHtml() {
    const f = this._form;
    if (!f) return '';
    const busy = this._busy ? ' disabled' : '';
    const scoped = Boolean(this._contactId);
    const addr = (val) => `<div><div class="k">Address or handle</div>` +
      `<input type="text" data-set="sender" data-dictate-exempt="address" value="${esc(val)}" ` +
      `placeholder="news@example.org, +41 79 …" autocomplete="off" autocapitalize="off" spellcheck="false"></div>`;
    const subject = `<div><div class="k">Subject contains</div><div class="dict-field line">` +
      `<input type="text" data-set="subject" data-dictate-field="chat-rule-subject" value="${esc(f.subject)}" ` +
      `placeholder="a phrase, any language — no wildcards" autocomplete="off">` +
      `${dictateButtonHtml('chat-rule-subject', 'Dictate the subject phrase')}</div>` +
      `<div class="note">Mail only: messenger conversations have no subject.</div></div>`;
    let value = '';
    if (f.kind === 'sender') value = addr(f.sender);
    else if (f.kind === 'domain') {
      value = `<div><div class="k">Domain</div><input type="text" data-set="domain" data-dictate-exempt="address" ` +
        `value="${esc(f.domain)}" placeholder="example.org (and every domain below it)" autocomplete="off" ` +
        `autocapitalize="off" spellcheck="false"><div class="note">Mail only.</div></div>`;
    } else if (f.kind === 'contact') {
      const opts = scoped
        ? `<option value="${esc(this._contactId)}" selected>${esc(this.getAttribute('contact-name') || this._contactId)}</option>`
        : `<option value="">Pick a contact…</option>` + (this._contacts || []).map((c) =>
          `<option value="${esc(c.id)}"${f.contact === c.id ? ' selected' : ''}>${esc(c.name)}</option>`).join('');
      value = `<div><div class="k">Contact</div><select data-set="contact"${busy}>${opts}</select>` +
        `<label class="check" style="margin-top:6px"><input type="checkbox" data-set="messengers"${f.messengers ? ' checked' : ''}> ` +
        `<span>Their messenger chats too (not only e-mail)</span></label></div>`;
    } else if (f.kind === 'subject') value = subject;
    else if (f.kind === 'sender_subject') value = addr(f.sender) + subject;
    const kinds = KINDS.map(([k, l]) => `<option value="${k}"${f.kind === k ? ' selected' : ''}>${esc(l)}</option>`).join('');
    const seg = ['shelf', 'bin'].map((t) =>
      `<button type="button" data-act="target" data-v="${t}" class="${f.target === t ? 'on' : ''}" aria-pressed="${f.target === t}">` +
      `${t === 'shelf' ? 'Shelf' : 'Bin'}</button>`).join('');
    const fresh = this._previewFresh();
    return `<div class="form">` +
      (scoped ? '' : `<div><div class="k">Match</div><select data-set="kind"${busy}>${kinds}</select></div>`) +
      value +
      `<div><div class="k">Put it on</div><div class="seg" role="group" aria-label="Where it goes">${seg}</div>` +
      `<div class="note">${f.target === 'bin' ? 'The Bin keeps it for a grace period, then shreds it.' : 'The Shelf keeps it, out of the way, found by search.'}</div></div>` +
      `<div><div class="k">Why (optional)</div><div class="dict-field line">` +
      `<input type="text" data-set="note" data-dictate-field="chat-rule-note" value="${esc(f.note)}" placeholder="a note for later" autocomplete="off">` +
      `${dictateButtonHtml('chat-rule-note', 'Dictate a note')}</div></div>` +
      `<label class="check"><input type="checkbox" data-set="apply"${f.apply ? ' checked' : ''}> ` +
      `<span>Also move what matches now (else only what arrives from now on)</span></label>` +
      this._previewHtml() +
      (this._error ? `<div class="err">${esc(this._error)}</div>` : '') +
      `<div class="actions"><button class="btn" data-act="preview"${busy}>Preview</button>` +
      `<button class="btn primary" data-act="create"${busy}${fresh ? '' : ' disabled'} title="${fresh ? '' : 'Preview first'}">Create</button>` +
      `<button class="btn" data-act="cancel"${busy}>Cancel</button></div>` +
      `</div>`;
  }

  render() {
    const root = this.shadowRoot;
    if (!root) return;
    const scoped = Boolean(this._contactId);
    const all = this._rules || [];
    const rules = scoped ? rulesForContact(all, this._contactId, this._handles) : all;
    const busy = this._busy ? ' disabled' : '';
    let list;
    if (this._rules === null) list = `<p class="muted">${this._error ? '' : 'Loading…'}</p>`;
    else if (!rules.length) list = `<p class="muted">${scoped ? 'No rule about them.' : 'No rules yet. A rule puts every conversation from a sender, a domain or with a subject on the Shelf or in the Bin — what is there now and whatever comes later.'}</p>`;
    else list = `<ul>${rules.map((r) => this._ruleHtml(r, scoped)).join('')}</ul>`;
    const head = scoped
      ? `<h3>Rules</h3>`
      : `<h3>Rules${rules.length ? ` · ${rules.length}` : ''}</h3>`;
    const start = scoped
      ? (this._form ? '' : `<div class="actions" style="margin-top:6px">` +
        `<button class="btn" data-act="from-contact" data-v="shelf"${busy}>Shelve everything from them</button>` +
        `<button class="btn" data-act="from-contact" data-v="bin"${busy}>Bin everything from them</button></div>`)
      : (this._form ? '' : `<div class="actions" style="margin-top:8px"><button class="btn" data-act="new"${busy}>+ New rule</button></div>`);
    root.innerHTML = `<style>${CSS}${DICTATE_CSS}</style>${head}${list}` +
      (this._msg ? `<div class="note" role="status">${esc(this._msg)}</div>` : '') +
      (this._error && !this._form ? `<div class="err">${esc(this._error)}</div>` : '') +
      start + this._formHtml();
    wireDictation(root);
  }
}

if (!customElements.get('retinue-chat-rules')) customElements.define('retinue-chat-rules', RetinueChatRules);
