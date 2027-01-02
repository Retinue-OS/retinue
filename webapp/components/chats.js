// Chats card: the messenger mirror's home screen — every channel conversation
// (one peer or group each, and on e-mail one mail thread each) as one row,
// ordered by last activity, with unread badge, channel mark and last-message
// preview. A mail thread's row is named by its subject and carries a line of
// its participants between the name and the preview (docs/mail-chats.md,
// "What a chat shows"). Rows link to the chat's own
// page (chat.html), which renders the full mirror beside its companion thread.
//
// With the `full` attribute (chats.html) it is the **Conversations page**
// (issue #505; docs/dashboard.md, "Conversations"): one list for messenger
// chats, mail threads and conversations with Ara, by the three places —
// the **Desk** (always shown), the **Shelf** (mixed in, subdued, while its
// checkbox is on; remembered per device) and the **Bin** (a view of its
// own). The Desk is always shown sorted, in sections (DESK_SECTIONS) read
// from the stored sorting (GET /chats/triage): Starred · Needs you ·
// Proposed for the Shelf · Proposed for the Bin · New arrivals · With Ara.
// There is no separate triage view: the Triage button runs a sorting now,
// and the Sorting disclosure holds its status, Sort again and the feedback.
// The list **holds still** while it is read (holdStill): new and re-sorted
// rows wait behind a pill, rows taken away elsewhere grey out, and the
// sections' Shelve all / Bin all act on the rows on screen. Search covers
// the Desk and the Shelf alike (the Bin when asked); Rules opens the user's
// standing rules (<retinue-chat-rules>, loaded on demand). Archived chats
// are excluded from the dashboard card; `muted` only changes the badge
// treatment here (its real meaning — no Web Push, and no un-archive on a
// new inbound message — is the server's).
//
// **Unread** is a chat whose latest inbound message has been neither replied
// to nor marked read; **Read** is one where it has. Opening a chat reads
// nothing: a chat leaves Unread by a reply (from the dashboard; from the
// phone too on the channels that echo it — Signal, WhatsApp, Telegram, not
// SMS) or by Mark as read — a swipe here, or the button under its latest
// message on the chat page — and a new inbound message brings it back. A
// mark from here is about the row as it is shown: it names the row's
// `inbound_seq`, and the server refuses it when a message has landed that
// the row does not show yet. The server says which group a chat is
// in (`list_group`); a payload without it is grouped the same way from
// `archived` and the unread count. The unread badge stays on the row.
//
// On the full page each row is swiped, messenger-style, rather than carrying
// buttons that eat a third of a phone's width — the gesture the threads page
// shares (components/swipe-rows.js). Two things one does to a chat that is in
// the way are not the same thing: **Archive** puts it away until it speaks
// again, **Mute** puts it away and keeps it there. Muting archives, so both
// land in the Archived tab, and **Restore** undoes either. That is the
// dashboard-conversation model verbatim, and it is what replaced a sender
// blacklist: not wanting to hear from someone is a chat one mutes, on the chat,
// in front of the user — not a list only Ara can edit.
//
//   unread row    swipe right  mark read at once
//                 swipe left   reveal the tray
//   read row      swipe right  nothing (there is nothing to mark)
//                 swipe left   reveal the tray
//   shelved row   swipe right  restore at once
//                 swipe left   reveal the tray
//   binned row    swipe right  restore at once (out of the Bin)
//
// No swipe archives a chat at once: a full swipe (or a fling) left only
// reveals the tray, so Archive is always a deliberate tap on it.
//
// The tray offers the same actions on every row and every channel: Star ·
// Mark read (unread only) · Archive · Mute — on a shelved row, Restore · Mute
// or Unmute in their place — · Spam · Bin; in the Bin, Restore · Shred. **Spam** is the one exception: it
// is on mail threads only (a messenger chat has no Junk folder; it is muted
// instead). POST /chats/<id>/spam has the mailbox move the thread's inbound
// mails to its Junk folder, and only then mutes and archives the chat.
// Restore brings a spam chat back like any muted one; its mails stay in Junk.
// Right-click and the context-menu key open the tray too (the keyboard's way
// to everything a swipe does). **Star** keeps a chat at the top of whichever
// list it is in, and does nothing else.
//
// Every action that takes a row out of view offers Undo for UNDO_MS (15 s;
// the toast stays while a finger or the pointer is on it). Mark read,
// Archive and Mute are made at once, and their Undo writes the previous state
// back (Mark read's the previous read mark). **Spam** is deferred instead:
// the row leaves at once ("Marked as spam · Undo") and NOTHING is sent until
// the window ends; Undo within it sends nothing and puts the row back; a page
// hidden or left meanwhile sends it at once (fetch keepalive) — leaving never
// cancels what the user did. **Delete** has no Undo: it asks for a second
// tap, its armed button saying what that does — "Delete for good?", and on a
// mail thread "Move mails to Trash?" — and erases the chat from the whole
// system (every message and file in the ledger, its companion thread; a later
// message from the peer starts a new chat). On a mail thread it first moves
// the thread's mails to the mailbox's Trash (nothing is expunged there). An
// action that fails brings the row back, marked failed, with the server's
// own one-sentence reason in place of its preview, and — for Delete and Spam
// — a Retry in its tray (opened). The chat page's ⋮ has Delete (two taps
// there too) and Spam, which it hands over to this list (HANDOFF_KEY): it
// leaves for chats.html, which takes the Spam up with the same Undo.
//
// **Multi-select.** A long press on a row (or the list's Select) starts
// selection mode with that row selected — so the long press no longer opens
// the tray; the partial swipe, right-click and the context-menu key still
// do. In the mode a tap (Space on a focused row) toggles a row, Shift-click
// on a wide screen selects a range, and a bar says how many are selected and
// offers what the rows' trays offer, for all of them: Mark read, Archive,
// Mute, Restore / Unmute (shelved), Star / Unstar, Spam (only when every
// selected chat is a mail thread), Bin — in the Bin Restore and Shred. Esc,
// Cancel, the back gesture (the mode is a history entry) and a switch of
// view, filter or Shelf leave it; a selection is of the rows on screen (the
// open sections'), each section's own button giving way to "Select all"
// while it lasts. A bulk
// action is one request per chat (BULK_CONCURRENCY at a time, no bulk
// endpoint) and ONE Undo for the batch ("Archived 7 · Undo") that writes
// every chat's previous state back; chats whose request failed come back
// marked failed with their reasons, and the toast says so ("Archived 5 of 7
// — 2 failed"). A bulk Delete keeps the two taps (the bar's Delete arms:
// "Delete 7 chats? Mails move to the Trash"); a bulk Spam is deferred like a
// single one.
//
// **The filter.** Under the search, one choice of four narrows the list
// (CHAT_FILTERS): the focus mode in force — named as the home names it,
// and only set there — Participated, Contacts, or All. The server says per
// chat which it passes; how many conversations the choice hides is said
// under it, with "Show all". The choice is this device's. Neither the
// dashboard card nor a search is filtered.
//
// The full page's **＋** starts a new conversation: with Ara (the thread
// composer, conversations.html#new), or what GET /chats/compose offers
// (today *New e-mail*, where a mail gateway runs), each opening the compose
// sheet (components/compose-sheet.js), which goes to the new chat once it
// is sent or queued.
//
// The list comes from the gateway's GET /chats (the default `src`, still
// overridable by attribute) — SPARQL over the message ledgers merged with the
// live overlay and the chat state. The response shape is documented in
// webapp/README.md, "Messenger chats"; the reference documents under
// webapp/data/chats* mirror it for tests. The card refreshes on an ambient
// cadence and keeps its last rendered state over a failed fetch (a store blip
// must not blank the list).

import {
  RetinueCard, esc, fmtAge, isWideFrame, onFrameChange, starredFirst, deepActiveElement, onPressOutside,
} from './base.js';
import { shelf } from './shelf-store.js';
import { SwipeRows, SWIPE_CSS, STAR_MARK, offerUndo, showNotice, starButtonHtml, UNDO_MS } from './swipe-rows.js';
import { adoptMoveUndo } from './move-undo.js';
import { openComposeSheet } from './compose-sheet.js';
import { dictateButtonHtml, wireDictation, DICTATE_CSS } from './dictate-field.js';

const LIST_URL = '/chats';
// The list's order, newest first: the summary's `active` — the chat's last
// message in either direction, or the user's exchange with Ara in its
// companion if that is newer — else, from an older gateway, its last message.
// Compared as moments, not strings: the two stamps may differ in form.
const activeAt = (c) => {
  const t = Date.parse((c && (c.active || (c.last || {}).ts)) || '');
  return Number.isFinite(t) ? t : 0;
};
const byActivity = (a, b) => activeAt(b) - activeAt(a);
// Triage (docs/chat-triage.md): what the last run said per chat, and the
// press that starts one. While a run sorts or Ara still writes her notes,
// the open view asks again this often.
const TRIAGE_URL = '/chats/triage';
const TRIAGE_POLL_MS = 2500;
// The full page's filter under its tabs: one choice of four. `mode` shows
// the chats the focus mode in force admits (the payload's `focus` names it;
// it is set on the home, never here), `participated` those the user wrote
// in — themselves or by an agent's send — `contacts` those with somebody in
// the address book, `all` every chat. The server says each of the three per
// chat (`in_focus`, `participated`, `in_contacts`); a chat it says nothing
// about (null, an older gateway) is shown rather than hidden. The choice is
// this device's (FILTER_KEY).
export const CHAT_FILTERS = ['mode', 'participated', 'contacts', 'all'];
const FILTER_KEY = 'retinue.chats.filter';
const FILTER_TEST = {
  mode: (c) => c.in_focus !== false,
  participated: (c) => c.participated !== false,
  contacts: (c) => c.in_contacts !== false,
};
// The Desk's sections the user closed, on this device: ids of DESK_SECTIONS
// (the key predates the Desk: the triage view's sections were closed there).
const TRIAGE_CLOSED_KEY = 'retinue.chats.triage.closed';
// The Shelf checkbox, on this device: '1' mixes the shelved rows in.
export const SHELF_KEY = 'retinue.chats.shelf';
// What the Desk showed last in this tab (sessionStorage): a return to the
// page marks what arrived or moved since.
const SEEN_KEY = 'retinue.chats.desk.seen';
// Where a new conversation with Ara starts: the thread composer.
export const NEW_ARA_HREF = '/conversations.html#new';
const stored = (key) => {
  try { return localStorage.getItem(key); } catch (_e) { return null; }  // private mode
};
const store = (key, value) => {
  try { localStorage.setItem(key, value); } catch (_e) { /* private mode */ }
};
const storedClosed = () => {
  try {
    const ids = JSON.parse(stored(TRIAGE_CLOSED_KEY) || '[]');
    return new Set(Array.isArray(ids) ? ids.filter((id) => typeof id === 'string') : []);
  } catch (_e) { return new Set(); }
};
// What the full page's ＋ can start (docs/mail-chats.md, "Writing"): the
// channels whose gateway takes a new conversation, with their accounts.
const COMPOSE_URL = '/chats/compose';
// Rows shown on the dashboard card before "All chats →" takes over — the same
// cap logic as the conversations card: only the phone layout, where each row
// lengthens the page, caps the list.
const MAX_CARD_CHATS = 5;
// Ambient refresh: the card carries summaries, not the open thread — a gentler
// cadence than the conversations card's 4s poll is enough (the server caches
// the SPARQL skeleton between polls anyway).
const REFRESH_MS = 15000;

// Where the chat page leaves a Spam from its menu for this list to carry
// out, with the list's Undo: {id, kind: 'spam', name, at}.
export const HANDOFF_KEY = 'retinue-chat-pending-action';

// The one action made only once its Undo window has ended (offerUndo's
// `commit`): Spam. Delete asks for a second tap instead, and is made then.
const DEFERRED = { spam: true };

// What a section's Shelve all / Bin all says while under way.
const SECTION_BUSY_VERB = { archive: 'Shelving', bin: 'Binning' };

// What each action is called: in the toast (`done`), on a row whose action
// failed (`failed`), and on the button that tries it again (`retry`).
const ACTIONS = {
  read: { done: 'Marked read', failed: 'Not marked read' },
  archive: { done: 'Shelved', failed: 'Not shelved' },
  mute: { done: 'Muted', failed: 'Not muted' },
  unmute: { done: 'Unmuted', failed: 'Not unmuted' },
  restore: { done: 'Restored', failed: 'Not restored' },
  star: { done: 'Starred', failed: 'Not starred' },
  unstar: { done: 'Unstarred', failed: 'Not unstarred' },
  spam: { done: 'Marked as spam', failed: 'Not marked as spam', retry: 'Retry spam' },
  delete: { done: 'Shredded', failed: 'Not shredded', retry: 'Retry shred' },
  bin: { done: 'Moved to the Bin', failed: 'Not moved to the Bin' },
  unbin: { done: 'Restored', failed: 'Not restored' },
};

// The flags each flag action writes, exactly as a conversation has them.
const FLAGS = {
  archive: { archived: true },
  mute: { muted: true },
  // Stays archived — it only lets the next message bring the chat back.
  unmute: { muted: false },
  restore: { archived: false, muted: false },
  // The Bin (issue #505): kept whole for the grace period, then shredded.
  bin: { binned: true },
  unbin: { binned: false, archived: false, muted: false },
  star: { starred: true },
  unstar: { starred: false },
};

// A bulk action runs one request per chat, this many at a time.
export const BULK_CONCURRENCY = 4;

// `fn` over `items`, at most `limit` at once; the results in item order (a
// throw is a result too: {ok: false, reason}). With `control`, its `rush()`
// is set: called, it starts every item not yet started at once —
// synchronously, so a page on its way out still sends them.
export async function eachBounded(items, limit, fn, control = null) {
  const out = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const k = next;
      next += 1;
      try {
        out[k] = await fn(items[k], k);
      } catch (err) {
        out[k] = { ok: false, reason: String((err && err.message) || err) };
      }
    }
  };
  const workers = Array.from({ length: Math.min(limit, items.length) }, worker);
  if (control) {
    control.rush = () => {
      while (next < items.length) workers.push(worker());
    };
  }
  await Promise.all(workers);
  // (Workers a rush started after Promise.all was called are awaited too.)
  await Promise.all(workers);
  return out;
}

// Deferred commits still going out, a few at a time: when the page is hidden
// or left, what has not gone yet goes at once, with keepalive — a bounded
// queue would issue the rest only on answers a page that is gone never gets.
const draining = new Set();
let drainWired = false;
function wireDrain() {
  if (drainWired || typeof document === 'undefined') return;
  drainWired = true;
  const rushAll = () => {
    for (const drain of draining) {
      drain.keepalive = true;
      if (drain.rush) drain.rush();
    }
  };
  if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('pagehide', rushAll);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden' || document.hidden === true) rushAll();
  });
}

// Hand a Spam to the chat list (the chat page's menu): true when it was put
// where the list will find it — the caller then goes there.
export function handOffChatAction(id, kind, name) {
  if (!id || !DEFERRED[kind]) return false;
  try {
    localStorage.setItem(HANDOFF_KEY, JSON.stringify({ id, kind, name: name || '', at: Date.now() }));
    return localStorage.getItem(HANDOFF_KEY) !== null;
  } catch (_e) {
    return false;
  }
}

// The action a chat page handed over, taken (it is this caller's now); null
// for none.
function takeHandoff() {
  try {
    const raw = localStorage.getItem(HANDOFF_KEY);
    if (raw === null) return null;
    localStorage.removeItem(HANDOFF_KEY);
    const h = JSON.parse(raw);
    return h && typeof h.id === 'string' && DEFERRED[h.kind] ? h : null;
  } catch (_e) {
    return null;
  }
}

// The one sentence a failed POST answers with (`error`), as the user is
// shown it; `fallback` where the answer gives none.
export async function reasonOf(res, fallback) {
  try {
    const doc = await res.json();
    const said = doc && typeof doc.error === 'string' ? doc.error.trim() : '';
    if (said) return said.charAt(0).toUpperCase() + said.slice(1);
  } catch (_e) { /* no JSON: the fallback */ }
  return fallback;
}

// Send a chat's Delete or Spam: POST /chats/<id>/<kind>. `{ok, doc}` or `{ok:
// false, reason, unconfigured}` — never throws. `keepalive` for a page on its
// way out. Shared with the chat page (its fallback when nothing can be handed
// over).
export async function commitChatAction(id, kind, keepalive = false) {
  let res;
  try {
    res = await fetch(`/chats/${encodeURIComponent(id)}/${kind}`, { method: 'POST', keepalive: !!keepalive });
  } catch (_e) {
    return { ok: false, reason: 'The dashboard could not be reached — nothing was changed.', unconfigured: false };
  }
  if (res.ok) {
    let doc = {};
    try { doc = await res.json(); } catch (_e) { /* an empty answer is still a yes */ }
    return { ok: true, doc: doc || {} };
  }
  // A 503 on Delete is a deployment without the erase capability: retrying
  // will not help, and the reason says so.
  const unconfigured = kind === 'delete' && res.status === 503;
  const fallback = unconfigured ? 'Delete not set up'
    : `The server answered ${res.status} — nothing was changed.`;
  return { ok: false, reason: await reasonOf(res, fallback), unconfigured };
}

// Channel marks: no brand assets in the shell, so a lettered dot in the
// channel's recognisable colour does the telling.
export const CHANNELS = {
  signal: { label: 'Signal', mark: 'S', color: '#3a76f0' },
  whatsapp: { label: 'WhatsApp', mark: 'W', color: '#25d366' },
  telegram: { label: 'Telegram', mark: 'T', color: '#2aabee' },
  sms: { label: 'SMS', mark: 'M', color: '#8e7cc3' },
  email: { label: 'E-mail', mark: '@', color: '#d0603f' },
  // A conversation with Ara — a dashboard thread, listed among the chats
  // (issue #505). Its row opens the thread's own page.
  ara: { label: 'Ara', mark: 'A', color: '#6ea8fe' },
};

// Whether a row is a conversation with Ara rather than a messenger chat.
export function isAra(chat) {
  return !!chat && chat.channel === 'ara';
}

// Whether a chat is a mail thread: its name is a subject, its peer a person
// who is not the chat, and an outbound message "from the device" was sent
// from a mail client rather than from the user's phone.
export function isMail(chat) {
  return !!chat && chat.channel === 'email';
}

export function channelMarkHtml(channel) {
  const c = CHANNELS[channel] || { label: channel, mark: '?', color: 'var(--muted, #8b93a3)' };
  return `<span class="ch" style="background:${c.color}" title="${esc(c.label)}" ` +
    `aria-label="${esc(c.label)}">${esc(c.mark)}</span>`;
}

// Deterministic avatar/sender colour from any stable key (chat id, sender key):
// a small palette that reads on the dark shell, same hue for the same person on
// every render and every page.
const AVATAR_COLORS = ['#b0713f', '#3f8fb0', '#7d6cc9', '#4f9e63', '#b04f77', '#8a9a3d', '#c07840'];

export function colorFor(key) {
  let h = 0;
  const s = String(key || '');
  for (let i = 0; i < s.length; i += 1) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return AVATAR_COLORS[h % AVATAR_COLORS.length];
}

export function initials(name) {
  const words = String(name || '?').trim().split(/\s+/).filter(Boolean);
  const first = (w) => {
    // First base character, robust for astral-plane characters (emoji names).
    const cp = w.codePointAt(0);
    return cp ? String.fromCodePoint(cp).toUpperCase() : '';
  };
  if (!words.length) return '?';
  if (words.length === 1) return first(words[0]);
  return first(words[0]) + first(words[words.length - 1]);
}

// Avatar disc (deterministic colour, initials) with the channel mark docked to
// its corner — one glance answers both "who" and "over which channel".
// The avatar's colour identifies the PEER, not the chat: it is keyed on the
// channel and chat key, so the same person keeps one colour across every
// account that talks to them — including the unattributed history beside an
// account-named chat. Keying it on the chat id instead would paint one person
// in as many colours as there are chats with them, in exactly the list where
// telling those chats apart is already the difficulty. The key rather than the
// name, because a roster update renames a contact and must not repaint them.
//
// A mail chat's key is its thread's root Message-ID, which names the thread
// and not the person: there the summary's `peer` (the latest inbound sender,
// or whom the user wrote to) is the key, by address, so one correspondent
// keeps one colour across every thread with them — and the initials are that
// person's too: the disc says who, the row's name what about.
export function avatarKey(chat) {
  const c = chat || {};
  const addr = c.peer && typeof c.peer.address === 'string' ? c.peer.address.trim().toLowerCase() : '';
  return `${c.channel || ''}\u0000${addr || c.key || c.id || ''}`;
}

export function avatarInitials(chat) {
  const c = chat || {};
  const p = c.peer && typeof c.peer === 'object' ? c.peer : null;
  const who = p && (String(p.name || '').trim() || String(p.address || '').trim());
  return initials(who || c.name);
}

export function avatarHtml(chat) {
  return `<span class="av" style="background:${colorFor(avatarKey(chat))}" aria-hidden="true">` +
    `${esc(avatarInitials(chat))}${channelMarkHtml(chat.channel)}</span>`;
}

// Where a tap on a chat's avatar leads: the Contacts page with the person the
// disc stands for open in its editor — the same card the address book lists.
//
//   - a mail thread: its peer (the person whose initials the disc shows), by
//     the id the gateway resolved — the holder of the address, else the
//     person whose e-mail domain covers it — else by the address itself;
//   - a messenger chat with one peer: the person its contact card is filed
//     under, else the handle the chat is with;
//   - a messenger group: nobody — a group is a room, not a person (null).
//
// A link by handle asks the Contacts page to open whoever holds it, and to
// start a new contact with it filled in when nobody does. An id is the
// address book's (`contacts.py`'s key); it travels as a query parameter and
// is never trusted as more than a lookup.
export function contactHref(chat) {
  const c = chat || {};
  const q = (params) => `/contacts.html?${new URLSearchParams(params).toString()}`;
  const id = (v) => (typeof v === 'string' && v.trim() ? v.trim() : '');
  if (isMail(c)) {
    const p = c.peer && typeof c.peer === 'object' ? c.peer : null;
    if (!p) return null;
    const who = id(p.contact) || id(p.by_domain && p.by_domain.contact);
    if (who) return q({ contact: who });
    const address = id(p.address);
    return address ? q({ channel: 'email', handle: address }) : null;
  }
  if (c.group) return null;
  const person = id(c.contact && c.contact.person);
  if (person) return q({ contact: person });
  const handle = id(c.key);
  return handle && c.channel ? q({ channel: c.channel, handle }) : null;
}

// A mail chat's participants as one line of plain text (the caller escapes
// it): each by the name the address book or the mail gave, else the address,
// and "+n" for those the server's cap left out. '' for a chat that names
// none — every messenger chat.
export function participantsText(chat) {
  const c = chat || {};
  const list = Array.isArray(c.participants) ? c.participants : [];
  const names = list
    .map((p) => (p && typeof p === 'object'
      ? (String(p.name || '').trim() || String(p.address || '').trim()) : ''))
    .filter(Boolean);
  const n = Number(c.participants_more);
  const more = Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
  if (!names.length) return more ? `+${more}` : '';
  return names.join(', ') + (more ? ` +${more}` : '');
}

// The one-line preview under the chat name, messenger-home style: who said the
// last thing, then what. Outbound gets its author ("You", the agent's name,
// "You (phone)" for an own-device echo — "You (mail client)" on e-mail, where
// the device is whichever client sent it); group inbound gets the sender's
// first name, and so does every inbound mail, whose row is named by its
// subject and says nothing else about who wrote. An image message shows a
// camera mark before any caption; a mail removed in a mail client says so in
// place of the text it no longer has.
// What ＋ can start, from GET /chats/compose: `{channel, label, accounts}` per
// channel whose gateway takes a new conversation.
function composeOffers(doc) {
  return (Array.isArray(doc && doc.channels) ? doc.channels : [])
    .filter((c) => c && typeof c.channel === 'string' && c.channel)
    .map((c) => ({
      channel: c.channel,
      label: typeof c.label === 'string' && c.label.trim() ? c.label.trim()
        : (CHANNELS[c.channel] || { label: c.channel }).label,
      accounts: Array.isArray(c.accounts) ? c.accounts.filter((a) => typeof a === 'string' && a) : [],
    }));
}

export function previewHtml(chat) {
  const last = chat.last || {};
  const mail = isMail(chat);
  let who = '';
  if (last.direction === 'out') {
    who = last.author === 'agent' ? 'Ara'
      : last.author === 'device' ? (mail ? 'You (mail client)' : 'You (phone)') : 'You';
  } else if ((chat.group || mail) && last.sender_name) {
    who = String(last.sender_name).trim().split(/\s+/)[0];
  }
  const lead = who ? `<span class="pv-who">${esc(who)}:</span> ` : '';
  if (last.removed) return `${lead}<span class="pv-removed">Removed in a mail client</span>`;
  // A send that waits for approval (a new mail that exists only as one, so
  // far) says so before its words: it has not gone out. Where the server
  // says what became of one that was let go (`status`), that is said instead.
  if (last.pending) {
    const state = last.status === 'failed' ? (last.outcome_unknown === true ? 'Not confirmed:' : 'Not sent:')
      : (last.status === 'sending' ? 'Sending:' : 'Waiting for approval:');
    return `${lead}<span class="pv-pending">${state}</span> ${esc(last.text || '')}`;
  }
  const img = last.kind === 'image' ? '<span class="pv-img" aria-label="Image">&#128247;</span> ' : '';
  const text = last.text || (last.kind === 'image' ? 'Photo' : '');
  return lead + img + esc(text);
}

// The three lists of the full page, in tab order.
export const LIST_GROUPS = ['unread', 'read', 'archived', 'bin'];

// The three places (issue #505) over those groups: the **Desk** holds what
// is in front of the user, the **Shelf** what is put away (archived, and a
// read chat waiting on the other side), and the **Bin** what is thrown out.
// A row keeps its own group: its swipes and its tray are the group's. The
// full page shows the Desk and the Shelf as one list (the Shelf behind a
// checkbox) and the Bin as a view of its own (VIEWS).
export const TABS = ['desk', 'shelf', 'bin'];
export const TAB_GROUPS = { desk: ['unread', 'read'], shelf: ['archived'], bin: ['bin'] };
export const VIEWS = ['desk', 'bin'];
// How many rows on screen a stamp of the list's place keeps (#529 review).
const ANCHOR_ROWS = 5;
// Whose turn (issue #505), on the row: a chat waiting on the other side says
// since when, and by when an answer is expected; one whose expected answer
// did not come says so, back on the Desk.
const shortDate = (iso) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
};
export function turnHtml(c) {
  if (isWaiting(c) && c.waiting_since) {
    const by = c.expect_by ? ` · answer expected by ${esc(shortDate(c.expect_by))}` : '';
    return `<span class="turn waiting">Waiting since ${esc(shortDate(c.waiting_since))}${by}</span>`;
  }
  if (c.no_answer && c.expect_by) {
    return `<span class="turn no-answer">No answer since you wrote · expected by ${esc(shortDate(c.expect_by))}</span>`;
  }
  return '';
}

export const tabOf = (chat) => {
  const g = listGroup(chat);
  if (g === 'read' && isWaiting(chat)) return 'shelf';
  return g === 'archived' ? 'shelf' : g === 'bin' ? 'bin' : 'desk';
};

// Which list a chat belongs in by its own flags and count: archived first
// (an archived chat with unread messages is still archived — muted, or not
// yet spoken to since), then unread or read by the count. The same rule the
// server states as `list_group`; used where the payload predates that field,
// and after a write from here changed what it was computed from.
export function deriveListGroup(chat) {
  const c = chat || {};
  if (c.binned_at) return 'bin';
  if (c.archived) return 'archived';
  return Number(c.unread) > 0 ? 'unread' : 'read';
}

// Whose turn (issue #505): a read chat whose newest message is the user's
// own waits on the other side, on the Shelf — the server's `waiting`, or,
// from a payload before it, the row's own last message. An answer expected
// by a date that has passed makes it the user's turn again (the Desk).
export function isWaiting(chat) {
  const c = chat || {};
  if (typeof c.waiting === 'boolean') return c.waiting;
  return (c.last || {}).direction === 'out' && Number(c.unread) === 0
    && !(c.expect_by && Date.parse(c.expect_by) <= Date.now());
}

// The list a chat is shown in: the server's word where it gave one.
export function listGroup(chat) {
  const g = chat && chat.list_group;
  return LIST_GROUPS.includes(g) ? g : deriveListGroup(chat);
}

// Two accounts of one channel talking to the same peer are two chats with
// the same name (and so is a peer's unattributed history beside its
// account-named chat; and so is one mail thread that reached two of the
// user's mailboxes). The name alone cannot tell them apart, so where — and
// only where — a name repeats within a channel ACROSS accounts, each row
// also says which account it is. Rows that share a name on one account
// (two mail threads both called "Invoice", two contacts both called
// "Mara") get no label: it would be the same on each and tell them apart
// no better — the participants line and the preview do that. Computed
// over the rows actually shown, so an unambiguous list carries none.
// What the armed Delete of several chats says its second tap does: a mail
// thread's mails move to the mailbox's Trash before the chat is erased, any
// other chat is erased for good — and a mix says both.
export function deleteManyText(chats) {
  const n = chats.length;
  const mails = chats.filter(isMail).length;
  const what = mails === n ? 'Mails move to the Trash'
    : mails === 0 ? 'For good'
    : 'Mails move to the Trash, other chats are deleted for good';
  return `Shred ${n} chat${n === 1 ? '' : 's'}? ${what}`;
}

// Whether Ara has a note on a row, or is writing one: a follow-up queued,
// working or done — not one skipped, failed or cut off, which left none.
const araWrites = (it) => !!(it.entry && it.entry.followup
  && ['queued', 'working', 'done'].includes(it.entry.followup.state));

// Which rows a section holds, as one key: what an armed Delete all was
// armed over.
const triKey = (items) => items.map((it) => it.chat.id).join('\n');

// Whether the user wrote in a chat after triage sorted it: their own message
// (not a failed send, and not Ara's — author "agent"; only "user" and
// "device" are the user's) is the chat's newest, and later than the sorting.
// No message came in, so `inbound_seq` cannot tell (chat_triage.answered_since).
export function answeredSince(chat, entry) {
  const last = (chat && chat.last) || {};
  if (last.direction !== 'out' || last.failed || !entry) return false;
  if (last.author !== 'user' && last.author !== 'device') return false;
  const mine = Date.parse(last.ts || '');
  const sorted = Date.parse(entry.at || '');
  return Number.isFinite(mine) && Number.isFinite(sorted) && mine > sorted;
}

// Whether triage has work open: a run sorting, a sweep running (its
// sorting or the instructed turns that waited for it), or a note Ara still
// writes.
export function triageBusy(doc) {
  if (!doc) return false;
  if (doc.running || doc.busy || (doc.run && doc.run.state === 'running')) return true;
  if (doc.sweep && typeof doc.sweep === 'object' && doc.sweep.running) return true;
  return Object.values(doc.entries || {}).some((e) =>
    e && e.followup && ['queued', 'working'].includes(e.followup.state));
}

// ── The Desk, always sorted (issue #505) ─────────────────────────────────────
// The full page is one list: the Desk, in sections read from the stored
// sorting (GET /chats/triage `entries`, by the existing bucket names). With
// the Shelf checkbox on, the Shelf's rows are mixed in, subdued: the sections
// that ask something of the user (Starred, Needs you, the two proposals)
// stay on top as they are, and the rest of the Desk (New arrivals, With Ara)
// and the Shelf become one section, newest first. The Bin is a view of its
// own. `act`/`label`: the section's action over its rows.
export const DESK_SECTIONS = [
  // Outside the sorting: triage never proposes a starred chat, and no
  // section action touches one.
  { id: 'starred', title: 'Starred' },
  { id: 'action', title: 'Needs you' },
  { id: 'archive', title: 'Proposed for the Shelf', act: 'archive', label: 'Shelve' },
  { id: 'delete', title: 'Proposed for the Bin', act: 'bin', label: 'Bin' },
  // A Desk chat with no fresh sorting: none yet, a failed one, or one gone
  // stale (a message since, or the user wrote in it since).
  { id: 'fresh', title: 'New arrivals' },
  // A read conversation with Ara still on the Desk: never swept, never
  // proposed — quiet, after the sorted sections. An unread one is under
  // Needs you.
  { id: 'ara', title: 'With Ara' },
  // With the Shelf checkbox on, in place of New arrivals and With Ara: those
  // rows and the Shelf's, one list newest first, the shelved rows subdued.
  // Never mixed into the sections above, where a shelved row would read as
  // proposed or as needing the user.
  { id: 'recent', title: 'Desk and Shelf, newest first' },
];
// The sections the Shelf checkbox folds into `recent`.
const MIXED_WITH_SHELF = ['fresh', 'ara'];
export const BIN_SECTIONS = [{ id: 'bin', title: 'Bin' }];

// Something new in a chat: an unread inbound message, or an answer-by that
// passed with no answer.
export const somethingNew = (c) => !!c && (Number(c.unread) > 0 || !!c.no_answer);

// The chats whose instructed arrival waits for the next sweep's turn
// (GET /chats/triage `sweep.waiting`, read defensively), as a Set.
export function sweepWaiting(tri) {
  const s = tri && tri.sweep && typeof tri.sweep === 'object' ? tri.sweep : null;
  return new Set(s && Array.isArray(s.waiting) ? s.waiting.filter((id) => typeof id === 'string') : []);
}
export const WAITS_FOR_SWEEP = 'Waits for the next sweep: its sender’s instruction is worked then.';

// What a stored sorting says about a chat now: its bucket where the word is
// fresh, else none and why (shown under the row in New arrivals). A word is
// stale once a message came in since (`inbound_seq`), or the user wrote in
// the chat since (answeredSince). A Bin proposal for a person's chat is
// shown as a Shelf proposal (the gateway stores it so; this catches one
// stored before it did).
export function sortingOf(chat, entry) {
  const c = chat || {};
  const e = entry || null;
  if (!e) return { bucket: null, why: '' };
  if (!['action', 'archive', 'delete'].includes(e.bucket)) {
    return { bucket: null, why: e.error ? `Not sorted: ${e.error}.` : '' };
  }
  if (Number.isInteger(c.inbound_seq) && Number.isInteger(e.seq) && c.inbound_seq !== e.seq) {
    return { bucket: null, why: 'A new message came in since it was sorted.' };
  }
  if (answeredSince(c, e)) return { bucket: null, why: 'You wrote in it since it was sorted.' };
  if (e.bucket === 'delete' && c.protected) return { bucket: 'archive', why: '' };
  return { bucket: e.bucket, why: '' };
}

// Where each chat goes on the Desk as things stand: `{order, ids: {section:
// [chat id]}, meta: {chat id: {entry, why, shelved?}}}`, each section newest
// first (Starred, Needs you and New arrivals: something new first). `passes`
// is the chat filter; `shelf` the checkbox — on, New arrivals, With Ara and
// the Shelf's rows are one section, `recent`, newest first by activity alone
// (each Desk row keeps its note; a shelved row is `shelved` in `meta`), and
// `order` names it in place of the two; `waiting` the chats whose instructed
// arrival waits for the next sweep (sweepWaiting): New arrivals, saying so,
// whatever an older sorting said.
export function deskPlacement(chats, entries, { shelf = false, passes = () => true, waiting = null } = {}) {
  const waits = waiting instanceof Set ? waiting : new Set(Array.isArray(waiting) ? waiting : []);
  const ids = Object.fromEntries(DESK_SECTIONS.map((s) => [s.id, []]));
  const meta = {};
  const words = entries || {};
  const list = (Array.isArray(chats) ? chats : []).filter((c) => c && passes(c)).sort(byActivity);
  for (const c of list) {
    const tab = tabOf(c);
    if (tab === 'bin') continue;
    // A starred chat stays on the Desk, also while waiting on the other side.
    if (c.starred && !c.archived) { ids.starred.push(c.id); continue; }
    if (tab === 'shelf') {
      if (shelf) { meta[c.id] = { entry: null, why: '', shelved: true }; ids.recent.push(c.id); }
      continue;
    }
    if (isAra(c)) { (Number(c.unread) > 0 ? ids.action : ids.ara).push(c.id); continue; }
    // Its answer-by passed with no answer: the user's turn to ask again.
    if (c.no_answer) { ids.action.push(c.id); continue; }
    if (waits.has(c.id)) {
      meta[c.id] = { entry: null, why: WAITS_FOR_SWEEP };
      ids.fresh.push(c.id);
      continue;
    }
    const entry = words[c.id] || null;
    const s = sortingOf(c, entry);
    meta[c.id] = { entry, why: s.why };
    ids[s.bucket || 'fresh'].push(c.id);
  }
  // Something new first — Starred as the issue has it, and Needs you and
  // New arrivals as the Desk always had it (unread before read) — each part
  // still newest first.
  const byId = new Map(list.map((c) => [c.id, c]));
  for (const sec of ['starred', 'action', 'fresh']) {
    ids[sec] = [...ids[sec].filter((id) => somethingNew(byId.get(id))),
      ...ids[sec].filter((id) => !somethingNew(byId.get(id)))];
  }
  if (!shelf) {
    return { order: DESK_SECTIONS.map((s) => s.id).filter((id) => id !== 'recent'), ids, meta };
  }
  // The Shelf mixed in: the rest of the Desk and the Shelf, newest first.
  const mixed = new Set([...MIXED_WITH_SHELF.flatMap((sec) => ids[sec]), ...ids.recent]);
  ids.recent = list.filter((c) => mixed.has(c.id)).map((c) => c.id);
  for (const sec of MIXED_WITH_SHELF) ids[sec] = [];
  return { order: DESK_SECTIONS.map((s) => s.id).filter((id) => !MIXED_WITH_SHELF.includes(id)), ids, meta };
}

// The Bin view's one section, newest first.
export function binPlacement(chats, { passes = () => true } = {}) {
  const list = (Array.isArray(chats) ? chats : []).filter((c) => c && passes(c) && tabOf(c) === 'bin');
  return { order: ['bin'], ids: { bin: list.sort(byActivity).map((c) => c.id) }, meta: {} };
}

const sectionMap = (place) => {
  const at = new Map();
  for (const sec of place.order) for (const id of place.ids[sec] || []) at.set(id, sec);
  return at;
};

// **The list holds still** while the user reads it. `layout` is what is on
// screen (the placement at the last merge), `live` the placement now. The
// rows shown are the layout's, in its order; a row the live placement no
// longer has anywhere is `gone` (greyed, it leaves on the next merge), one it
// has in another section stays where it is (`moved`). What is held back:
// `arrivals` (rows not on screen at all), `changes` (rows moved or gone),
// and per section `held` — live rows of it not shown there, which its action
// does not include.
export function holdStill(layout, live) {
  const liveAt = sectionMap(live);
  const shownAt = sectionMap(layout);
  const sections = layout.order.map((id) => ({
    id,
    rows: (layout.ids[id] || []).map((cid) => ({
      id: cid, gone: !liveAt.has(cid), moved: liveAt.has(cid) && liveAt.get(cid) !== id,
    })),
  }));
  let arrivals = 0;
  let changes = 0;
  const held = {};
  for (const [cid, sec] of liveAt) {
    if (!shownAt.has(cid)) arrivals += 1;
    if (shownAt.get(cid) !== sec) held[sec] = (held[sec] || 0) + 1;
  }
  for (const s of sections) for (const r of s.rows) if (r.gone || r.moved) changes += 1;
  return { sections, arrivals, changes, held };
}

// The layout after a merge: the live placement whole (`ids` null — the pill,
// a return to the page), or only the given rows moved to where the live
// placement has them (the user's own act on them: it shows at once, and
// nothing else moves). A row put in is placed before the next row of its
// live section that is on screen.
export function mergeLayout(layout, live, ids = null) {
  const copy = (p) => ({ order: [...p.order], ids: Object.fromEntries(p.order.map((s) => [s, [...(p.ids[s] || [])]])) });
  if (!layout || ids === null) return copy(live);
  const out = copy(layout);
  for (const s of live.order) if (!out.ids[s]) { out.order.push(s); out.ids[s] = []; }
  const touched = new Set(ids);
  for (const s of out.order) out.ids[s] = out.ids[s].filter((id) => !touched.has(id));
  const liveAt = sectionMap(live);
  for (const id of touched) {
    const sec = liveAt.get(id);
    if (!sec) continue;
    const order = live.ids[sec];
    const here = out.ids[sec];
    const k = order.indexOf(id);
    const next = order.slice(k + 1).find((x) => here.includes(x));
    if (next === undefined) here.push(id);
    else here.splice(here.indexOf(next), 0, id);
  }
  return out;
}

// Why a row on screen left the list elsewhere (it greys out with this).
export function goneReason(chat) {
  if (!chat) return 'Deleted elsewhere';
  if (tabOf(chat) === 'bin') return 'Moved to the Bin elsewhere';
  if (isWaiting(chat) && !chat.archived) return 'Answered — waiting on the Shelf';
  if (tabOf(chat) === 'shelf') return 'Shelved elsewhere';
  return 'Moved elsewhere';
}

// What a row the sorting moved says, where it stays until the next merge.
export function movedNote(live, id) {
  const sec = sectionMap(live).get(id);
  const def = DESK_SECTIONS.find((s) => s.id === sec);
  return def ? `Now under ${def.title}.` : 'Moved.';
}

// What a held-back pill says: "3 new · show", "2 changed · show".
export function pillText(arrivals, changes) {
  const parts = [];
  if (arrivals) parts.push(`${arrivals} new`);
  if (changes) parts.push(`${changes} changed`);
  return parts.length ? `${parts.join(' · ')} · show` : '';
}

// A section action's button: what it acts on, and — while held-back changes
// touch the section — what it leaves out ("Bin 14 shown — 2 new not
// included").
export function sectionActionText(label, shown, held) {
  if (!held) return `${label} all`;
  return `${label} ${shown} shown — ${held} new not included`;
}

// Search (issue #505, action matrix): over the Desk and the Shelf alike,
// whatever the checkbox; the Bin only when asked. Words, case-insensitive,
// every word somewhere in the chat's name, participants, peer, account or
// preview.
//
// In *Full text* mode (SEARCH_MODES) `found` is the server's answer
// (GET /chats/search: per word, the ids of the chats whose messages, mail
// subjects or attachment names hold it): a word then also counts where
// that set holds the chat, so one search may mix a name on the row with a
// word deep in its history. A word the server did not search (one letter,
// past its eighth: notSearched) is not required — requiring it could only
// hide what the searched words found — and the list names it; but only
// beside a word it did search: a search of skipped words alone matches on
// the row, as Titles does, rather than matching everything.
export function matchesQuery(chat, query, found = null) {
  const words = String(query || '').toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const c = chat || {};
  const p = c.peer && typeof c.peer === 'object' ? c.peer : {};
  const hay = [c.name, participantsText(c), p.name, p.address, c.account, c.key,
    (c.last || {}).text, (c.last || {}).sender_name, c.draft && c.draft.text]
    .filter((x) => typeof x === 'string').join('\n').toLowerCase();
  const searched = (w) => !!(found && found[serverWord(w)] instanceof Set);
  const deep = (w) => searched(w) && found[serverWord(w)].has(c.id);
  const excused = words.some(searched);
  return words.every((w) => hay.includes(w) || deep(w) || (excused && !searched(w)));
}

// What the search looks at, on this device (SEARCH_MODE_KEY): `titles` —
// the row alone (name, people, account, the last message's preview), in the
// browser — or `full`, which also asks the server for every message, mail
// subject and attachment name (FULLTEXT_URL).
export const SEARCH_MODES = ['titles', 'full'];
const SEARCH_MODE_KEY = 'retinue.chats.search.mode';
const FULLTEXT_URL = '/chats/search';
// Typing pauses this long before the server is asked.
const FULLTEXT_DEBOUNCE_MS = 300;

// A word as the server keys it in its answer: cut where the server cuts.
const SERVER_WORD_MAX = 100;
const serverWord = (w) => w.slice(0, SERVER_WORD_MAX);

// The words of a search the server's answer does not cover, in order —
// none when it covers no word at all (the search is then the row's alone).
export function notSearched(query, found) {
  if (!found) return [];
  const words = String(query || '').toLowerCase().split(/\s+/).filter(Boolean);
  const missing = words.filter((w) => !(found[serverWord(w)] instanceof Set));
  return missing.length === words.length ? [] : [...new Set(missing)];
}

// The server's answer as the matcher reads it: `{word: Set(ids)}`, or null
// for an answer that is no answer.
export function foundSets(body) {
  const hits = body && typeof body === 'object' && body.hits && typeof body.hits === 'object' ? body.hits : null;
  if (!hits) return null;
  const out = {};
  for (const [w, ids] of Object.entries(hits)) {
    if (Array.isArray(ids)) out[w] = new Set(ids.filter((x) => typeof x === 'string'));
  }
  return out;
}

// The sweep's word (GET /chats/triage `sweep`, read defensively — a gateway
// before it says nothing): running, when it last sorted, when next.
const clock = (iso) => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const today = new Date().toDateString() === d.toDateString();
  return today ? d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
};
export function sweepText(tri) {
  const s = tri && tri.sweep && typeof tri.sweep === 'object' ? tri.sweep : null;
  if (!s) return '';
  if (s.running) return 'Sorting now…';
  const parts = [];
  if (s.last_at) parts.push(`Sorted ${fmtAge(s.last_at)}`);
  const left = Number(s.unsorted) || 0;
  if (left > 0) parts.push(`${left} more not sorted yet`);
  if (s.next_at && clock(s.next_at)) parts.push(`next ${clock(s.next_at)}`);
  return parts.join(' · ');
}

// The Rules panel's content: `<retinue-chat-rules>`, from its own module
// (components/chat-rules.js), imported only when the panel opens. Until that
// module is there (or when it fails to load) the panel says so. `importer`
// is for tests.
export async function mountRules(container, importer = () => import('./chat-rules.js')) {
  try {
    await importer();
    if (typeof customElements !== 'undefined' && customElements.get && !customElements.get('retinue-chat-rules')) {
      throw new Error('not defined');
    }
    container.innerHTML = '<retinue-chat-rules></retinue-chat-rules>';
    return true;
  } catch (_e) {
    container.innerHTML = '<p class="rules-none">Rules are not available.</p>';
    return false;
  }
}

const nameKey = (c) => `${c.channel}\u0000${c.name}`;
function accountsByName(shown) {
  const accountsOf = {};
  for (const c of shown) {
    const k = nameKey(c);
    (accountsOf[k] = accountsOf[k] || new Set()).add(c.account || '');
  }
  return accountsOf;
}

class RetinueChats extends RetinueCard {
  // What a render reads, at rest: connectedCallback sets it up for real (and
  // again on every connection); this lets an element that was never
  // connected render too.
  constructor() {
    super();
    this._scope = 'desk';
    this._pending = new Map();
    this._failed = new Map();
    this._selected = new Set();
    this._triClosed = new Set();
    this._layouts = { desk: null, bin: null };
    this._merge = { desk: '', bin: '' };
    this._mergeIds = new Set();
    this._fresh = { desk: new Set(), bin: new Set() };
    this._known = new Map();
    this._onScreen = [];
    this._query = '';
  }

  connectedCallback() {
    this._full = this.hasAttribute('full');
    // The full page's view: 'desk' (the one list: the Desk, and with the
    // Shelf checkbox the Shelf mixed in) or 'bin' (the Bin view). Held on
    // the element — a refresh, a write or a breakpoint flip keeps it; a
    // fresh page starts on the Desk, where what wants attention is.
    this._scope = 'desk';
    // A write from here changed a chat's group since the last list was
    // fetched: the payload's own `counts` describe the list before it, so
    // the counts are the rows' own until the next fetch.
    this._dirty = false;
    // Bumped by a flag write. A refresh that began before one is stale by the
    // time it answers — it carries the pre-hide list — and rendering it would
    // put the row back and flip the button to the wrong inverse until the next
    // poll. The epoch is how such an answer is recognised and dropped.
    this._epoch = 0;
    // A deferred Spam (id → 'spam'): rows that left the list and whose
    // action is not sent yet; and the rows whose action failed (id → {kind,
    // reason, unconfigured}), shown back with the server's reason.
    this._pending = new Map();
    this._failed = new Map();
    // Multi-select (full page): whether the list is selecting, which rows,
    // the row a Shift-click range runs from, and whether the bar's Delete is
    // armed (its second tap deletes).
    this._selecting = false;
    this._selected = new Set();
    this._anchor = null;
    this._bulkArmed = false;
    this._shownIds = [];
    this._onScreen = [];
    this._swipe = new SwipeRows(this, {
      onQuick: (id, action, el) => (action === 'read'
        ? this._markRead(id, el) : this._setFlags(id, action, el)),
      isBusy: () => !!this._flagging,
      onLongPress: (id) => this._enterSelect(id),
      selecting: () => this._selecting,
      onSelect: (id, _el, e) => this._toggleSelect(id, e),
    });
    // The stored sorting (GET /chats/triage, or a press's answer), a line
    // about the press (an error), whether the first answer is in (before it
    // the Desk is not laid out: every chat would look new), and the poll
    // while a run works. The Sorting disclosure's open state.
    this._tri = null;
    this._triMsg = '';
    this._triReady = !this._full;
    this._triTimer = null;
    this._sortingOpen = false;
    // The list holds still (holdStill): per view, what is on screen; per
    // view, a merge asked for ('user', 'quiet', 'initial' or ''); the rows a
    // user's act merges alone; the rows marked new; what each row was when
    // last seen (a row gone elsewhere keeps its name and avatar greyed).
    this._layouts = { desk: null, bin: null };
    this._merge = { desk: '', bin: '' };
    this._mergeIds = new Set();
    this._fresh = { desk: new Set(), bin: new Set() };
    this._known = new Map();
    this._baseline = this._full ? this._loadBaseline() : null;
    this._held = null;
    this._sectionRows = {};
    this._sectionAct = {};
    // A section's Shelve all / Bin all under way: {sec, verb, total, done} —
    // the section says so in place of its button from the tap on, until the
    // last request has answered (it was lost with #505, see #495).
    this._sectionBusy = null;
    // The sections the user closed, the Shelf checkbox and the list's filter
    // (each remembered on this device); the search, and whether it takes in
    // the Bin.
    this._triClosed = storedClosed();
    this._shelfOn = stored(SHELF_KEY) === '1';
    const kept = stored(FILTER_KEY);
    this._filter = CHAT_FILTERS.includes(kept) ? kept : 'all';
    this._query = '';
    this._searchBin = false;
    const mode = stored(SEARCH_MODE_KEY);
    this._searchMode = SEARCH_MODES.includes(mode) ? mode : 'titles';
    // Full text: the server's answer for `_foundQuery` (null: none yet),
    // whether one is being asked for, and whether it came back short.
    this._found = null;
    this._foundQuery = '';
    this._foundBusy = false;
    this._foundPartial = false;
    this._foundFailed = false;
    this._foundTimer = null;
    this._foundSeq = 0;
    this._foundAbort = null;
    this._rulesOpen = false;
    // The back gesture leaves selection mode (a history entry).
    this._onPop = () => {
      if (this._selecting) this._exitSelect(false);
    };
    this._onKey = (e) => {
      if (e.key === 'Escape' && this._selecting) { e.preventDefault(); this._exitSelect(); }
    };
    // Leaving the page and coming back merges what was held back: the tab
    // shown again, or the page restored from the back-forward cache.
    this._onVisible = (e) => {
      const back = e && e.type === 'pageshow' ? !!e.persisted
        : document.visibilityState === 'visible' && document.hidden !== true;
      if (back && this._full) {
        // Back from the back-forward cache: the old rows are still on screen
        // and the user may scroll them before the list answers, so the place
        // to hold is taken from the live view just before the re-render (not
        // from the stamp, which would pull them back), skipping the opened
        // chat — reading it may move it down its section.
        if (e && e.type === 'pageshow') {
          // Back from a thread's page (history.back(), no new load): the
          // Undo of a Bin pressed there.
          this._adoptMoveUndo();
          const at = this._savedScroll();
          this._restoreScroll = null;
          this._holdPlace = { skip: (at && at.opened) || this._opened || null };
        }
        this._requestMerge('user');
        this._sig = '';
        this.load();
      }
    };
    if (this._full) {
      // Back on the page from a chat: the list where it was left (the
      // browser's own restoration runs before the rows exist) — in the view
      // it was left in, with the search it had.
      const at = this._savedScroll();
      if (at) this._adoptView(at);
      this._restoreScroll = at && at.y > 0 ? at : null;
      this._holdPlace = null;
      this._opened = null;
      try { if ('scrollRestoration' in history) history.scrollRestoration = 'manual'; } catch (_e) { /* none */ }
      this._onLeave = () => this._saveScroll();
      window.addEventListener('pagehide', this._onLeave);
      // A tap on a row stamps it before the page goes (pagehide is late on
      // some browsers to touch history).
      if (!this._onRowTap) {
        this._onRowTap = (e) => {
          const path = (e.composedPath && e.composedPath()) || [];
          if (!path.some((n) => n && n.classList && n.classList.contains('row') && n.tagName === 'A')) return;
          // The row opened is remembered: it is no anchor to come back to.
          const li = path.find((n) => n && n.tagName === 'LI' && n.getAttribute && n.getAttribute('data-id'));
          this._opened = li ? li.getAttribute('data-id') : null;
          this._saveScroll();
        };
        this.addEventListener('click', this._onRowTap, true);
      }
      window.addEventListener('popstate', this._onPop);
      document.addEventListener('keydown', this._onKey);
      document.addEventListener('visibilitychange', this._onVisible);
      window.addEventListener('pageshow', this._onVisible);
      // The triage view is gone (issue #505): a #triage link lands on the
      // Desk, which is always sorted. The hash leaves the address in place.
      if (location.hash === '#triage') {
        try {
          const { chatsTriage: _t, ...rest } = history.state || {};
          history.replaceState(rest, '', `${location.pathname || ''}${location.search || ''}`);
        } catch (_e) { /* the address keeps it; nothing reads it */ }
      }
    }
    // Crossing the layout breakpoint changes how many rows fit (cap vs all).
    this._offFrame = onFrameChange(() => {
      if (this._data) this.renderState({ state: 'ok', data: this._data });
    });
    // What ＋ offers (null: not known yet) and whether its menu is open —
    // on the element, so a render of the list keeps the menu as it was.
    this._compose = null;
    this._newOpen = false;
    super.connectedCallback();
    this._timer = setInterval(() => this.load(), REFRESH_MS);
    // A Spam the chat page's menu handed over, with its Undo here.
    if (this._full) this._adoptHandoff();
    // A Bin pressed on a chat's or a thread's own page: its Undo, here.
    if (this._full) this._adoptMoveUndo();
  }

  // The Undo a conversation's page left for its list (move-undo.js). Once
  // it put the item back, the row joins the layout where it now belongs —
  // as after the list's own Undo (_changed) — rather than waiting behind
  // the "new" pill as an arrival would.
  _adoptMoveUndo() {
    adoptMoveUndo((ok, row) => {
      if (!ok) return;
      if (row) this._mergeIds.add(row);
      this._dirty = true;
      this._sig = '';
      this._epoch += 1;
      this.load();
    });
  }

  // Take up what a chat page left (handOffChatAction): the row is hidden at
  // once and the action waits for its Undo window like one made here. One
  // left long ago — the page that would have carried it out never loaded —
  // is what the user did all the same: made now.
  _adoptHandoff() {
    const h = takeHandoff();
    if (!h) return;
    const age = Date.now() - Number(h.at || 0);
    if (!(age >= 0 && age < UNDO_MS + 60000)) {
      this._commitMany([h.id], h.kind, false);
      return;
    }
    this._defer(h.id, h.kind, h.name);
  }

  disconnectedCallback() {
    // A question not asked yet, or out, is dropped with the element. A
    // reconnection starts with no search; a page restored with one asks
    // again where its view is adopted (_adoptView).
    if (this._foundBusy) this._dropFound();
    else { clearTimeout(this._foundTimer); this._foundSeq += 1; }
    if (this._onLeave) window.removeEventListener('pagehide', this._onLeave);
    window.removeEventListener('popstate', this._onPop);
    document.removeEventListener('keydown', this._onKey);
    document.removeEventListener('visibilitychange', this._onVisible);
    window.removeEventListener('pageshow', this._onVisible);
    if (this._newAway) this._newAway();
    this._newAway = null;
    if (this._offFrame) this._offFrame();
    this._offFrame = null;
    if (this._timer) clearInterval(this._timer);
    this._timer = null;
    if (this._triTimer) clearTimeout(this._triTimer);
    this._triTimer = null;
    this._swipe.disconnect();
  }

  get dataUrl() { return this.getAttribute('src') || LIST_URL; }

  // Unlike the one-shot base loader, a refreshing card must not blank itself
  // over one failed fetch: keep the last rendered list and let the next tick
  // reconcile. Only a failure with nothing rendered yet shows the offline
  // state. The full page asks for the stored sorting beside the list.
  async load() {
    const epoch = this._epoch;
    if (this._full && this._compose === null) this._loadCompose();
    if (this._full && !this._triTimer && !this._triAsking) this._pollTriage();
    try {
      const res = await fetch(this.dataUrl, { cache: 'no-store' });
      if (!res.ok) throw new Error(String(res.status));
      const data = await res.json();
      // A hide or unhide landed while this was in flight: this answer predates
      // it and would undo it on screen. The write already re-rendered, and the
      // next tick fetches the list as it now is.
      if (epoch !== this._epoch) return;
      // Re-render only when the list actually changed — a rebuild would reset
      // the region's scroll and the filter wiring for nothing.
      const sig = JSON.stringify([data.chats || [], data.counts || null, data.focus || null]);
      if (sig === this._sig) { this._data = data; this._dirty = false; return; }
      if (this._busyHands()) return;
      // A failed row whose chat the list no longer has is nothing to show.
      for (const id of [...this._failed.keys()]) {
        if (!(data.chats || []).some((c) => c.id === id)) this._failed.delete(id);
      }
      this._data = data;
      this._dirty = false;
      this._sig = sig;
      this._refreshView();
    } catch (_err) {
      if (!this._data) this.renderState({ state: 'offline' });
    }
  }

  // ── Where the list was left ───────────────────────────────────────────────
  // A row opens its chat as a page of its own, and the way back (the back
  // gesture, the chat's back button) reloads this one: the list arrives
  // after the browser has given up restoring the scroll, so it lands at the
  // top. Leaving — a tap on a row, or any pagehide — stamps this history
  // entry with the row at the top of the view and how far it sat below the
  // scroller's top (plus the raw offset as a fallback); the first render
  // with rows puts that row back there, even if rows above it came or went.
  // Kept on the history entry, so a fresh visit (the nav tab) starts at the
  // top as before.
  _scroller() {
    // The wide frame scrolls the element itself; the phone scrolls the page.
    const el = this;
    try {
      if (el.scrollHeight > el.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(el).overflowY)) return el;
    } catch (_e) { /* no layout: the page */ }
    return document.scrollingElement || document.documentElement;
  }

  // The rows on screen from the top down (a few, so one that moved or went
  // still leaves another to hold on to), each with how far below the
  // scroller's top it sits; `skip` (the chat opened) is left out.
  _visibleRows(skip) {
    const sc = this._scroller();
    const top = sc === this ? this.getBoundingClientRect().top : 0;
    const out = [];
    for (const li of this.shadowRoot.querySelectorAll('li[data-id]')) {
      const r = li.getBoundingClientRect();
      if (r.bottom <= top + 1) continue;
      const id = li.getAttribute('data-id');
      if (id && id !== skip) out.push({ id, offset: r.top - top });
      if (out.length >= ANCHOR_ROWS) break;
    }
    return { sc, top, anchors: out };
  }

  _saveScroll() {
    if (!this._full || !this.shadowRoot) return;
    try {
      const { sc, anchors } = this._visibleRows(this._opened);
      const at = {
        y: sc.scrollTop || 0, anchors, opened: this._opened || null,
        scope: this._scope, query: this._query || '', searchBin: !!this._searchBin,
      };
      history.replaceState({ ...(history.state || {}), chatsScroll: at }, '');
    } catch (_e) { /* no history: the top, as before */ }
  }

  _savedScroll() {
    try {
      const at = history.state && history.state.chatsScroll;
      return at && typeof at.y === 'number' ? at : null;
    } catch (_e) { return null; }
  }

  // The view and the search the stamp was taken in: a fresh page starts on
  // the Desk with no search, where a Bin's place or a search's rows mean
  // nothing. A stamp from before they were kept is the Desk's.
  _adoptView(at) {
    if (VIEWS.includes(at.scope)) this._scope = at.scope;
    if (typeof at.query === 'string') this._query = at.query.slice(0, 500);
    this._searchBin = !!at.searchBin;
    if (this._searchMode === 'full' && this._query.trim()) this._askFound(0);
  }

  _applyScroll(at) {
    const sc = this._scroller();
    const top = sc === this ? this.getBoundingClientRect().top : 0;
    // Rows not drawn yet (a render before the list): try again on the next.
    if (!this.shadowRoot.querySelector('li[data-id]')) return;
    this._restoreScroll = null;
    const anchors = Array.isArray(at.anchors) ? at.anchors
      : (at.anchor ? [{ id: at.anchor, offset: at.offset }] : []);
    const rows = new Map([...this.shadowRoot.querySelectorAll('li[data-id]')].map((n) => [n.getAttribute('data-id'), n]));
    for (const a of anchors) {
      const li = a && a.id !== at.opened ? rows.get(a.id) : null;
      if (!li) continue;
      sc.scrollTop += li.getBoundingClientRect().top - top - (Number(a.offset) || 0);
      return;
    }
    if (typeof at.y === 'number') sc.scrollTop = at.y;
  }

  // Draw what came in, unless it would be drawn under the user's hands: a
  // finger mid-swipe (the row it drags), the open ＋ menu (the item about to
  // be pressed), typing in the search or the feedback field (its focus). The
  // next tick picks the change up then. False when it waited.
  _refreshView() {
    if (!this._data || this._busyHands()) return false;
    for (const c of this._data.chats || []) this._known.set(c.id, c);
    this.renderState({ state: 'ok', data: this._data });
    return true;
  }

  // RetinueCard renders static content; the head's controls, the sections and
  // the rows' trays are the interactive parts, wired after each render.
  renderState(s) {
    // Back from the back-forward cache: hold the place the user is at now.
    // At the top there is none to hold: what arrived appears there.
    const hold = s && s.state === 'ok' && this._holdPlace && this.shadowRoot
      && this.shadowRoot.querySelector('li[data-id]') ? this._visibleRows(this._holdPlace.skip) : null;
    const y = hold ? hold.sc.scrollTop || 0 : 0;
    super.renderState(s);
    if (hold) {
      this._holdPlace = null;
      this._opened = null;
      if (hold.anchors.length && y > 0) this._applyScroll({ y, anchors: hold.anchors });
    } else if (s && s.state === 'ok' && this._restoreScroll) {
      this._applyScroll(this._restoreScroll);
      this._opened = null;
    }
    this._wire(this.shadowRoot);
    wireDictation(this.shadowRoot);
    const fb = this.shadowRoot.querySelector('[data-tri-fb]');
    if (fb) {
      fb.addEventListener('input', () => {
        this._triFb = fb.value;
        const send = this.shadowRoot.querySelector('[data-triage="feedback"]');
        if (send) send.disabled = !fb.value.trim();
      });
    }
    const fbBox = this.shadowRoot.querySelector('[data-tri-fb-box]');
    if (fbBox) fbBox.addEventListener('toggle', () => { this._triFbOpen = fbBox.open; });
    const sorting = this.shadowRoot.querySelector('[data-sorting]');
    if (sorting) sorting.addEventListener('toggle', () => { this._sortingOpen = sorting.open; });
    const search = this.shadowRoot.querySelector('[data-chat-search]');
    if (search) search.addEventListener('input', () => this._setQuery(search.value));
    const sb = this.shadowRoot.querySelector('[data-search-bin]');
    if (sb) sb.addEventListener('change', () => this._setSearchBin(sb.checked));
    this.shadowRoot.querySelectorAll('[data-search-mode]').forEach((el) =>
      el.addEventListener('click', () => this._setSearchMode(el.getAttribute('data-search-mode'))));
    const shelfBox = this.shadowRoot.querySelector('[data-shelf-box]');
    if (shelfBox) shelfBox.addEventListener('change', () => this._setShelf(shelfBox.checked));
    this.shadowRoot.querySelectorAll('[data-chat-filter]').forEach((el) => {
      el.addEventListener('click', () => this._setFilter(el.getAttribute('data-chat-filter')));
      // A radio group moves with the arrow keys, past a choice that is off.
      el.addEventListener('keydown', (e) => {
        const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
        if (!step) return;
        e.preventDefault();
        const open = CHAT_FILTERS.filter((f) => f !== 'mode' || this._modeFilter().on);
        const to = open[(open.indexOf(this._activeFilter()) + step + open.length) % open.length];
        this._setFilter(to);
        const radio = this.shadowRoot.querySelector(`[data-chat-filter="${to}"]`);
        if (radio) radio.focus();
      });
    });
    this.shadowRoot.querySelectorAll('[data-scope]').forEach((el) =>
      el.addEventListener('click', () => this._setScope(el.getAttribute('data-scope'))));
    this.shadowRoot.querySelectorAll('[data-triage]').forEach((el) =>
      el.addEventListener('click', (e) => {
        e.preventDefault();
        const what = el.getAttribute('data-triage');
        if (what === 'run') this._startTriage(false);
        else if (what === 'again') this._startTriage(true);
        else if (what === 'feedback') this._sendTriageFeedback();
      }));
    this.shadowRoot.querySelectorAll('[data-tri-note-rm]').forEach((el) =>
      el.addEventListener('click', (e) => {
        e.preventDefault();
        this._removeTriageNote(el.getAttribute('data-tri-note-rm'));
      }));
    this.shadowRoot.querySelectorAll('[data-rules]').forEach((el) =>
      el.addEventListener('click', (e) => {
        e.preventDefault();
        this._toggleRules();
      }));
    this._wireRules();
    this._wireNew();
  }

  // What sits in the list panel (re-drawn alone by a search): the sections'
  // switches and actions, the pill, the bar, the rows' trays and swipes.
  _wire(root) {
    root.querySelectorAll('[data-flag]').forEach((el) =>
      el.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        const id = el.getAttribute('data-flag');
        const action = el.getAttribute('data-set');
        if (action === 'delete') this._confirmDelete(id, el);
        else if (DEFERRED[action]) this._defer(id, action);
        else if (action === 'read') this._markRead(id);
        else this._setFlags(id, action);
      }));
    root.querySelectorAll('[data-bulk]').forEach((el) =>
      el.addEventListener('click', (e) => {
        e.preventDefault();
        const what = el.getAttribute('data-bulk');
        if (what === 'cancel') this._exitSelect();
        else if (what === 'start') this._enterSelect(null);
        else this._bulk(what);
      }));
    root.querySelectorAll('[data-tri-toggle]').forEach((el) =>
      el.addEventListener('click', (e) => {
        e.preventDefault();
        this._toggleTriageSection(el.getAttribute('data-tri-toggle'));
      }));
    root.querySelectorAll('[data-tri-pick]').forEach((el) =>
      el.addEventListener('click', (e) => {
        e.preventDefault();
        this._pickTriageSection(el.getAttribute('data-tri-pick'));
      }));
    root.querySelectorAll('[data-tri-all]').forEach((el) =>
      el.addEventListener('click', (e) => {
        e.preventDefault();
        this._sectionAll(el.getAttribute('data-tri-all'));
      }));
    root.querySelectorAll('[data-merge]').forEach((el) =>
      el.addEventListener('click', (e) => {
        e.preventDefault();
        this._showHeld();
      }));
    if (this._full) this._swipe.wire(this.shadowRoot);
  }

  // ── Rules ─────────────────────────────────────────────────────────────────
  // The Rules entry opens a panel with <retinue-chat-rules> (the rules the
  // user set: "bin everything from X"), whose module is loaded only then
  // (mountRules). The panel stays open across renders: its element is kept
  // and put back rather than rebuilt.
  _toggleRules(open = !this._rulesOpen) {
    this._rulesOpen = !!open;
    if (!this._rulesOpen) this._rulesEl = null;
    this._rerender();
  }

  _rulesHtml() {
    if (!this._full || !this._rulesOpen) return '';
    return '<section class="rules" aria-label="Rules">' +
      '<div class="rules-head"><h3>Rules</h3>' +
      '<button type="button" class="rules-close" data-rules title="Close the rules" aria-label="Close the rules">&#10005;</button>' +
      '</div><div class="rules-body" data-rules-body><p class="muted">Loading the rules…</p></div></section>';
  }

  _wireRules() {
    const body = this.shadowRoot.querySelector('[data-rules-body]');
    if (!body) return;
    if (this._rulesEl) {
      // The element mounted before: the same one, in the new panel.
      body.innerHTML = '';
      if (typeof body.appendChild === 'function' && typeof this._rulesEl === 'object') {
        body.appendChild(this._rulesEl);
      } else {
        body.innerHTML = this._rulesEl;
      }
      return;
    }
    if (this._rulesLoading) return;
    this._rulesLoading = true;
    mountRules(body).then(() => {
      this._rulesLoading = false;
      const el = body.querySelector ? body.querySelector('retinue-chat-rules') : null;
      // Kept across renders: the element itself where there is one, else
      // what the panel says.
      this._rulesEl = el || body.innerHTML;
      // A render while it loaded drew a new panel: put it there.
      const now = this.shadowRoot && this.shadowRoot.querySelector('[data-rules-body]');
      if (now && now !== body && this._rulesOpen) this._wireRules();
    });
  }

  // ── ＋: a new conversation ─────────────────────────────────────────────────
  // What it can start is the server's answer (GET /chats/compose), asked
  // once; a failed ask is made again with the next refresh, and an endpoint
  // that is not there (a gateway older than it) is an answer: nothing.
  async _loadCompose() {
    if (this._composeBusy || this._compose !== null) return;
    this._composeBusy = true;
    try {
      const res = await fetch(COMPOSE_URL, { cache: 'no-store' });
      if (res.status === 404) {
        this._compose = [];
        return;
      }
      if (!res.ok) throw new Error(String(res.status));
      this._compose = composeOffers(await res.json());
      if (this._compose.length && this._data) this.renderState({ state: 'ok', data: this._data });
    } catch (_err) {
      // No ＋ for now; the next refresh asks again.
    } finally {
      this._composeBusy = false;
    }
  }

  // The mailboxes an offer names are the ones that can send at the moment it
  // was asked for. As the ＋ is opened they are asked for again, so a mailbox
  // that was away when the page loaded and has come back can be written from
  // — a mail the compose sheet kept for it waits for exactly that. Only the
  // mailboxes of the offers on the menu are taken, in place: the menu under
  // the user's finger keeps its entries.
  async _refreshCompose() {
    if (this._composeBusy || !Array.isArray(this._compose) || !this._compose.length) return;
    this._composeBusy = true;
    try {
      const res = await fetch(COMPOSE_URL, { cache: 'no-store' });
      if (!res.ok) return;
      const fresh = composeOffers(await res.json());
      for (const offer of this._compose) {
        const now = fresh.find((f) => f.channel === offer.channel);
        if (now) offer.accounts = now.accounts;
      }
    } catch (_err) {
      // What the page was told before stands.
    } finally {
      this._composeBusy = false;
    }
  }

  // The ＋ and its menu: a disclosure (a button that shows and hides a short
  // list of ordinary buttons, as the chat page's ⋮ is), beside the tabs.
  // The first entry is always a new conversation with Ara: the thread
  // composer (conversations.html#new), where the Threads page's
  // "+ New conversation with Ara" used to start one.
  _newHtml() {
    if (!this._full) return '';
    const offers = Array.isArray(this._compose) ? this._compose : [];
    const open = !!this._newOpen;
    const what = (o) => (/^e-mail$/i.test(o.label) ? 'e-mail' : o.label);
    return `<div class="new-wrap" data-new-wrap>` +
      `<button type="button" class="new-btn" data-new aria-expanded="${open}" aria-controls="chats-new" ` +
      `title="Start a new conversation" aria-label="Start a new conversation">&#65291;</button>` +
      `<div class="new-menu" id="chats-new" data-new-menu${open ? '' : ' hidden'}>` +
      `<a class="new-item" href="${NEW_ARA_HREF}" data-new-ara>New conversation with Ara</a>` +
      offers.map((o, i) => `<button type="button" class="new-item" data-new-offer="${i}">` +
        `New ${esc(what(o))}</button>`).join('') +
      `</div></div>`;
  }

  _wireNew() {
    const root = this.shadowRoot;
    // The listeners of a menu open before this render watched nodes that are
    // gone: set up again around the new ones.
    if (this._newAway) { this._newAway(); this._newAway = null; }
    const btn = root.querySelector('[data-new]');
    if (!btn) { this._newOpen = false; return; }
    btn.addEventListener('click', () => {
      this._toggleNew();
      if (this._newOpen) this._refreshCompose();
    });
    root.querySelectorAll('[data-new-offer]').forEach((el) =>
      el.addEventListener('click', () => this._startNew(Number(el.getAttribute('data-new-offer')))));
    if (this._newOpen) this._toggleNew(true);
  }

  _toggleNew(open) {
    const root = this.shadowRoot;
    const menu = root && root.querySelector('[data-new-menu]');
    const btn = root && root.querySelector('[data-new]');
    const show = menu && btn ? (open === undefined ? menu.hidden : !!open) : false;
    if (menu && btn) {
      // Hiding the item that has focus would drop it to the document.
      if (!show && !menu.hidden && menu.contains(deepActiveElement())) btn.focus();
      menu.hidden = !show;
      btn.setAttribute('aria-expanded', String(show));
    }
    this._newOpen = show;
    if (show && !this._newAway) {
      // Any press outside the menu, or Esc, shuts it.
      const wrap = root.querySelector('[data-new-wrap]');
      const onKey = (e) => {
        if (e.key !== 'Escape') return;
        this._toggleNew(false);
        const b = this.shadowRoot.querySelector('[data-new]');
        if (b) b.focus();
      };
      const offPress = onPressOutside(wrap, () => this._toggleNew(false), { capture: true });
      document.addEventListener('keydown', onKey);
      this._newAway = () => { offPress(); document.removeEventListener('keydown', onKey); };
    } else if (!show && this._newAway) {
      this._newAway();
      this._newAway = null;
    }
  }

  // One of ＋'s offers picked: the compose sheet for it, and the focus back on
  // the ＋ (as this list now renders it) when the sheet closes.
  _startNew(i) {
    const offer = Array.isArray(this._compose) ? this._compose[i] : null;
    this._toggleNew(false);
    if (!offer) return;
    openComposeSheet(offer, () => {
      const b = this.shadowRoot && this.shadowRoot.querySelector('[data-new]');
      if (b) b.focus();
    });
  }

  // Switch the full page's view — the list (Desk, Shelf mixed in when
  // checked) or the Bin; the list is already here, so no fetch. The view
  // switched to is laid out afresh.
  _setScope(scope) {
    if (!VIEWS.includes(scope) || scope === this._scope) return;
    // A selection is one view's: switching ends it.
    if (this._selecting) this._exitSelect(true, false);
    this._scope = scope;
    // A place still to be restored belongs to the view left.
    this._restoreScroll = null;
    this._holdPlace = null;
    this._opened = null;
    this._requestMerge('quiet', [scope]);
    this._swipe.reset();
    if (this._data) this.renderState({ state: 'ok', data: this._data });
  }

  // The filter's mode choice: what it is called — the mode in force, as
  // the home names it — and whether it can be chosen. Not with focus off
  // (the one mode admits everything) nor where the list does not say which
  // mode is in force; the title says which.
  _modeFilter() {
    const f = (this._data && this._data.focus) || null;
    if (!f) return { on: false, label: 'Focus mode', title: 'The focus mode in force is not known right now' };
    if (f.admits_all) {
      return { on: false, label: f.label || f.name || 'Focus mode',
        title: 'Focus modes are off on this instance: every chat is admitted' };
    }
    return { on: true, label: f.label || f.name || 'Focus mode',
      title: `Only chats the mode in force admits — ${f.label || f.name}. The mode is set on the home.` };
  }

  // The filter that applies: the chosen one, but `all` while the chosen
  // mode filter cannot apply — the choice is kept for when it can again.
  _activeFilter() {
    return this._filter === 'mode' && !this._modeFilter().on ? 'all' : this._filter;
  }

  _passes(c) {
    const test = FILTER_TEST[this._activeFilter()];
    return !test || test(c);
  }

  _setFilter(filter) {
    if (!CHAT_FILTERS.includes(filter) || filter === this._activeFilter()) return;
    if (filter === 'mode' && !this._modeFilter().on) return;
    // A selection is of the rows shown: another filter ends it.
    if (this._selecting) this._exitSelect(true, false);
    this._filter = filter;
    store(FILTER_KEY, filter);
    this._requestMerge('quiet');
    this._swipe.reset();
    this._rerender();
  }

  // The filter's row, under the tabs: a radio group of the four choices,
  // and — while one of them hides chats of this tab — how many, with the
  // way back to all of them.
  _chatFilterHtml(hidden) {
    if (!this._full) return '';
    const active = this._activeFilter();
    const mode = this._modeFilter();
    const LABELS = { mode: mode.label, participated: 'Participated', contacts: 'Contacts', all: 'All' };
    const TITLES = {
      mode: mode.title,
      participated: 'Only chats you wrote in — yourself, or by a message Ara sent for you',
      contacts: 'Only chats with somebody in your contacts (a group: with any of its members)',
      all: 'Every chat',
    };
    const radio = (f) => {
      const on = active === f;
      const off = f === 'mode' && !mode.on;
      return `<button type="button" role="radio" class="cf-opt${on ? ' on' : ''}" aria-checked="${on}" ` +
        `tabindex="${on ? '0' : '-1'}" data-chat-filter="${f}" title="${esc(TITLES[f])}"` +
        `${off ? ' disabled' : ''}>${esc(LABELS[f])}</button>`;
    };
    const note = hidden > 0
      ? `<p class="cf-note" role="status">${hidden} ${hidden === 1 ? 'conversation' : 'conversations'} hidden by the filter ` +
        '<button type="button" class="cf-clear" data-chat-filter="all">Show all</button></p>'
      : '';
    return `<div class="chat-filter" role="radiogroup" aria-label="Show">${CHAT_FILTERS.map(radio).join('')}</div>${note}`;
  }

  _chat(id) {
    return (this._data && this._data.chats || []).find((c) => c.id === id) || null;
  }

  // Spam, deferred: the row leaves now, and the action is sent only when the
  // Undo window ends (or the page is hidden or left: then at once,
  // keepalive). Undo within it sends nothing and puts the row back.
  _defer(id, kind, name = '') {
    if (!id || !DEFERRED[kind] || this._pending.has(id)) return;
    const chat = this._chat(id);
    // Spam is a mail thread's alone (the server refuses it for any other).
    if (kind === 'spam' && chat && !isMail(chat)) return;
    this._pending.set(id, kind);
    this._failed.delete(id);
    // Hidden by body() itself, so a list on the wire may still land: no new
    // epoch (it would drop the first list of a page that took a handoff).
    this._hidden();
    offerUndo(`${ACTIONS[kind].done} · ${chat ? chat.name : name}`, () => {
      this._pending.delete(id);
      this._hidden();
    }, { commit: (keepalive) => this._commitMany([id], kind, keepalive) });
  }

  // Deferred actions go out, one request per chat (bounded). Each that
  // succeeded is in Archived, muted (Spam); each that failed comes back,
  // marked failed with the server's reason — and a single row's tray, with
  // Retry, is opened. A page on its way out (`keepalive`) sends every request
  // at once, unbounded: a bounded queue issues the next one only once an
  // answer comes, which a page that is gone never gets — and one left while
  // the queue still drains sends the rest at once (wireDrain).
  async _commitMany(ids, kind, keepalive = false) {
    ids.forEach((id) => this._pending.set(id, kind));
    const bound = keepalive ? ids.length : BULK_CONCURRENCY;
    const drain = { keepalive: !!keepalive, rush: null };
    wireDrain();
    draining.add(drain);
    let outs;
    try {
      outs = await eachBounded(ids, bound, (id) => commitChatAction(id, kind, drain.keepalive), drain);
    } finally {
      draining.delete(drain);
    }
    ids.forEach((id, k) => {
      this._pending.delete(id);
      const out = outs[k] || { ok: false, reason: 'No answer' };
      if (out.ok) {
        const chat = this._chat(id);
        if (chat) {
          chat.archived = out.doc.archived !== false;
          chat.muted = out.doc.muted !== false;
          chat.list_group = deriveListGroup(chat);
        }
        this._failed.delete(id);
        shelf.muted(`chat:${id}`);
      } else {
        this._failed.set(id, { kind, reason: out.reason, unconfigured: !!out.unconfigured });
      }
    });
    this._changed(ids);
    if (ids.length === 1 && !outs[0].ok) {
      const li = this._swipe.rowEl(ids[0]);
      if (li) this._swipe.open(li, false);
    }
    return outs;
  }

  // Delete cannot be undone, so the first tap only arms it (swipe-rows.js):
  // the button then says what a second tap does — "Delete for good?", or on
  // a mail thread "Move mails to Trash?" — and the second deletes.
  _confirmDelete(id, btn) {
    if (this._swipe.confirm(id, btn)) this._deleteChat(id);
  }

  async _deleteChat(id) {
    if (!id || this._flagging) return;
    this._flagging = true;
    const busy = this._swipe.rowEl(id);
    if (busy) busy.classList.add('busy');
    try {
      await this._deleteMany([id]);
    } finally {
      this._flagging = false;
    }
    if (this._failed.has(id)) {
      const li = this._swipe.rowEl(id);
      if (li) this._swipe.open(li, false);
    }
  }

  // Erase chats, one request each (bounded): the ones erased leave the list;
  // each that was not stays, marked failed with the server's reason (the
  // gateway answers 502 and touches nothing of the chat when its messages
  // cannot all go; a 503 is a deployment without the erase capability).
  // `onEach(id, out)` hears of every answer as it comes (progress).
  async _deleteMany(ids, onEach = null) {
    const outs = await eachBounded(ids, BULK_CONCURRENCY, async (id) => {
      const out = await commitChatAction(id, 'delete');
      if (onEach) {
        try { onEach(id, out); } catch (_e) { /* progress only */ }
      }
      return out;
    });
    const gone = new Set();
    ids.forEach((id, k) => {
      const out = outs[k] || { ok: false, reason: 'No answer' };
      if (out.ok) {
        gone.add(id);
        this._failed.delete(id);
        shelf.muted(`chat:${id}`);
      } else {
        this._failed.set(id, { kind: 'delete', reason: out.reason, unconfigured: !!out.unconfigured });
      }
    });
    if (gone.size && this._data && Array.isArray(this._data.chats)) {
      this._data.chats = this._data.chats.filter((c) => !gone.has(c.id));
    }
    this._changed(ids);
    return outs;
  }

  // ── The Desk, always sorted; the Bin view ────────────────────────────────
  // There is no separate triage view (issue #505): the Desk itself shows the
  // stored sorting (GET /chats/triage, asked with every refresh), in the
  // sections of DESK_SECTIONS. Opening the page starts nothing. The Triage
  // button runs a sorting now (POST /chats/triage, {again: true} for Sort
  // again) and the page polls while it works; what it changes waits behind
  // the pill like any other change. The run's status, Sort again and the
  // feedback on the sorting sit under the small "Sorting" disclosure.
  //
  // **The list holds still** (holdStill, mergeLayout): what is on screen is
  // `_layouts[view]`, the placement at the last merge. A refresh changes the
  // rows' contents in place (a count, a preview), but inserts, removes and
  // reorders nothing: new rows and rows the sorting moved wait behind the
  // pill ("3 new · show"), and a row taken away elsewhere greys out with its
  // reason. The pill, returning to the page (it becomes visible again) and
  // the user's own switches (the Shelf checkbox, the filter, the view) merge
  // everything; the user's own act on rows merges just those rows, so what
  // they did shows at once and nothing else moves. Rows a pill or a return
  // brought in carry a "new" mark until the next merge. Section actions act
  // on the rows on screen (`_sectionAct`), never on what the section holds
  // by now.

  // The layout to show for the view, merged as asked since the last render.
  _layoutFor(view, live) {
    let layout = this._layouts[view];
    const merge = this._merge[view];
    if (!layout || (view === 'desk' && this._triReady === false) || merge) {
      const next = mergeLayout(null, live);
      // The pill or a return marks what it brought in; the first layout
      // marks what came since this tab last showed the Desk; a quiet redraw
      // (the user's own switch) keeps the marks as they were.
      if (merge === 'user') this._fresh[view] = this._freshAgainst(layout, next);
      else if (merge === 'initial' && view === 'desk' && this._baseline) {
        this._fresh[view] = this._freshAgainst(this._baseline, next);
      } else if (merge !== 'quiet') this._fresh[view] = new Set();
      layout = next;
      this._merge[view] = '';
    } else if (this._mergeIds.size) {
      layout = mergeLayout(layout, live, [...this._mergeIds]);
    }
    this._mergeIds.clear();
    this._layouts[view] = layout;
    if (view === 'desk' && this._triReady && this._full) this._saveBaseline(layout);
    return layout;
  }

  // The rows `next` places that `before` did not have there: the "new" marks.
  _freshAgainst(before, next) {
    const was = before ? sectionMap(before) : new Map();
    const out = new Set();
    for (const sec of next.order) {
      for (const id of next.ids[sec] || []) {
        // A shelved row mixed in is never marked new.
        if (sec === 'recent' && this._shelvedNow(id)) continue;
        // New arrivals and With Ara are the mixed section's Desk rows: a
        // row that only changed between them and it (the checkbox) is not new.
        const before = was.get(id);
        const same = before === sec || (sec === 'recent' && MIXED_WITH_SHELF.includes(before))
          || (before === 'recent' && MIXED_WITH_SHELF.includes(sec));
        if (!same) out.add(id);
      }
    }
    return out;
  }

  // Whether a chat is on the Shelf as the last answer has it.
  _shelvedNow(id) {
    const c = ((this._data && this._data.chats) || []).find((x) => x && x.id === id);
    return !!c && tabOf(c) === 'shelf';
  }

  // What the Desk showed, kept for this tab's session: coming back to the
  // page (from a chat, a reload) marks what arrived or moved since.
  _saveBaseline(layout) {
    try {
      sessionStorage.setItem(SEEN_KEY, JSON.stringify(layout));
    } catch (_e) { /* no session storage: no marks on return */ }
  }

  _loadBaseline() {
    try {
      const doc = JSON.parse(sessionStorage.getItem(SEEN_KEY) || 'null');
      if (doc && Array.isArray(doc.order) && doc.ids && typeof doc.ids === 'object') return doc;
    } catch (_e) { /* none */ }
    return null;
  }

  // Merge everything into the view on the next render: `kind` 'user' (the
  // pill, a return to the page: merged rows are marked new) or 'quiet' (a
  // switch of the user's: the list is simply redrawn).
  _requestMerge(kind = 'user', views = ['desk', 'bin']) {
    for (const v of views) this._merge[v] = kind;
  }

  _showHeld() {
    this._requestMerge('user', [this._scope]);
    this._bulkArmed = false;
    this._swipe.reset();
    this._rerender();
  }

  // The Shelf checkbox: shelved rows mixed in (subdued), remembered here.
  _setShelf(on) {
    this._shelfOn = !!on;
    store(SHELF_KEY, this._shelfOn ? '1' : '0');
    if (this._selecting) this._exitSelect(true, false);
    this._requestMerge('quiet', ['desk']);
    this._swipe.reset();
    this._rerender();
  }

  // Search: over the Desk and the Shelf alike, the Bin only when asked.
  _setQuery(q) {
    const was = !!this._query.trim();
    this._query = String(q || '');
    if (this._searchMode === 'full') this._askFound();
    // Into or out of a search, the head changes (the Sorting disclosure is
    // the Desk's) and a selection ends: a whole render. Within one, only
    // the list, so the field keeps its focus and caret.
    if (this._selecting || was !== !!this._query.trim()) {
      if (this._selecting) this._exitSelect(true, false);
      this._requestMerge('quiet');
      this._rerender();
      this._refocusSearch();
      return;
    }
    this._renderPanel();
  }

  _refocusSearch() {
    const f = this.shadowRoot && this.shadowRoot.querySelector('[data-chat-search]');
    if (!f || typeof f.focus !== 'function') return;
    f.focus();
    try { f.setSelectionRange(f.value.length, f.value.length); } catch (_e) { /* not a text field here */ }
  }

  // Titles or Full text, remembered on this device. Into Full text with a
  // search typed, the server is asked at once.
  _setSearchMode(mode) {
    if (!SEARCH_MODES.includes(mode) || mode === this._searchMode) return;
    this._searchMode = mode;
    store(SEARCH_MODE_KEY, mode);
    if (mode === 'full') this._askFound(0);
    else this._dropFound();
    this._rerender();
  }

  _dropFound() {
    clearTimeout(this._foundTimer);
    this._abortFound();
    this._foundSeq += 1;
    this._found = null;
    this._foundQuery = '';
    this._foundBusy = false;
    this._foundPartial = false;
    this._foundFailed = false;
  }

  // Ask the server which chats hold each word of the search, after a pause
  // in the typing. Only the newest question's answer is kept; until it is
  // in, the list shows what the rows alone match (and says it is looking).
  _askFound(delay = FULLTEXT_DEBOUNCE_MS) {
    clearTimeout(this._foundTimer);
    const q = this._query.trim();
    if (!q) { this._dropFound(); return; }
    // Every call supersedes what is out: a slower answer for an earlier
    // search (a longer word the user has since backspaced) is dropped.
    const seq = ++this._foundSeq;
    this._abortFound();
    if (q === this._foundQuery && this._found && !this._foundPartial) {
      // Back to the search already answered: nothing to ask, nothing pending.
      this._foundBusy = false;
      return;
    }
    this._foundBusy = true;
    this._foundTimer = setTimeout(async () => {
      let body = null;
      const ctl = typeof AbortController === 'function' ? new AbortController() : null;
      this._foundAbort = ctl;
      try {
        const res = await fetch(`${FULLTEXT_URL}?q=${encodeURIComponent(q)}`,
          { cache: 'no-store', ...(ctl ? { signal: ctl.signal } : {}) });
        if (res.ok) body = await res.json();
      } catch (_e) { /* offline or superseded: the rows alone */ }
      if (this._foundAbort === ctl) this._foundAbort = null;
      if (seq !== this._foundSeq) return;
      const sets = foundSets(body);
      this._foundBusy = false;
      this._foundFailed = !sets;
      this._found = sets;
      this._foundQuery = sets ? q : '';
      this._foundPartial = !!(body && body.partial);
      this._showFound(seq);
    }, delay);
  }

  // A superseded question is cancelled, not merely ignored. The server
  // stops asking the store for it on its own, between words, once the
  // newer question has arrived (_chat_search_gen in the gateway).
  _abortFound() {
    const ctl = this._foundAbort;
    this._foundAbort = null;
    if (ctl) { try { ctl.abort(); } catch (_e) { /* already over */ } }
  }

  // Draw an answer, never under the user's hands (a swipe, the open ＋
  // menu): then again shortly, as long as it is still the newest answer.
  _showFound(seq) {
    if (seq !== this._foundSeq || !this._query.trim()) return;
    if (this._swipe.dragging || this._newOpen) {
      clearTimeout(this._foundTimer);
      this._foundTimer = setTimeout(() => this._showFound(seq), 250);
      return;
    }
    this._renderPanel();
  }

  _setSearchBin(on) {
    this._searchBin = !!on;
    if (this._selecting) this._exitSelect(true, false);
    this._rerender();
  }

  // Only the list under the head is redrawn (the search field keeps its
  // focus and caret); a whole render where the panel is not there.
  _renderPanel() {
    const panel = this.shadowRoot && this.shadowRoot.querySelector('[data-panel]');
    if (!panel || !this._data) { this._rerender(); return; }
    this._swipe.reset();
    panel.innerHTML = this._panelHtml(this._data);
    this._wire(panel);
  }

  _busyHands() {
    return !!(this._swipe.dragging || this._newOpen || this._typing());
  }

  // Whether the user is typing in the search or the feedback field: no
  // rebuild then (the next refresh picks the change up).
  _typing() {
    const a = this.shadowRoot && this.shadowRoot.activeElement;
    return !!(a && a.matches && a.matches('[data-tri-fb], [data-chat-search]'));
  }

  // The press: sort now (`again`: everything on the Desk again). A run
  // already going is shown as it is; the answer carries the state either way.
  async _startTriage(again) {
    this._triMsg = '';
    try {
      const res = await fetch(TRIAGE_URL, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(again ? { again: true } : {}),
      });
      const doc = await res.json().catch(() => ({}));
      if (!res.ok) {
        this._triMsg = (doc && doc.error) ? `Triage could not start: ${doc.error}.`
          : `Triage could not start (the server answered ${res.status}).`;
        if (doc && (doc.run || doc.entries)) this._tri = doc;
      } else {
        this._tri = doc;
      }
    } catch (_err) {
      this._triMsg = 'Triage could not start: the dashboard is offline.';
    }
    this._sortingOpen = true;
    this._rerender();
    this._triageSchedule();
  }

  // Feedback: a note on how to sort, saved for every run from now on, and
  // a run that sorts the Desk again with it (POST /chats/triage
  // {feedback}). The note is kept while the press is refused (a run busy);
  // the field is emptied once the server has it.
  async _sendTriageFeedback() {
    const text = String(this._triFb || '').trim();
    if (!text || this._triSending) return;
    this._triSending = true;
    this._triMsg = '';
    try {
      const res = await fetch(TRIAGE_URL, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ feedback: text }),
      });
      const doc = await res.json().catch(() => ({}));
      if (!res.ok) {
        this._triMsg = (doc && doc.error) ? `Feedback not saved: ${doc.error}.`
          : `Feedback not saved (the server answered ${res.status}).`;
      } else {
        this._tri = doc;
        this._triFb = '';
        if (doc.started === false) this._triMsg = 'Feedback saved — it applies once the current run is done; press Sort again then.';
      }
    } catch (_err) {
      this._triMsg = 'Feedback not saved: the dashboard is offline.';
    } finally {
      this._triSending = false;
    }
    this._rerender();
    this._triageSchedule();
  }

  // Take a note back (POST /chats/triage/notes {remove}); it starts no run.
  async _removeTriageNote(id) {
    if (!id) return;
    try {
      const res = await fetch(`${TRIAGE_URL}/notes`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ remove: id }),
      });
      if (res.ok) this._tri = await res.json();
      else this._triMsg = `Feedback not removed (the server answered ${res.status}).`;
    } catch (_err) {
      this._triMsg = 'Feedback not removed: the dashboard is offline.';
    }
    this._rerender();
  }

  // The feedback box: the saved notes, each with ✕, and a field whose words
  // become one more and sort everything again.
  _triageFeedbackHtml(busy) {
    const notes = (this._tri && Array.isArray(this._tri.notes)) ? this._tri.notes : [];
    const draft = String(this._triFb || '');
    const list = notes.length
      ? `<ul class="tri-notes">${notes.map((n) =>
        `<li><span>${esc(n.text)}</span><button type="button" class="tri-note-rm" data-tri-note-rm="${esc(n.id)}" ` +
        `title="Take this note back" aria-label="Remove note">&#10005;</button></li>`).join('')}</ul>`
      : '';
    return `<details class="tri-fb" data-tri-fb-box${this._triFbOpen ? ' open' : ''}>` +
      `<summary>Feedback on the sorting${notes.length ? ` <span class="tri-n">${notes.length}</span>` : ''}</summary>` +
      list +
      `<div class="dict-field"><textarea data-tri-fb data-dictate-field="triage-feedback" rows="2" maxlength="400" ` +
      `aria-label="Feedback on the sorting" ` +
      `placeholder="Say what it got wrong — e.g. &quot;Mails from my bank are never to be deleted.&quot;">${esc(draft)}</textarea>` +
      `${dictateButtonHtml('triage-feedback', 'Dictate feedback')}</div>` +
      // While a run is busy the note is still saved, and applies to the
      // next sort: the button says so rather than being shut.
      `<div class="tri-fb-row"><button type="button" class="tri-fb-send" data-triage="feedback"` +
      `${!draft.trim() ? ' disabled' : ''}>${busy ? 'Save for the next sort' : 'Save and sort again'}</button>` +
      `<span class="tri-fb-hint">Notes apply to every sorting from now on.</span></div>` +
      `</details>`;
  }

  // GET /chats/triage: the stored sorting. Asked with every refresh of the
  // list, and every TRIAGE_POLL_MS while a run works. Its first answer (or
  // failure) is when the Desk takes its first layout: before it, every chat
  // would be a new arrival.
  async _pollTriage() {
    this._triTimer = null;
    if (!this._full) return;
    const wasRunning = triageBusy(this._tri);
    let got = null;
    this._triAsking = true;
    try {
      const res = await fetch(TRIAGE_URL, { cache: 'no-store' });
      if (res.ok) got = await res.json();
    } catch (_err) {
      // The next refresh asks again.
    } finally {
      this._triAsking = false;
    }
    // The same answer as last time changes nothing on screen: no rebuild.
    const sig = got ? JSON.stringify(got) : this._triSig;
    const changed = sig !== this._triSig;
    if (got) { this._tri = got; this._triSig = sig; }
    const first = !this._triReady;
    if (first) {
      this._triReady = true;
      this._requestMerge('initial', ['desk']);
    }
    // Sorting done or a note landed: the list too (a staged draft shows on
    // the row).
    if (wasRunning && !triageBusy(this._tri)) this.load();
    if (first || changed) this._refreshView();
    this._triageSchedule();
  }

  _triageSchedule() {
    // While a run sorts or a note is on its way.
    if (this._triTimer || !this._full || !triageBusy(this._tri)) return;
    this._triTimer = setTimeout(() => this._pollTriage(), TRIAGE_POLL_MS);
  }

  // What the Sorting disclosure says about the run.
  _triageStatus() {
    const t = this._tri;
    if (this._triMsg) return { text: this._triMsg, err: true };
    if (!t) return { text: this._triReady ? 'The sorting could not be loaded.' : 'Loading the sorting…' };
    if (t.enabled === false) return { text: 'Triage is switched off on this deployment (CHAT_TRIAGE).', err: true };
    const run = t.run || {};
    const writing = Object.values(t.entries || {}).filter((e) =>
      e && e.followup && ['queued', 'working'].includes(e.followup.state)).length;
    const notes = writing ? ` Ara is still writing ${writing === 1 ? 'her note on 1 chat' : `notes on ${writing} chats`}.` : '';
    if (t.running || run.state === 'running') {
      const n = Number(run.sorted || 0) + Number(run.failed || 0);
      return { text: `Sorting ${n} of ${Number(run.total || 0)} chats…${notes}`, busy: true };
    }
    if (run.state === 'failed' || run.state === 'interrupted') {
      return { text: 'The last sorting did not finish — Sort again picks it up.', err: true };
    }
    if (run.state === 'done') {
      const when = run.finished ? ` ${fmtAge(run.finished)}` : '';  // fmtAge says "ago"
      const failed = Number(run.failed || 0) ? ` ${Number(run.failed)} could not be sorted.` : '';
      const fresh = Number(run.total || 0) === 0 ? 'Nothing new to sort.' : `Sorted${when}.`;
      return { text: `${fresh}${failed}${notes}`, busy: !!writing };
    }
    return { text: 'Not sorted yet.' };
  }

  // The note under a sorted row: what the sorting said, and on an action
  // chat Ara's own note — on its way, written, or not come.
  _triageNoteHtml(item) {
    const e = item.entry;
    const lines = [];
    if (item.why) lines.push(`<span class="tn-why">${esc(item.why)}</span>`);
    if (e && e.note && !item.why) lines.push(`<span class="tn-sort">${esc(e.note)}</span>`);
    const fu = e && !item.why ? e.followup : null;
    if (fu) {
      if (fu.state === 'done' && fu.text) {
        lines.push(`<span class="tn-ara"><b>Ara:</b> ${esc(fu.text)}</span>`);
      } else if (fu.state === 'queued' || fu.state === 'working') {
        lines.push('<span class="tn-ara working">Ara is looking at it…</span>');
      } else if (fu.state === 'skipped') {
        lines.push('<span class="tn-ara off">Ara has not looked at this one (too many at once) — open it and ask her.</span>');
      } else if (fu.state === 'failed' || fu.state === 'interrupted') {
        lines.push('<span class="tn-ara off">Ara\'s note did not come — open the chat and ask her.</span>');
      }
    }
    return lines.length ? `<span class="tnote">${lines.join('')}</span>` : '';
  }

  // The small "Sorting" disclosure on the Desk: the sweep's or the run's
  // line as its summary; inside, the status, Sort again and the feedback.
  _sortingHtml() {
    const st = this._triageStatus();
    const busy = triageBusy(this._tri);
    const sweep = sweepText(this._tri);
    const summary = sweep || st.text;
    return `<details class="sorting" data-sorting${this._sortingOpen ? ' open' : ''}>` +
      `<summary><span class="sorting-label">Sorting</span> <span class="sorting-line${
        st.err ? ' err' : ''}${busy ? ' busy' : ''}">${esc(summary)}</span></summary>` +
      `<p class="tri-status${st.err ? ' err' : ''}${st.busy ? ' busy' : ''}" role="status">${esc(st.text)}</p>` +
      `<div class="tri-head"><button type="button" class="tri-again" data-triage="again"${busy ? ' disabled' : ''} ` +
      'title="Sort every chat on the Desk again, also those sorted before">Sort again</button></div>' +
      this._triageFeedbackHtml(busy) + '</details>';
  }

  // The view's sections as they are on screen: the head of each, its rows
  // (or none, closed), and its action over the rows shown.
  _panelHtml(d) {
    const all = Array.isArray(d.chats) ? d.chats : [];
    if (this._query.trim()) return this._searchHtml(all);
    const passes = (c) => this._passes(c);
    const bin = this._scope === 'bin';
    const live = bin ? binPlacement(all, { passes })
      : deskPlacement(all, (this._tri && this._tri.entries) || {},
        { shelf: this._shelfOn, passes, waiting: sweepWaiting(this._tri) });
    const layout = this._layoutFor(this._scope, live);
    const hs = holdStill(layout, live);
    this._held = hs;
    const byId = new Map(all.map((c) => [c.id, c]));
    const shownChats = [];
    for (const s of hs.sections) for (const r of s.rows) if (byId.has(r.id)) shownChats.push(byId.get(r.id));
    const accountsOf = accountsByName(shownChats);
    const titles = Object.fromEntries([...DESK_SECTIONS, ...BIN_SECTIONS].map((s) => [s.id, s]));
    this._onScreen = [];
    this._sectionRows = {};
    this._sectionAct = {};
    const shownIds = [];
    const live2 = new Map(live.order.map((s) => [s, live.ids[s] || []]));
    const body = hs.sections.map((sec) => {
      const def = titles[sec.id] || { id: sec.id, title: sec.id };
      const rows = sec.rows.filter((r) => !this._pending.has(r.id));
      if (!rows.length) return '';
      const closed = this._triClosed.has(sec.id);
      const usable = rows.filter((r) => !r.gone && byId.has(r.id));
      const act = usable.filter((r) => !r.moved && !(byId.get(r.id) || {}).starred).map((r) => r.id);
      this._sectionRows[sec.id] = closed ? [] : usable.map((r) => r.id);
      this._sectionAct[sec.id] = closed ? [] : act;
      if (!closed) usable.forEach((r) => this._onScreen.push(byId.get(r.id)));
      let bulk = '';
      const busy = this._sectionBusy && this._sectionBusy.sec === sec.id ? this._sectionBusy : null;
      if (closed) {
        // A closed section offers nothing over rows that are not on screen
        // (not even the progress of a Shelve all / Bin all under way).
      } else if (busy) {
        // Under way: no second tap until every request has answered.
        bulk = `<button type="button" class="tri-all ${def.act || ''} busy" disabled aria-busy="true">${
          esc(`${busy.verb}… ${Math.min(busy.done, busy.total)} of ${busy.total}`)}</button>`;
      } else if (this._selecting && usable.length) {
        // While selecting, the bar is the one place that acts: the section
        // picks its rows instead ("Select all", or none once all are).
        const every = usable.every((r) => this._selected.has(r.id));
        bulk = `<button type="button" class="tri-all pick" data-tri-pick="${sec.id}">${
          every ? 'Select none' : 'Select all'}</button>`;
      } else if (def.act && act.length) {
        const held = hs.held[sec.id] || 0;
        bulk = `<button type="button" class="tri-all ${def.act}" data-tri-all="${sec.id}">${
          esc(sectionActionText(def.label, act.length, held))}</button>`;
      }
      // Closed, Starred keeps a dot when something in it is new.
      const dot = closed && sec.id === 'starred' && (live2.get('starred') || []).some((id) => somethingNew(byId.get(id)))
        ? '<span class="sec-dot" role="img" aria-label="Something new"></span>' : '';
      // "see Ara" only where her follow-ups write notes (CHAT_TRIAGE_FOLLOWUPS;
      // off by default): an action row opens on her pane only when it has one.
      const ara = sec.id === 'action' && rows.some((r) => araWrites({ entry: (live.meta[r.id] || {}).entry }));
      const items = closed ? '' : rows.map((r) => {
        const c = byId.get(r.id);
        if (r.gone || !c) {
          const was = this._known.get(r.id);
          return this._goneRowHtml(r.id, was,
            c && this._inView(c) && !this._passes(c) ? 'Hidden by the filter now' : goneReason(c));
        }
        shownIds.push(r.id);
        const meta = live.meta[r.id] || { entry: null, why: '' };
        const item = { chat: c, entry: meta.entry, why: meta.why };
        const href = sec.id === 'action' && araWrites(item)
          ? `/chat.html?id=${encodeURIComponent(c.id)}&pane=ara` : '';
        const note = (r.moved ? `<span class="tnote"><span class="tn-why">${
          esc(movedNote(live, r.id))}</span></span>` : '') +
          (['action', 'archive', 'delete', 'fresh'].includes(sec.id)
            || (sec.id === 'recent' && !meta.shelved) ? this._triageNoteHtml(item) : '');
        return this._rowHtml(c, bin ? 'bin' : listGroup(c), accountsOf, {
          note, href, shelved: sec.id === 'recent' && tabOf(c) === 'shelf',
          fresh: (this._fresh[this._scope] || new Set()).has(r.id),
        });
      }).join('');
      return `<section class="tri-sec ${sec.id}${closed ? ' closed' : ''}" aria-labelledby="tri-${sec.id}">` +
        `<div class="tri-sec-head"><h3 id="tri-${sec.id}">` +
        `<button type="button" class="tri-toggle" data-tri-toggle="${sec.id}" aria-expanded="${!closed}" ` +
        `aria-controls="tri-list-${sec.id}" title="${closed ? 'Show' : 'Hide'} these">` +
        `<span class="tri-caret" aria-hidden="true">${closed ? '&#9656;' : '&#9662;'}</span>` +
        `${esc(def.title)}${ara ? ' — see Ara' : ''} ` +
        `<span class="tri-n">${usable.length}</span>${dot}</button></h3>${bulk}</div>` +
        (closed ? '' : `<ul class="list" id="tri-list-${sec.id}">${items}</ul>`) + '</section>';
    }).join('');
    this._shownIds = shownIds;
    // A selection is of rows on screen.
    if (this._selecting) {
      const here = new Set(this._onScreen.map((c) => c.id));
      for (const id of [...this._selected]) if (!here.has(id)) this._selected.delete(id);
    }
    const pill = pillText(hs.arrivals, hs.changes);
    const pillHtml = pill ? `<button type="button" class="pill" data-merge>${esc(pill)}</button>` : '';
    if (!body) {
      const filtered = all.some((c) => this._inView(c) && !this._passes(c));
      return pillHtml + `<p class="muted">${filtered ? 'Nothing here matches the filter.' : this._emptyText(all.length > 0)}</p>`;
    }
    return pillHtml + body;
  }

  // A row taken away elsewhere: greyed, its reason in place of the preview,
  // nothing to swipe or open; it leaves on the next merge.
  _goneRowHtml(id, was, reason) {
    const name = was ? was.name : '';
    return `<li class="gone" data-gone="${esc(id)}"><div class="row">` +
      (was ? avatarHtml(was) : '<span class="av" aria-hidden="true"></span>') +
      `<span class="name">${esc(name)}</span><span class="when"></span>` +
      `<span class="prev"><span class="pv-gone">${esc(reason)}</span></span></div></li>`;
  }

  // Search results: every match on the Desk and the Shelf, with the Bin's
  // when asked — one list, newest first, shelved and binned rows subdued.
  _searchHtml(all) {
    const full = this._searchMode === 'full';
    const found = full && this._foundQuery === this._query.trim() ? this._found : null;
    const hits = all.filter((c) => !this._pending.has(c.id) && matchesQuery(c, this._query, found)
      && (this._searchBin || tabOf(c) !== 'bin')).sort(byActivity);
    const accountsOf = accountsByName(hits);
    this._onScreen = hits;
    this._shownIds = hits.map((c) => c.id);
    this._sectionRows = {};
    this._sectionAct = {};
    this._held = null;
    if (this._selecting) {
      const here = new Set(this._shownIds);
      for (const id of [...this._selected]) if (!here.has(id)) this._selected.delete(id);
    }
    // In Full text, what the count stands on: the server still looking, or
    // its answer short of a part (the rows alone then, or threads only).
    const skipped = notSearched(this._query, found);
    const note = !full ? ''
      : this._foundBusy ? ' · searching messages…'
        : this._foundFailed ? ' · message search unavailable, titles only'
          : (this._foundPartial ? ' · some chats not searched (store unavailable)' : '') +
            (skipped.length ? ` · not searched in messages: ${skipped.map((w) => `“${w}”`).join(' ')}` : '');
    if (!hits.length) {
      return `<p class="muted">Nothing found${this._searchBin ? '' : ' on the Desk or the Shelf'}${esc(note)}.</p>`;
    }
    const rows = hits.map((c) => this._rowHtml(c, tabOf(c) === 'bin' ? 'bin' : listGroup(c), accountsOf,
      { shelved: tabOf(c) !== 'desk' })).join('');
    return `<p class="found" role="status">${hits.length} found${esc(note)}</p><ul class="list">${rows}</ul>`;
  }

  _toggleTriageSection(id) {
    if (![...DESK_SECTIONS, ...BIN_SECTIONS].some((sec) => sec.id === id)) return;
    if (this._triClosed.has(id)) this._triClosed.delete(id);
    else this._triClosed.add(id);
    store(TRIAGE_CLOSED_KEY, JSON.stringify([...this._triClosed]));
    this._bulkArmed = false;
    this._swipe.reset();
    this._rerender();
  }

  // A section's "Select all" while selecting: all of its rows on screen, or
  // — all of them selected already — none.
  _pickTriageSection(id) {
    if (!this._selecting || this._triClosed.has(id)) return;
    const ids = (this._sectionRows && this._sectionRows[id]) || [];
    if (!ids.length) return;
    const every = ids.every((x) => this._selected.has(x));
    ids.forEach((x) => (every ? this._selected.delete(x) : this._selected.add(x)));
    this._anchor = null;
    this._bulkArmed = false;
    this._rerender();
  }

  // "Shelve all" and "Bin all", each with one Undo for the section, over the
  // rows the section shows — the snapshot on screen, never what the section
  // holds by now. Nothing a section offers erases: the Bin keeps every chat
  // for its grace period (issue #505).
  async _sectionAll(sec) {
    if (this._flagging || !this._data) return;
    const def = DESK_SECTIONS.find((s) => s.id === sec);
    const ids = (this._sectionAct && this._sectionAct[sec]) || [];
    if (!def || !def.act || !ids.length) return;
    // Binning a mail thread can take a while: the section shows the progress
    // from the tap on, and how far, instead of the button over rows still
    // being moved.
    const progress = { sec, verb: SECTION_BUSY_VERB[def.act] || 'Working', total: ids.length, done: 0 };
    this._sectionBusy = progress;
    try {
      await this._runBulk([...ids], def.act, () => {
        progress.done += 1;
        // Not over a hand at work (a drag, the search or feedback field
        // being typed in): the count catches up on the next answer.
        if (this._sectionBusy === progress && !this._busyHands()) this._rerender();
      });
    } finally {
      if (this._sectionBusy === progress) this._sectionBusy = null;
      this._rerender();
    }
  }

  // ── Multi-select ───────────────────────────────────────────────────────────
  // A long press on a row (or the list's Select) starts it, with that row
  // selected; a tap — or Space on a focused row — then toggles a row, and a
  // Shift-click on a wide screen selects the range from the last one. The
  // bar says how many and offers what the tab's tray offers, for all of
  // them. Esc, Cancel, the back gesture and a tab switch end it; a row that
  // leaves the tab (a poll) leaves the selection.
  _enterSelect(id) {
    if (!this._full) return;
    if (!this._selecting) {
      // The bar takes over from the sections' own buttons.
      this._selecting = true;
      this._selected = new Set();
      try { history.pushState({ ...(history.state || {}), chatsSelect: true }, ''); } catch (_e) { /* none */ }
    }
    if (id) {
      this._selected.add(id);
      this._anchor = id;
    }
    this._bulkArmed = false;
    this._swipe.reset();
    this._rerender();
  }

  // `back`: take the mode's history entry off too (not when the back
  // gesture already did); `render` false for a caller that renders next.
  _exitSelect(back = true, render = true) {
    if (!this._selecting) return;
    this._selecting = false;
    this._selected = new Set();
    this._anchor = null;
    this._bulkArmed = false;
    try {
      if (back && history.state && history.state.chatsSelect) history.back();
    } catch (_e) { /* none */ }
    if (render) this._rerender();
  }

  _toggleSelect(id, e) {
    if (!this._selecting || !id) return;
    const range = e && e.shiftKey && this._anchor && isWideFrame()
      && this._shownIds.includes(this._anchor) && this._shownIds.includes(id);
    if (range) {
      const a = this._shownIds.indexOf(this._anchor);
      const b = this._shownIds.indexOf(id);
      this._shownIds.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((x) => this._selected.add(x));
    } else if (this._selected.has(id)) {
      this._selected.delete(id);
    } else {
      this._selected.add(id);
    }
    this._anchor = id;
    this._bulkArmed = false;
    this._rerender();
  }

  // A row hidden or shown again by a deferred action: the tabs count rows.
  _hidden() {
    this._dirty = true;
    this._swipe.reset();
    this._rerender();
  }

  _rerender() {
    if (this._data) this.renderState({ state: 'ok', data: this._data });
  }

  // What the bar offers on this tab for these chats: what the tray offers.
  _bulkActions(chats) {
    const all = (f) => chats.length > 0 && chats.every(f);
    const out = [];
    if (this._scope === 'bin' || all((c) => tabOf(c) === 'bin')) {
      // The Bin: back out, or shredded now (two taps) — nothing else.
      out.push('unbin', 'delete');
      return out;
    }
    // A selection holding a binned row (a search over the Bin) offers what
    // every row can take: nothing but Restore for those.
    if (chats.some((c) => tabOf(c) === 'bin')) return out;
    if (all((c) => tabOf(c) === 'shelf' && c.archived)) {
      // Shelved rows (the Shelf checkbox, a search): back to the Desk.
      out.push('restore', all((c) => c.muted) ? 'unmute' : 'mute');
    } else {
      if (all((c) => listGroup(c) === 'unread')) out.push('read');
      out.push('archive', 'mute');
    }
    out.push(all((c) => c.starred) ? 'unstar' : 'star');
    // Spam only where every chat selected is a mail thread.
    if (all(isMail)) out.push('spam');
    // A starred chat stays on the Desk: no Bin for a selection holding one.
    if (!chats.some((c) => c.starred)) out.push('bin');
    return out;
  }

  _barHtml(inScope) {
    if (!this._full) return '';
    if (!this._selecting) {
      return '<button type="button" class="sel-start" data-bulk="start" ' +
        'title="Select several chats to act on them together">Select</button>';
    }
    const chats = inScope.filter((c) => this._selected.has(c.id));
    const n = chats.length;
    const LABEL = { read: 'Mark read', archive: 'Shelve', mute: 'Mute', unmute: 'Unmute', restore: 'Restore',
      star: '&#9733; Star', unstar: 'Unstar', spam: 'Spam', delete: 'Shred', bin: 'Bin', unbin: 'Restore' };
    const btn = (what) => {
      if (what === 'delete' && this._bulkArmed) {
        return `<button type="button" class="bulk delete confirm" data-bulk="delete">${
          esc(deleteManyText(chats))}</button>`;
      }
      return `<button type="button" class="bulk ${what}" data-bulk="${what}"${n ? '' : ' disabled'}>${LABEL[what]}</button>`;
    };
    return `<div class="select-bar" role="toolbar" aria-label="Selected chats">` +
      `<span class="sel-count" role="status">${n} selected</span>` +
      `<span class="sel-acts">${this._bulkActions(chats).map(btn).join('')}</span>` +
      `<button type="button" class="bulk cancel" data-bulk="cancel">Cancel</button></div>`;
  }

  // One action on every selected chat: one request per chat (bounded), and
  // ONE Undo for the batch that writes every chat's previous state back.
  // Delete arms first (the bar's button says what the second tap does);
  // Spam is deferred like a single one. The chats whose request failed come
  // back marked failed, each with its reason, and the toast says how many.
  async _bulk(what) {
    if (!this._selecting || this._flagging) return;
    const inScope = this._scopeChats();
    const chats = inScope.filter((c) => this._selected.has(c.id));
    if (!chats.length || !this._bulkActions(chats).includes(what)) return;
    const ids = chats.map((c) => c.id);
    if (what === 'delete') {
      if (!this._bulkArmed) {
        this._bulkArmed = true;
        this._rerender();
        return;
      }
      this._exitSelect(true, false);
      this._flagging = true;
      try {
        await this._deleteMany(ids);
      } finally {
        this._flagging = false;
      }
      return;
    }
    this._exitSelect(true, false);
    if (what === 'spam') {
      ids.forEach((id) => { this._pending.set(id, 'spam'); this._failed.delete(id); });
      this._hidden();
      offerUndo(`${ACTIONS.spam.done} ${ids.length}`, () => {
        ids.forEach((id) => this._pending.delete(id));
        this._hidden();
      }, {
        commit: async (keepalive) => {
          const outs = await this._commitMany(ids, 'spam', keepalive);
          const ok = outs.filter((o) => o && o.ok).length;
          // A page on its way out has no one to tell.
          if (!keepalive && ok < ids.length) {
            showNotice(`${ACTIONS.spam.done} ${ok} of ${ids.length} — ${ids.length - ok} failed`);
          }
        },
      });
      return;
    }
    await this._runBulk(ids, what);
  }

  // A flag or read action on many chats (the selection's bar, triage's
  // "Archive all"): one request per chat (bounded), the failed ones marked
  // with their reasons, and ONE Undo that writes every chat's previous state
  // back.
  // `onEach(id, out)` hears of every answer as it comes (progress).
  async _runBulk(ids, what, onEach = null) {
    this._flagging = true;
    this._rerender();
    let outs;
    try {
      outs = await eachBounded(ids, BULK_CONCURRENCY, async (id) => {
        let out;
        try {
          out = await this._applyOne(id, what);
        } catch (err) {
          out = { ok: false, reason: String((err && err.message) || err) };
        }
        if (onEach) {
          try { onEach(id, out); } catch (_e) { /* progress only */ }
        }
        return out;
      });
    } finally {
      this._flagging = false;
    }
    ids.forEach((id, k) => {
      if (outs[k] && outs[k].ok) this._failed.delete(id);
      else this._failed.set(id, { kind: what, reason: (outs[k] && outs[k].reason) || 'No answer' });
    });
    this._changed(ids);
    const undos = outs.filter((o) => o && o.ok && o.undo).map((o) => o.undo);
    const ok = outs.filter((o) => o && o.ok).length;
    const said = ok === ids.length ? `${ACTIONS[what].done} ${ok}`
      : `${ACTIONS[what].done} ${ok} of ${ids.length} — ${ids.length - ok} failed`;
    if (!undos.length) {
      if (ok < ids.length) showNotice(said);
      return;
    }
    offerUndo(said, async () => {
      this._flagging = true;
      try {
        await eachBounded(undos, BULK_CONCURRENCY, (undo) => undo());
      } finally {
        this._flagging = false;
      }
      this._changed(ids);
    });
  }

  // One chat of a bulk action: `{ok, undo}` (undo writes its previous state
  // back) or `{ok: false, reason}` — the server's sentence where it gave one.
  async _applyOne(id, what) {
    const chat = this._chat(id);
    if (what === 'read') {
      const seen = chat ? chat.inbound_seq : undefined;
      const before = chat ? { unread: chat.unread } : { unread: 0 };
      const res = await fetch(`/chats/${encodeURIComponent(id)}/read`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(Number.isInteger(seen) ? { seen } : {}),
      });
      if (!res.ok) {
        return { ok: false, reason: await reasonOf(res, res.status === 409
          ? 'A message came in since — nothing was marked read.' : `The server answered ${res.status}.`) };
      }
      const doc = await res.json();
      if (chat) this._adoptRead(chat, doc, 0);
      shelf.observe(`chat:${id}`, { unread: chat ? Number(chat.unread) || 0 : 0 });
      const undo = Object.prototype.hasOwnProperty.call(doc || {}, 'previous')
        ? async () => {
          const r = await fetch(`/chats/${encodeURIComponent(id)}/read`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ restore: doc.previous == null ? null : doc.previous, marked: doc.last_read }),
          });
          const c = this._chat(id);
          if (r.ok && c) this._adoptRead(c, await r.json(), Number(before.unread) || 0);
          return { ok: r.ok };
        } : null;
      return { ok: true, undo };
    }
    const flags = FLAGS[what];
    // Undo writes back what the row had; `binned` only where the Bin is
    // involved (the action bins, or the chat was binned).
    const before = chat ? { archived: !!chat.archived, muted: !!chat.muted, starred: !!chat.starred,
      ...((chat.binned_at || 'binned' in flags) ? { binned: !!chat.binned_at } : {}) } : null;
    const out = await this._postFlags(id, flags);
    if (!out.ok) return out;
    return {
      ok: true,
      undo: before ? async () => this._postFlags(id, before) : null,
    };
  }

  // POST /chats/<id>/flags, and the answer onto the row and the shelf:
  // `{ok}` or `{ok: false, reason}`.
  async _postFlags(id, flags) {
    const res = await fetch(`/chats/${encodeURIComponent(id)}/flags`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(flags),
    });
    if (!res.ok) return { ok: false, reason: await reasonOf(res, `The server answered ${res.status}.`) };
    const doc = await res.json();
    const chat = this._chat(id);
    if (chat) {
      chat.archived = !!doc.archived; chat.muted = !!doc.muted; chat.starred = !!doc.starred;
      chat.binned_at = doc.binned_at || null;
      chat.list_group = deriveListGroup(chat);
    }
    if (doc.muted) shelf.muted(`chat:${id}`);
    else if (doc.archived) shelf.archived(`chat:${id}`, true);
    return { ok: true, doc };
  }

  // The chats on screen, as the panel lists them (the open sections' rows
  // not greyed out, or the search's): what a selection and its bar act on.
  _scopeChats() {
    const ids = new Set(this._data && Array.isArray(this._data.chats) ? this._data.chats.map((c) => c.id) : []);
    return (this._onScreen || []).filter((c) => c && ids.has(c.id) && !this._pending.has(c.id))
      .map((c) => this._chat(c.id) || c);
  }

  // Three actions over the same two flags, exactly as a conversation has:
  //
  //   Archive  out of the list, until the chat speaks again
  //   Mute     out of the list, and the next message does not bring it back
  //   Restore  back in the list, and speaking again
  //
  // and the star beside them, which moves the chat to the top of its list
  // and touches nothing else. `action` may also be a flags object: Undo
  // writes back exactly the flags the row had.
  //
  // Muting archives — the server's rule, not this button's — so both ways out
  // land in the same place and either is undone the same way. Whether a chat
  // also reaches the Herald is the triage policy's business and not this
  // button's: the two are independent, so a chat can be a news source and
  // still sit in the list.
  async _setFlags(id, action, li = null) {
    const flags = typeof action === 'string' ? FLAGS[action] : action;
    if (!id || !flags || this._flagging) return;
    const chat0 = (this._data && this._data.chats || []).find((c) => c.id === id);
    const before = chat0 ? { archived: !!chat0.archived, muted: !!chat0.muted,
      ...((chat0.binned_at || 'binned' in flags) ? { binned: !!chat0.binned_at } : {}) } : null;
    this._flagging = true;
    try {
      const res = await fetch(`/chats/${encodeURIComponent(id)}/flags`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(flags),
      });
      if (!res.ok) throw new Error(String(res.status));
      // Take the flags back from the answer rather than assuming them: muting
      // archives server-side, and this way the rule lives in one place.
      const doc = await res.json();
      const chat = (this._data && this._data.chats || []).find((c) => c.id === id);
      if (chat) {
        chat.archived = !!doc.archived; chat.muted = !!doc.muted; chat.starred = !!doc.starred;
        chat.binned_at = doc.binned_at || null;
        // Archive and Restore move the row between tabs; the server's group
        // was computed before them, so the flags just written decide it.
        chat.list_group = deriveListGroup(chat);
      }
      // The minimized-pages shelf (issue #282) follows: a muted chat leaves it
      // whatever put it there; archiving drops only what was parked by itself.
      if (doc.muted) shelf.muted(`chat:${id}`);
      else if (doc.archived) shelf.archived(`chat:${id}`, true);
      this._failed.delete(id);
      this._changed([id]);
      // What took the row out of view (or brought it back) can be taken back.
      const said = { archive: 'Shelved', mute: 'Muted', restore: 'Restored', bin: 'Moved to the Bin', unbin: 'Restored' }[action];
      if (said && before) {
        offerUndo(`${said} · ${chat ? chat.name : ''}`, () => this._setFlags(id, before));
      }
    } catch (_err) {
      // Left as it was; a row swiped out slides back, and the next swipe or
      // tap can retry.
      if (li) this._swipe.slide(li, 0);
    } finally {
      this._flagging = false;
    }
  }

  // Mark as read: POST /chats/<id>/read with `{seen}`, the `inbound_seq` of
  // the row as this list shows it. The list is up to REFRESH_MS old, and a
  // message that landed since is one the user has not been shown: the server
  // then marks nothing and answers 409, the row slides back, and the list is
  // fetched again so the row shows what came in. The client names no instant
  // of its own — the mark is the server's clock. Its answer carries the mark
  // it replaced (`previous`) and the one it set (`last_read`): Undo hands
  // both back, and the server puts the old mark back only if the chat's mark
  // is still the one this set (409 otherwise — a reply or another read moved
  // it since, and that stands).
  async _markRead(id, li = null) {
    if (!id || this._flagging) return;
    const chat0 = (this._data && this._data.chats || []).find((c) => c.id === id);
    const before = chat0 ? { unread: chat0.unread, list_group: chat0.list_group } : null;
    // A list from a server older than the field carries no count: the chat
    // is then read as it stands.
    const seen = chat0 ? chat0.inbound_seq : undefined;
    let outrun = false;
    this._flagging = true;
    try {
      const doc = await this._postRead(id, Number.isInteger(seen) ? { seen } : {});
      const chat = (this._data && this._data.chats || []).find((c) => c.id === id);
      if (chat) this._adoptRead(chat, doc, 0);
      // The count the answer left, not a zero taken for granted: a mark
      // can leave messages unread, and the shelf shows what the row does.
      const left = chat ? chat.unread : (doc && doc.unread);
      shelf.observe(`chat:${id}`, { unread: Number(left) || 0 });
      this._changed([id]);
      // Undo needs the mark this replaced; a server that does not say it
      // (one that predates the answer's `previous`) gets no Undo offered.
      if (before && Object.prototype.hasOwnProperty.call(doc, 'previous')) {
        const undo = { restore: doc.previous == null ? null : doc.previous, marked: doc.last_read };
        offerUndo(`Marked read · ${chat ? chat.name : ''}`, () => this._undoRead(id, undo, before));
      }
    } catch (err) {
      if (li) this._swipe.slide(li, 0);
      outrun = !!err && err.message === '409';
    } finally {
      this._flagging = false;
    }
    if (outrun) this.load();
  }

  async _undoRead(id, undo, before) {
    if (!id || this._flagging) return;
    this._flagging = true;
    try {
      const doc = await this._postRead(id, undo);
      const chat = (this._data && this._data.chats || []).find((c) => c.id === id);
      if (chat) this._adoptRead(chat, doc, Number(before.unread) || 0);
      shelf.observe(`chat:${id}`, { unread: chat ? Number(chat.unread) || 0 : 0 });
      this._changed([id]);
    } catch (_err) {
      // A 409 is the mark having moved on (a reply, a read elsewhere): what
      // the chat is now is what the next list shows — fetch it now.
      this.load();
    } finally {
      this._flagging = false;
    }
  }

  // The one way this list posts a read; throws on a failed answer (with the
  // status, so a caller can tell a conflict from an outage).
  async _postRead(id, body) {
    const res = await fetch(`/chats/${encodeURIComponent(id)}/read`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(String(res.status));
    return res.json();
  }

  // A read's answer onto the row: its count and group as the server now
  // states them, or — where the answer leaves one out — `unread` as given
  // and the group that follows from it.
  _adoptRead(chat, doc, unread) {
    const d = doc || {};
    chat.unread = typeof d.unread === 'number' ? d.unread : unread;
    if (typeof d.last_read === 'string' || d.last_read === null) chat.last_read = d.last_read;
    chat.list_group = LIST_GROUPS.includes(d.list_group) ? d.list_group : deriveListGroup(chat);
  }

  // A write from here landed: re-render from the list as it now stands, and
  // drop any refresh already on the wire (it answers from before the write).
  // The rows the write was about (`ids`) move to where they now belong at
  // once — what the user did shows — while everything else on screen holds
  // still (holdStill).
  _changed(ids = []) {
    this._dirty = true;
    this._swipe.reset();
    this._sig = '';
    this._epoch += 1;
    for (const id of ids) this._mergeIds.add(id);
    if (this._data) this.renderState({ state: 'ok', data: this._data });
  }

  css() {
    return `${DICTATE_CSS}
      /* Chrome-less on phones, edge to edge under the navigation like the
         threads and projects pages; a framed card again on wide screens. */
      .card { background: transparent; padding: 2px; }
      @media (min-width: 700px) {
        .card { background: var(--card, #151922); border: 1px solid var(--line, rgba(231, 235, 242, .08));
                padding: 14px 16px; }
      }
      ul.list { gap: 4px; }
      li { margin: 0; }
      /* A swipeable row (swipe-rows.js): the link slides over the layers
         underneath — the quick action on the left (uncovered by a swipe
         right), and on the right the tray of buttons (uncovered by a swipe
         left; no swipe commits Archive). The row needs an opaque
         background of its own to hide them while it rests. */
      ${SWIPE_CSS}
      li.swipe { border-radius: 12px; }
      /* Up to six actions in the tray: narrower buttons than the threads
         page's three, so most of a phone-wide row still shows beside them. */
      li.swipe .tray button { min-width: 48px; padding: 0 8px; font-size: .72rem; }
      .prev .pv-failed { color: #ff8a80; font-style: normal; }
      /* Multi-select: the bar over the list, and a check in place of the
         avatar on every row while selecting. */
      .sel-start { display: block; margin: 0 0 8px auto; background: transparent; border: 0;
                   color: var(--accent, #6ea8fe); font: inherit; font-size: .8rem; cursor: pointer; }
      .select-bar { position: sticky; top: 0; z-index: 4; display: flex; flex-wrap: wrap; align-items: center;
                    gap: 6px; padding: 6px 8px; margin-bottom: 8px; border-radius: 12px;
                    background: var(--card-2, #1c2230); }
      .sel-count { font-weight: 600; font-size: .85rem; margin-right: auto; }
      .sel-acts { display: flex; flex-wrap: wrap; gap: 4px; }
      .bulk { border: 0; border-radius: 8px; padding: 6px 9px; cursor: pointer; font: inherit;
              font-size: .76rem; font-weight: 600; background: var(--card, #151922); color: var(--fg, #e7ebf2); }
      .bulk:disabled { opacity: .45; cursor: default; }
      .bulk.delete { background: #d0564f; color: #fff; }
      .bulk.delete.confirm { background: #a8322c; }
      .bulk:focus-visible, .sel-start:focus-visible { outline: 2px solid var(--fg, #e7ebf2); outline-offset: 1px; }
      .sel-mark { grid-row: 1 / 3; width: 40px; height: 40px; border-radius: 50%; display: inline-flex;
                  align-items: center; justify-content: center; border: 2px solid var(--muted, #8b93a3);
                  box-sizing: border-box; color: #0b0d12; font-weight: 800; }
      .row.has-people .sel-mark { grid-row: 1 / 4; }
      .sel-mark.on { background: var(--accent, #6ea8fe); border-color: var(--accent, #6ea8fe); }
      li.swipe.selected .row { background: rgba(110, 168, 254, .14); }
      li.swipe .row { background: var(--card, #151922); }
      li.swipe .row:hover { background: var(--card-2, #1c2230); }
      .row { display: grid; grid-template-columns: auto minmax(0, 1fr) auto;
             grid-template-rows: auto auto; align-items: center; column-gap: 10px; row-gap: 1px;
             padding: 8px 10px; border-radius: 12px; text-decoration: none; color: var(--fg, #e7ebf2);
             background: transparent; -webkit-tap-highlight-color: transparent; }
      .row:hover { background: var(--card-2, #1c2230); }
      .av { grid-row: 1 / 3; position: relative; width: 40px; height: 40px; border-radius: 50%;
            display: inline-flex; align-items: center; justify-content: center;
            color: rgba(255, 255, 255, .92); font-size: .85rem; font-weight: 700; }
      .ch { position: absolute; right: -3px; bottom: -3px; width: 16px; height: 16px;
            border-radius: 50%; display: inline-flex; align-items: center; justify-content: center;
            font-size: .58rem; font-weight: 800; color: #fff;
            border: 2px solid var(--bg, #0b0d12); box-sizing: content-box; }
      @media (min-width: 700px) { .ch { border-color: var(--card, #151922); } }
      .name { font-weight: 600; min-width: 0; overflow: hidden; text-overflow: ellipsis;
              white-space: nowrap; }
      .name .star-mark { margin-right: 5px; }
      /* Which account this row is, shown only when a name repeats within a
         channel. Quiet and inline: it disambiguates, it is not a second name. */
      .name .acct { margin-left: 6px; font-weight: 400; font-size: .72rem;
                    color: var(--muted, #8b93a3); }
      .when { grid-column: 3; color: var(--muted, #8b93a3); font-size: .72rem; white-space: nowrap; }
      .row.has-unread .when { color: var(--accent, #6ea8fe); }
      .prev { grid-column: 2; color: var(--muted, #8b93a3); font-size: .8rem; line-height: 1.35;
              min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .prev .pv-who { color: var(--fg, #e7ebf2); opacity: .75; }
      .prev .pv-draft { color: var(--accent, #6ea8fe); font-style: italic; }
      .prev .pv-removed { font-style: italic; }
      .prev .pv-pending { color: var(--outbound, #f0b45e); }
      /* Whose turn (issue #505): a line under the preview. */
      .turn { grid-column: 2 / 4; font-size: .74rem; color: var(--muted, #8b93a3); min-width: 0;
              overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .turn.no-answer { color: var(--outbound, #f0b45e); }
      /* A mail thread's participants, between its subject and the preview:
         the row grows a third line, and the avatar spans all three. */
      .row.has-people { grid-template-rows: auto auto auto; }
      .row.has-people .av { grid-row: 1 / 4; }
      .ppl { grid-column: 2; grid-row: 2; color: var(--fg, #e7ebf2); opacity: .8; font-size: .76rem;
             min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .row.has-people .prev, .row.has-people .unread, .row.has-people .mute-mark { grid-row: 3; }
      .unread { grid-column: 3; justify-self: end; min-width: 18px; height: 18px; padding: 0 5px;
                border-radius: 9px; background: var(--accent, #6ea8fe); color: #0b0d12;
                font-size: .68rem; font-weight: 700; display: inline-flex;
                align-items: center; justify-content: center; }
      .unread.muted-chat { background: var(--card-2, #1c2230); color: var(--muted, #8b93a3); }
      .mute-mark { grid-column: 3; justify-self: end; color: var(--muted, #8b93a3);
                   font-size: .68rem; }
      .foot { display: flex; flex-direction: column; gap: 10px; padding-top: 12px; }
      .foot.quiet { flex-direction: row; justify-content: center; gap: 18px; }
      .foot.quiet .all-link { font-size: .78rem; color: var(--muted, #8b93a3); }
      .all-link { color: var(--accent, #6ea8fe); text-decoration: none; font-size: .85rem;
                  text-align: center; padding: 2px; }
      .all-link:hover { text-decoration: underline; }
      /* Words for a screen reader that the eye gets from the shape. */
      .vh { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0);
            white-space: nowrap; }
      /* Unread · Read · Archived — full page only; same look as the
         conversations page's filter. */
      .filter { display: flex; background: var(--card-2, #1c2230); border-radius: 12px;
                padding: 3px; margin-bottom: 10px; }
      .filter-tab { flex: 1; background: transparent; border: 0; border-radius: 9px; padding: 7px;
                    color: var(--muted, #8b93a3); cursor: pointer;
                    display: inline-flex; align-items: center; justify-content: center; gap: 6px; }
      .filter-tab:focus-visible { outline: 2px solid var(--accent, #6ea8fe); outline-offset: 1px; }
      .filter-tab.on { background: var(--accent, #6ea8fe); color: #0b0d12; font-weight: 600; }
      /* The number of unread chats, on the Unread tab. */
      .tab-count { min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px;
                   background: var(--accent, #6ea8fe); color: #0b0d12; font-size: .68rem;
                   font-weight: 700; display: inline-flex; align-items: center; justify-content: center; }
      .filter-tab.on .tab-count { background: #0b0d12; color: var(--accent, #6ea8fe); }
      /* The filter under the tabs: one of four, and what it hides. */
      .chat-filter { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 8px; }
      .cf-opt { border: 1px solid var(--line, rgba(231, 235, 242, .12)); border-radius: 999px;
                background: transparent; color: var(--muted, #8b93a3); padding: 4px 11px; cursor: pointer;
                font: inherit; font-size: .8rem; max-width: 100%; overflow: hidden; text-overflow: ellipsis;
                white-space: nowrap; }
      .cf-opt.on { background: rgba(110, 168, 254, .18); border-color: var(--accent, #6ea8fe);
                   color: var(--fg, #e7ebf2); font-weight: 600; }
      .cf-opt:disabled { opacity: .45; cursor: default; }
      .cf-opt:focus-visible, .cf-clear:focus-visible, .tri-toggle:focus-visible {
        outline: 2px solid var(--accent, #6ea8fe); outline-offset: 1px; }
      .cf-note { margin: 0 2px 8px; font-size: .78rem; color: var(--muted, #8b93a3); }
      .cf-clear { background: transparent; border: 0; padding: 0 0 0 4px; color: var(--accent, #6ea8fe);
                  cursor: pointer; font: inherit; }
      /* The tabs and the ＋ share a row; the menu drops from the ＋. */
      .list-head { display: flex; align-items: flex-start; gap: 8px; }
      .list-head .filter { flex: 1; min-width: 0; }
      .new-wrap { position: relative; flex: none; }
      .new-btn { width: 38px; height: 38px; border-radius: 12px; border: 0; cursor: pointer;
                 background: var(--outbound, #f0b45e); color: #0b0d12; font-size: 1.1rem; font-weight: 700;
                 display: inline-flex; align-items: center; justify-content: center; }
      .new-btn:focus-visible, .new-item:focus-visible { outline: 2px solid var(--fg, #e7ebf2); outline-offset: 2px; }
      .new-menu { position: absolute; right: 0; top: calc(100% + 6px); z-index: 5; min-width: 160px;
                  display: flex; flex-direction: column; padding: 4px; border-radius: 12px;
                  background: var(--card-2, #1c2230); border: 1px solid var(--line, rgba(231, 235, 242, .12));
                  box-shadow: 0 8px 24px rgba(0, 0, 0, .4); }
      .new-menu[hidden] { display: none; }
      .new-item { background: transparent; border: 0; border-radius: 8px; padding: 8px 10px; text-align: left;
                  color: var(--fg, #e7ebf2); cursor: pointer; font: inherit; font-size: .88rem; }
      .new-item:hover { background: rgba(110, 168, 254, .14); }
      /* Triage: its button beside the tabs, and its view. */
      .tri-btn { flex: none; height: 38px; padding: 0 12px; border-radius: 12px; border: 0; cursor: pointer;
                 background: var(--card-2, #1c2230); color: var(--accent, #6ea8fe); font: inherit;
                 font-size: .85rem; font-weight: 600; }
      .tri-btn:focus-visible, .tri-back:focus-visible, .tri-again:focus-visible, .tri-all:focus-visible {
        outline: 2px solid var(--fg, #e7ebf2); outline-offset: 1px; }
      .tri-head { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
      .tri-title { flex: 1; margin: 0; font-size: 1.05rem; }
      .tri-back, .tri-again { background: transparent; border: 0; color: var(--accent, #6ea8fe); font: inherit;
                              font-size: .85rem; cursor: pointer; padding: 6px 4px; }
      .tri-again:disabled { opacity: .45; cursor: default; }
      .tri-status { margin: 0 0 10px; font-size: .8rem; color: var(--muted, #8b93a3); }
      .tri-status.err { color: #ff8a80; }
      .tri-status.busy::before { content: ""; display: inline-block; width: 7px; height: 7px; margin-right: 6px;
                                 border-radius: 50%; background: var(--accent, #6ea8fe); vertical-align: middle;
                                 animation: tri-pulse 1.2s ease-in-out infinite; }
      @keyframes tri-pulse { 50% { opacity: .25; } }
      @media (prefers-reduced-motion: reduce) { .tri-status.busy::before { animation: none; } }
      .tri-sec { margin-bottom: 14px; }
      .tri-sec-head { display: flex; align-items: center; gap: 8px; margin: 0 2px 6px; }
      .tri-sec-head h3 { flex: 1; margin: 0; font-size: .85rem; font-weight: 600; color: var(--fg, #e7ebf2); }
      .tri-sec.action .tri-sec-head h3 { color: var(--outbound, #f0b45e); }
      .tri-n { margin-left: 4px; font-weight: 400; color: var(--muted, #8b93a3); }
      /* The heading is the section's switch: closed, only it is left. */
      .tri-toggle { display: flex; align-items: baseline; gap: 6px; width: 100%; background: transparent;
                    border: 0; padding: 4px 0; color: inherit; font: inherit; text-align: left; cursor: pointer; }
      .tri-caret { flex: none; width: 1em; color: var(--muted, #8b93a3); }
      .tri-sec.closed { margin-bottom: 6px; }
      .tri-all.pick { background: var(--card-2, #1c2230); color: var(--fg, #e7ebf2); }
      .tri-all { border: 0; border-radius: 8px; padding: 6px 10px; cursor: pointer; font: inherit;
                 font-size: .76rem; font-weight: 600; background: var(--card-2, #1c2230); color: var(--fg, #e7ebf2); }
      .tri-all.delete { background: #d0564f; color: #fff; }
      .tri-all.delete.confirm { background: #a8322c; }
      .tri-all.delete.busy { opacity: .75; cursor: progress; }
      /* Feedback on the sorting: saved notes, a field, a send. */
      .tri-fb { margin: 0 0 12px; padding: 8px 10px; border-radius: 12px; background: var(--card-2, #1c2230); }
      .tri-fb summary { cursor: pointer; font-size: .82rem; color: var(--accent, #6ea8fe); }
      .tri-fb summary:focus-visible { outline: 2px solid var(--fg, #e7ebf2); outline-offset: 2px; }
      .tri-notes { list-style: none; margin: 8px 0 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
      .tri-notes li { display: flex; align-items: flex-start; gap: 6px; font-size: .8rem; }
      .tri-notes li span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
      .tri-note-rm { flex: none; background: transparent; border: 0; color: var(--muted, #8b93a3); cursor: pointer;
                     font: inherit; padding: 0 4px; }
      .tri-note-rm:focus-visible { outline: 2px solid var(--fg, #e7ebf2); }
      .tri-fb textarea { box-sizing: border-box; width: 100%; margin-top: 8px; resize: vertical; min-height: 44px;
                         border-radius: 8px; border: 1px solid var(--line, rgba(231, 235, 242, .12));
                         background: var(--card, #151922); color: var(--fg, #e7ebf2); font: inherit; font-size: .85rem;
                         padding: 6px 8px; }
      .tri-fb-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 6px; }
      .tri-fb-send { border: 0; border-radius: 8px; padding: 6px 10px; cursor: pointer; font: inherit; font-size: .78rem;
                     font-weight: 600; background: var(--accent, #6ea8fe); color: #0b0d12; }
      .tri-fb-send:disabled { opacity: .45; cursor: default; }
      .tri-fb-hint { font-size: .72rem; color: var(--muted, #8b93a3); }
      /* The note under a triage row: what the sorting said, then Ara's. */
      .tnote { grid-column: 2 / 4; display: flex; flex-direction: column; gap: 2px; margin-top: 3px;
               font-size: .78rem; line-height: 1.35; white-space: normal; min-width: 0; }
      .tnote .tn-sort { color: var(--fg, #e7ebf2); opacity: .85; }
      .tnote .tn-why { color: var(--muted, #8b93a3); font-style: italic; }
      .tnote .tn-ara { color: var(--fg, #e7ebf2); padding-left: 8px; border-left: 2px solid var(--outbound, #f0b45e);
                       display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden; }
      .tnote .tn-ara.working, .tnote .tn-ara.off { color: var(--muted, #8b93a3); font-style: italic; }
      /* The head (issue #505): Desk and Shelf as checkboxes, the Bin a view. */
      .places { flex: 1; min-width: 0; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px;
                min-height: 38px; }
      .place { display: inline-flex; align-items: center; gap: 5px; font-size: .88rem; color: var(--muted, #8b93a3);
               cursor: pointer; }
      .place.on { color: var(--fg, #e7ebf2); font-weight: 600; }
      .place input { accent-color: var(--accent, #6ea8fe); margin: 0; }
      .place-bin, .place-back, .rules-btn { background: transparent; border: 0; color: var(--accent, #6ea8fe);
               font: inherit; font-size: .85rem; cursor: pointer; padding: 6px 4px; }
      .place-title { margin: 0; font-size: 1rem; }
      .bin-count { color: var(--muted, #8b93a3); font-size: .75rem; }
      .rules-btn { flex: none; height: 38px; }
      .place-bin:focus-visible, .place-back:focus-visible, .rules-btn:focus-visible, .pill:focus-visible {
        outline: 2px solid var(--fg, #e7ebf2); outline-offset: 1px; }
      /* Search: Desk and Shelf alike, the Bin when asked. */
      .search-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin: 8px 0; }
      .search-field { flex: 1; min-width: 180px; }
      .search-field input { width: 100%; box-sizing: border-box; border-radius: 10px; padding: 7px 10px;
                            border: 1px solid var(--line, rgba(231, 235, 242, .12)); background: var(--card-2, #1c2230);
                            color: var(--fg, #e7ebf2); font: inherit; font-size: .88rem; }
      .search-bin { font-size: .78rem; color: var(--muted, #8b93a3); display: inline-flex; gap: 4px; align-items: center; }
      .search-mode { display: inline-flex; border: 1px solid var(--line, rgba(231, 235, 242, .12)); border-radius: 8px; overflow: hidden; }
      .search-mode button { background: none; border: 0; color: var(--muted, #8b93a3); font: inherit; font-size: .78rem;
                            padding: 4px 9px; cursor: pointer; }
      .search-mode button.on { background: var(--card-2, #1c2230); color: var(--fg, #e7ebf2); }
      .search-mode button:focus-visible { outline: 2px solid var(--fg, #e7ebf2); outline-offset: -2px; }
      .found { margin: 0 2px 6px; font-size: .78rem; color: var(--muted, #8b93a3); }
      /* The Sorting disclosure: the run's line, Sort again, feedback. */
      .sorting { margin: 0 0 10px; font-size: .8rem; }
      .sorting > summary { cursor: pointer; color: var(--muted, #8b93a3); list-style-position: inside; }
      .sorting > summary:focus-visible { outline: 2px solid var(--fg, #e7ebf2); outline-offset: 2px; }
      .sorting-label { color: var(--accent, #6ea8fe); font-weight: 600; }
      .sorting-line.err { color: #ff8a80; }
      .sorting[open] > summary { margin-bottom: 6px; }
      /* Held back: the pill that merges what came in. */
      .pill { display: block; margin: 0 auto 10px; border: 0; border-radius: 999px; padding: 6px 14px;
              background: var(--accent, #6ea8fe); color: #0b0d12; font: inherit; font-size: .8rem; font-weight: 700;
              cursor: pointer; position: sticky; top: 4px; z-index: 3; box-shadow: 0 4px 14px rgba(0, 0, 0, .35); }
      /* A row taken away elsewhere: greyed until the next merge. */
      li.gone .row { opacity: .45; cursor: default; }
      .pv-gone { font-style: italic; }
      /* Shelved rows mixed in: subdued. */
      li.swipe.shelved .row { opacity: .62; }
      li.swipe.shelved .row:hover { opacity: .85; }
      .new-mark { display: inline-block; margin-right: 6px; padding: 0 5px; border-radius: 6px;
                  background: rgba(110, 168, 254, .2); color: var(--accent, #6ea8fe); font-size: .66rem;
                  font-weight: 700; text-transform: uppercase; vertical-align: 1px; }
      .sec-dot { display: inline-block; width: 7px; height: 7px; margin-left: 6px; border-radius: 50%;
                 background: var(--accent, #6ea8fe); vertical-align: middle; }
      .tri-sec.starred .tri-sec-head h3 { color: var(--outbound, #f0b45e); }
      .tri-sec.ara .tri-sec-head h3 { color: var(--muted, #8b93a3); }
      .tri-all.archive { background: var(--card-2, #1c2230); }
      .tri-all.bin { background: #d0564f; color: #fff; }
      .tri-all.busy { opacity: .75; cursor: progress; }
      .turn.shred { color: var(--muted, #8b93a3); }
      a.new-item { text-decoration: none; display: block; }
      /* Rules: a panel under the head. */
      .rules { margin: 8px 0; padding: 10px 12px; border-radius: 12px; background: var(--card-2, #1c2230); }
      .rules-head { display: flex; align-items: center; gap: 8px; }
      .rules-head h3 { flex: 1; margin: 0; font-size: .9rem; }
      .rules-close { background: transparent; border: 0; color: var(--muted, #8b93a3); cursor: pointer; font: inherit; }
      .rules-none { margin: 6px 0 0; color: var(--muted, #8b93a3); font-size: .82rem; }
    `;
  }

  // How many chats each group holds: the payload's own `counts` while the
  // list is as fetched, the rows themselves once a write from here moved one
  // (or where the payload carries no counts).
  _counts(d, all) {
    const given = d && d.counts;
    // A server from before the Bin states no `bin` count: none is binned.
    if (!this._dirty && given && ['unread', 'read', 'archived'].every((g) => typeof given[g] === 'number')) {
      return { unread: given.unread, read: given.read, archived: given.archived,
        bin: typeof given.bin === 'number' ? given.bin : 0 };
    }
    const n = { unread: 0, read: 0, archived: 0, bin: 0 };
    for (const c of all) n[listGroup(c)] += 1;
    return n;
  }

  // The full page's head: the Desk's checkboxes (Desk always on, Shelf on
  // or off), the way to the Bin and back, Triage, Rules, ＋ — then the
  // search and the filter. In the Bin view the head says so and leads back.
  _headHtml(counts, hidden) {
    if (!this._full) return '';
    const bin = this._scope === 'bin';
    const unread = counts && counts.unread > 0
      ? ` <span class="tab-count" title="${Number(counts.unread)} unread">${Number(counts.unread)}</span>` : '';
    const nBin = counts && counts.bin > 0 ? ` <span class="bin-count">${Number(counts.bin)}</span>` : '';
    const places = bin
      ? '<div class="places"><button type="button" class="place-back" data-scope="desk">&#8249; Desk</button>' +
        '<h3 class="place-title">Bin</h3></div>'
      : '<div class="places" role="group" aria-label="Show">' +
        `<label class="place on"><input type="checkbox" checked disabled aria-label="Desk (always shown)"> Desk${unread}</label>` +
        `<label class="place${this._shelfOn ? ' on' : ''}"><input type="checkbox" data-shelf-box${
          this._shelfOn ? ' checked' : ''}> Shelf</label>` +
        `<button type="button" class="place-bin" data-scope="bin" title="The Bin: thrown out, restorable until shredded">Bin${nBin}</button>` +
        '</div>';
    const tri = bin ? '' : '<button type="button" class="tri-btn" data-triage="run" ' +
      'title="Sort the Desk now: what needs you, what to shelve, what to bin">Triage</button>';
    const rules = '<button type="button" class="rules-btn" data-rules aria-expanded="' +
      `${!!this._rulesOpen}" title="Your standing rules: what goes straight to the Shelf or the Bin">Rules</button>`;
    const search = '<div class="search-row"><div class="dict-field line search-field">' +
      `<input type="search" data-chat-search data-dictate-field="chats-search" value="${esc(this._query)}" ` +
      `placeholder="Search conversations" aria-label="Search conversations" autocomplete="off">` +
      `${dictateButtonHtml('chats-search', 'Dictate a search')}</div>` +
      `<div class="search-mode" role="radiogroup" aria-label="What the search looks at">${
        [['titles', 'Titles', 'Names, people and the last message'],
          ['full', 'Full text', 'Every message, mail subject and attachment name']].map(([id, label, title]) =>
          `<button type="button" role="radio" data-search-mode="${id}" aria-checked="${this._searchMode === id}"` +
          ` class="${this._searchMode === id ? 'on' : ''}" title="${title}">${label}</button>`).join('')}</div>` +
      `<label class="search-bin"><input type="checkbox" data-search-bin${this._searchBin ? ' checked' : ''}> ` +
      'Search the Bin</label></div>';
    return `<div class="list-head">${places}${tri}${rules}${this._newHtml()}</div>` +
      this._rulesHtml() + search + this._chatFilterHtml(hidden) +
      (bin || this._query.trim() ? '' : this._sortingHtml());
  }

  // What an empty view says. An empty list says one thing everywhere.
  _emptyText(any) {
    if (!any || !this._full) return 'No conversations yet.';
    if (this._scope === 'bin') return 'The Bin is empty.';
    return this._shelfOn ? 'Nothing on the Desk or the Shelf.' : 'Nothing on the Desk.';
  }

  // One chat's row: the link, its swipe layers and its tray. `scope` is the
  // tab the row is shown as (it decides the swipes and the tray); `opts`
  // adds triage's note under the row (`note`, markup) and its link
  // (`href`: an action chat opens on Ara's pane).
  _rowHtml(c, scope, accountsOf, opts = {}) {
    const archived = scope === 'archived';
    // The count says what it counts in words too, for whoever does not see
    // the pill: "3" alone is not a statement.
    const unread = Number(c.unread) > 0 ? Number(c.unread) : 0;
    const badge = unread
      ? `<span class="unread${c.muted ? ' muted-chat' : ''}" title="${unread} unread">` +
        `${unread}<span class="vh"> unread</span></span>`
      : (c.muted ? '<span class="mute-mark" title="Muted" aria-label="Muted">&#128277;</span>' : '');
    // A staged draft outranks the last message in the preview — it is what
    // this chat is waiting on.
    const draft = c.draft && c.draft.text;
    // A Delete or Spam that failed: the server's reason, where the preview
    // was, until the next attempt.
    const failed = this._full && this._failed ? this._failed.get(c.id) : null;
    const prev = failed
      ? `<span class="pv-failed" role="alert">${esc((ACTIONS[failed.kind] || ACTIONS.delete).failed)}: ${esc(failed.reason)}</span>`
      : draft
      ? `<span class="pv-draft">${c.draft.author === 'agent'
        ? `Draft by ${esc(c.draft.agent || 'Ara')}` : 'Draft'}:</span> ${esc(c.draft.text)}`
      : previewHtml(c);
    // The actions sit UNDER the row, never inside it: a row is a link, and
    // a button within a link is not a button. Only on the full page — the
    // dashboard card is a glance, not a place to curate.
    const act = (label, set, title, confirm = '') =>
      `<button type="button" class="${set}" data-flag="${esc(c.id)}" data-set="${set}" ` +
      `title="${esc(title)}"${confirm ? ` data-confirm="${esc(confirm)}"` : ''}>${label}</button>`;
    // A failed Delete or Spam: its button retries, and says why it failed.
    const again = (kind, label, title, confirm = '') => {
      if (!failed || failed.kind !== kind) return act(label, kind, title, confirm);
      const off = failed.unconfigured;
      return act(off ? 'Delete not set up' : ACTIONS[kind].retry, kind,
        off ? "Chat deletion needs CHAT_ERASE_TOKEN on retinue and on the chat's gateway" : failed.reason,
        confirm);
    };
    // Deleting a mail thread does something in the mailbox too, and the
    // button says what before the second tap: the mails move to the
    // mailbox's Trash (nothing is expunged), then the chat is erased here.
    const mailbox = c.account || 'the mailbox';
    // Shred: the Bin's alone — erased for good, after a second tap.
    const del = isMail(c)
      ? again('delete', 'Shred',
          `Moves the thread's mails to the Trash of ${mailbox}, then erases the chat here`,
          'Shred for good?')
      : again('delete', 'Shred', 'Erase this chat and all its messages from the system', 'Shred for good?');
    // Bin (issue #505): out of every list, kept whole and restorable until
    // the grace period ends. Not for a starred chat, which stays on the Desk.
    const bin = c.starred ? '' : act('Bin', 'bin',
      `Into the Bin: kept and restorable${c.shred_at ? ` until ${String(c.shred_at).slice(0, 10)}` : ''}, then shredded`);
    const inBin = scope === 'bin';
    // Spam: a mail thread's alone — its mails go to the Junk folder, and
    // the chat is muted and archived. A messenger chat is muted instead.
    const spam = isMail(c)
      ? again('spam', 'Spam',
          `Moves the thread's mails to the Junk folder of ${mailbox}, then mutes and shelves the chat`)
      : '';
    const star = starButtonHtml(!!c.starred,
      (set) => `data-flag="${esc(c.id)}" data-set="${set}"`);
    // What a swipe does is in the tray too — Mark read and Archive beside
    // Star and Mute — so a keyboard, which opens the tray with the
    // context-menu key, reaches everything a finger does.
    const tray = inBin
      ? act('Restore', 'unbin', 'Take this chat out of the Bin, back into the list') + del
      : star + (archived
      ? act('Restore', 'restore', 'Put this chat back in the list') +
        (c.muted
          ? act('Unmute', 'unmute', 'Stay on the Shelf, but come back when it speaks')
          : act('Mute', 'mute', 'Keep it out of the list, even when it speaks')) +
        spam + bin
      : (scope === 'unread'
        ? act('Mark read', 'read', 'Mark everything in this chat as read') : '') +
        act('Shelve', 'archive', 'Onto the Shelf until the next message') +
        act('Mute', 'mute',
            'Onto the Shelf, and the next message does not bring it back') +
        spam + bin);
    // The two sides of a swipe, per tab: right marks read (Unread),
    // restores (Archived) or does nothing (Read — nothing to mark); left
    // uncovers the tray everywhere and commits nothing, however far or fast
    // (no data-quick-left): archiving takes a tap on the tray's button.
    const quick = { unread: 'read', archived: 'restore', bin: 'unbin' }[scope] || '';
    const QUICK_LABEL = { read: 'Mark read', restore: 'Restore', unbin: 'Restore' };
    const under = !this._full ? ''
      : (quick ? `<div class="quick ${quick}" aria-hidden="true">${QUICK_LABEL[quick]}</div>` : '') +
        `<div class="tray">${tray}</div>`;
    const people = participantsText(c);
    const picked = this._selecting && this._selected.has(c.id);
    return (this._full
      ? `<li class="swipe${failed ? ' failed' : ''}${picked ? ' selected' : ''}${opts.shelved ? ' shelved' : ''}` +
        `${opts.fresh ? ' fresh' : ''}" data-id="${esc(c.id)}"` +
        (quick ? ` data-quick="${quick}"` : '') + '>'
      : '<li>') + under +
      `<a class="row${unread ? ' has-unread' : ''}${people ? ' has-people' : ''}"` +
      (this._full ? ' draggable="false" ' : ' ') +
      (this._selecting ? `aria-pressed="${picked}" ` : '') +
      `href="${opts.href || (isAra(c) && c.href) || `/chat.html?id=${encodeURIComponent(c.id)}`}">` +
      (this._selecting
        ? `<span class="sel-mark${picked ? ' on' : ''}" aria-hidden="true">${picked ? '&#10003;' : ''}</span>`
        : `${avatarHtml(c)}`) +
      `<span class="name">${c.starred ? STAR_MARK : ''}` +
      // Merged in since the user last looked (holdStill): marked until the
      // next merge.
      (opts.fresh ? '<span class="new-mark">new</span>' : '') +
      `${esc(c.name)}` +
      ((accountsOf[nameKey(c)] || new Set()).size > 1
        ? `<span class="acct" title="${c.account
            ? `On the account ${esc(c.account)}`
            : 'Older messages, from before the account was recorded'}">${
            c.account ? esc(c.account) : 'earlier'}</span>`
        : '') +
      `</span>` +
      `<span class="when">${esc(fmtAge((c.last || {}).ts))}</span>` +
      (people ? `<span class="ppl" title="${esc(people)}">${esc(people)}</span>` : '') +
      `<span class="prev">${prev}</span>` +
      badge +
      turnHtml(c) +
      (scope === 'bin' && c.shred_at
        ? `<span class="turn shred">Shredded on ${esc(shortDate(c.shred_at))}</span>` : '') +
      (opts.note || '') +
      '</a></li>';
  }

  body(d) {
    this._data = d;
    if (this._full) return this._fullHtml(d);
    // The dashboard card: every chat on the Desk, newest first (starred
    // first, unread before read), capped on a phone. Not held still: a card
    // is a glance.
    const all = (Array.isArray(d.chats) ? d.chats : []).filter((c) => !(this._pending && this._pending.has(c.id)));
    all.sort(byActivity);
    const ofDesk = all.filter((c) => tabOf(c) === 'desk');
    const unreadFirst = (list) => [...list.filter((c) => listGroup(c) === 'unread'),
      ...list.filter((c) => listGroup(c) !== 'unread')];
    const chats = starredFirst(unreadFirst(ofDesk));
    if (!chats.length) return `<p class="muted">${this._emptyText(all.length > 0)}</p>${this._footHtml()}`;
    const shown = isWideFrame() ? chats : chats.slice(0, MAX_CARD_CHATS);
    this._shownIds = shown.map((c) => c.id);
    const accountsOf = accountsByName(shown);
    const rows = shown.map((c) => this._rowHtml(c, '', accountsOf)).join('');
    return `<ul class="list">${rows}</ul>${this._footHtml()}`;
  }

  // Whether a chat belongs to the view showing, filter aside: the Bin's
  // rows in the Bin view; the Desk's, and with the checkbox the Shelf's, in
  // the list.
  _inView(c) {
    const place = tabOf(c);
    if (this._scope === 'bin') return place === 'bin';
    return place === 'desk' || (place === 'shelf' && (this._shelfOn || (c.starred && !c.archived)));
  }

  // The full page: the head, the bar (or Select), and the panel — the
  // Desk's sections (with the Shelf when checked), the Bin's, or what the
  // search found.
  _fullHtml(d) {
    const all = (Array.isArray(d.chats) ? d.chats : []);
    const hidden = this._query.trim() ? 0 : all.filter((c) => this._inView(c) && !this._passes(c)).length;
    if (this._triReady === false && this._scope === 'desk') {
      // The Desk waits for the sorting before its first layout.
      return this._headHtml(this._counts(d, all), hidden) + '<p class="muted">Loading…</p>';
    }
    const panel = this._panelHtml(d);
    const head = this._headHtml(this._counts(d, all), hidden);
    const bar = this._onScreen.length || this._selecting ? this._barHtml(this._onScreen) : '';
    return `${head}${bar}<div data-panel id="chats-panel">${panel}</div>${this._footHtml()}`;
  }

  // The card leads deeper (the full list). The full page's way back out is
  // the navigation row at the top of chats.html (components/nav.js), as on
  // every list page — not a link after the last chat, which a long list put
  // out of reach until it was scrolled to its end.
  _footHtml() {
    // The kinds of thread this list leaves out — project edit commands and
    // the Ask-Ara connector's cowork threads — are listed on the thread page.
    if (this._full) {
      return '<div class="foot quiet"><a class="all-link" href="/conversations.html?list=edits">Edit commands</a>' +
        '<a class="all-link" href="/conversations.html?list=cowork">Cowork sessions</a></div>';
    }
    return '<div class="foot"><a class="all-link" href="/chats.html">All conversations &#8594;</a></div>';
  }
}

customElements.define('retinue-chats', RetinueChats);
