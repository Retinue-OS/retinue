// Conversation tabs: the list of threads with Ara, and the one that is open.
//
// Unlike the other cards (which render one static JSON document), this card is
// interactive and talks to the gateway's conversation API:
//   GET  /conversations                 list of active threads (tabs)
//   GET  /conversations?archived=1&limit=N   archived threads, a page at a time
//   GET  /conversations?all=1&kind=…    the normally hidden kinds (full page)
//   POST /conversations/<id>/flags      archive, mute, star (the full page's swipe)
//   POST /conversations/<id>/delete     erase a thread for good (its tray)
//
// A thread can also be opened by a retinue agent that needs a decision (via the
// gateway's token-gated /internal/conversations endpoint); such threads simply
// appear here with an unread badge and Ara engages once the user replies.
//
// The conversation itself — thread, composer, dictation, attachments, chips
// and copy buttons, model picker, read-aloud — is <retinue-conversation>
// (components/conversation.js). This card owns what is around it: the list,
// the Active/Archived/… filter, the location-hash routing that makes threads
// and the composer addressable, and the `data-view` attribute the page's
// styles key on. An open thread is that element with a `conversation-id`; the
// "+ New" composer is the same element with no id yet (and, coming from a
// project page, the project it is about) — its first message opens the thread
// and the element goes on as it.
//
// The element runs in two modes. By default it is a compact dashboard card that
// shows the most recent active threads (capped at MAX_CARD_THREADS) plus a link
// to the dedicated all-conversations page, so the dashboard stays uncluttered.
// With the `full` attribute (used on conversations.html) it shows every thread
// with an Active/Archived filter and no cap, and its tiles swipe like the
// chats page's rows (components/swipe-rows.js — one gesture for both):
//
//   Active tab    swipe right  archive at once
//                 swipe left   reveal Star · Archive · Mute
//   Archived tab  swipe right  restore at once
//                 swipe left   reveal Star · Restore · Mute (Unmute) · Delete
//
// (the Edits and Cowork tabs list both states, and each row offers what its
// own state calls for). The words mean what they mean on chats: Archive is
// the thread bar's button — out until something new is filed into it — Mute
// keeps it out, Restore brings it back and clears the mute, Star keeps it at
// the top of its list and does nothing else. What takes a row out of view
// offers Undo for a few seconds. Delete erases the thread for good — the
// gateway accepts it only from the dashboard — and asks for a second tap.
// With `viewer` (the home page,
// whose list is the attention list) it renders nothing at all until a thread
// or the composer is opened by hash, and then only that view.
//
// Continuous conversation (components/continuous.js) is opened from here by
// address: #new?voice=1 is the composer in the mode, and on the home a wake —
// the Android shell's `retinue-shell` event with type `wake`, or a load of
// /?wake=1 — opens the thread used in the mode within the last fifteen
// minutes, else that voice composer. Both flags leave the address once read,
// and only inside the shell (shell.js, inShell) do they open the mic by
// themselves; elsewhere they may be a link in a message, so the conversation
// opens in the mode with a "Start talking" button. The shell's `home` event
// (a Home press while the shell is in front) puts the home back at rest:
// every view entry is unwound to the list, the attention list scrolls to its
// top.
//
// The Archived tab can hold years of threads, so it asks for ARCHIVED_PAGE of
// them (starred first, then newest — the gateway orders them from the life
// store) and ends in a "Load more" button while the gateway says there are
// more; each press widens the window by another page. Archived threads rarely
// change by themselves, so that tab polls every ARCHIVED_POLL_MS instead of
// every POLL_MS; whatever is done here (a restore, a delete) still refreshes
// at once.
//
// Everything degrades gracefully offline (the list just fails to refresh; the
// last rendered state stays on screen).

import {
  esc, fmtAge, isWideFrame, onFrameChange, starredFirst,
  viewPref, setViewPref, viewToggleHtml, VIEW_TOGGLE_CSS,
} from './base.js';
import { forgetThread, hasUnsentInput } from './conversation.js';
import { shelf } from './shelf-store.js';
import { SwipeRows, SWIPE_CSS, STAR_MARK, offerUndo, starButtonHtml } from './swipe-rows.js';
import { modeEntries, pickWakeThread, setContinuous } from './continuous.js';
import { claimShellEvents, inShell } from './shell.js';
import { defaultPage, openedFromApp } from './nav.js';
import './companions.js';

const LIST_URL = '/conversations';
// Views are addressable by location hash, so opening a thread or the composer
// pushes a history entry and the platform back gesture returns to the list
// instead of leaving the PWA. The 32-hex id format must stay in sync with the
// gateway (_CONV_ID_RE); agent push URLs deep-link with the same hash.
const CONV_HASH_RE = /^#conversation-([0-9a-f]{32})$/;
// The composer hash may carry a project link (from a project page's "Discuss
// with Ara"): #new?project=<encoded uri>&title=<encoded title>; and voice=1
// opens it in continuous conversation.
const COMPOSER_HASH = '#new';
const COMPOSER_HASH_RE = /^#new(?:\?(.*))?$/;
// Most recent threads shown on the dashboard card before the user is sent to
// the dedicated all-conversations page for the rest. This cap exists to keep the
// PAGE short on the phone layout — in the wide layout the list scrolls inside
// its own column, so it is lifted there (see _shownThreads).
const MAX_CARD_THREADS = 5;
const POLL_MS = 4000;
const ARCHIVED_PAGE = 50;
const ARCHIVED_POLL_MS = 30000;
// What the tray's and the swipe's words send to POST /conversations/<id>/flags
// — the chats page's words, meaning the same.
const THREAD_FLAGS = {
  archive: { archived: true },
  mute: { archived: true, muted: true },
  // Stays archived — it only lets the next message bring the thread back.
  unmute: { muted: false },
  restore: { archived: false, muted: false },
  // The Bin (issue #505): kept whole and restorable for the grace period,
  // then shredded. Out of it, back in the list.
  bin: { binned: true },
  unbin: { binned: false, archived: false, muted: false },
  star: { starred: true },
  unstar: { starred: false },
};

class RetinueConversations extends HTMLElement {
  constructor() {
    super();
    this._threads = [];     // list summaries
    this._active = null;    // id of the open thread, or null for the list view
    this._composing = false; // true while the "new thread" composer is open
    this._timer = null;
    this._listSig = '';
    this._lastMode = '';
    this._full = false;      // full mode: dedicated all-conversations page
    this._scope = 'active';  // full-mode thread filter: active|archived|edits|cowork
    this._composeProject = null;      // project URI the composer is about, if any
    this._composeProjectTitle = '';   // its display title (for the chip)
    this._composeVoice = false;       // the composer opens in continuous mode
    this._composeListen = false;      // …and its next render opens the mic
    this._listenNext = null; // thread id whose next render opens it in the mode
    this._listenNextMic = false; // …with the mic opening by itself
    this._pushDepth = 0;     // history entries we pushed and have not unwound
    // Bumped whenever the list is changed from this side — an archive, a
    // scope switch, a thread created or written to. A refresh that began
    // before the bump answers with the list as it was, and rendering that
    // would put an archived thread back in the list (with its button reading
    // Unarchive when opened), or hide a just-created one, until the next
    // poll. The epoch is how such an answer is recognised and dropped: every
    // local change goes through _changed(), never a bare refresh().
    this._epoch = 0;
    this._flagging = false;  // a flag write or a delete is on the wire
    this._swipe = null;      // the full page's row gesture (swipe-rows.js)
    this._limit = ARCHIVED_PAGE; // how many archived threads the tab asks for
    this._hasMore = false;   // the gateway has archived threads past _limit
    this._lastFetch = 0;     // when the last list request went out (ms)
  }

  connectedCallback() {
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    // A page root.js is replacing (another tab is first): act on nothing here.
    if (typeof window !== 'undefined' && window.RETINUE_LEAVING) return;
    // How this page was loaded — from a page of the app, or cold — read now,
    // while root.js's record of its hop is fresh (_openedFromApp).
    this._openedFromApp();
    this._full = this.hasAttribute('full');
    this._viewer = this.hasAttribute('viewer'); // _zenAway() reads it below
    // conversations.html lists nothing any more (issue #505): the list of
    // conversations is the Conversations page, chats.html (`list-href`).
    // The page still opens a thread (#conversation-<id>, with its "About
    // this" panel) and the composer (#new) — every link to a thread stays
    // good — and wherever it would show its list it goes there instead.
    if ((this._listHref() || this._zenAway()) && !this._onShow) {
      // Back on this page from the back-forward cache: it may leave again.
      this._onShow = () => { this._leaving = false; };
      window.addEventListener('pageshow', this._onShow);
    }
    // The kinds the Conversations page does not list — project edit
    // commands and the Ask-Ara connector's cowork threads — are still listed
    // here, by address: ?list=edits, ?list=cowork (linked from that page).
    const kept = this.getAttribute('list-href') ? this._keptList() : '';
    if (kept) this._scope = kept;
    if (this._listHref() && !kept && !CONV_HASH_RE.test(location.hash || '') && !COMPOSER_HASH_RE.test(location.hash || '')) {
      this._leaveToList(false, this._listHref());
      return;
    }
    if (this._full && !this._swipe) {
      this._swipe = new SwipeRows(this, {
        onQuick: (id, action, el) => this._setFlags(id, action, el),
        onTap: (id) => this._openThread(id),
        isBusy: () => this._flagging,
      });
    }
    // List rows vs reflowing tiles — a per-device choice (see base.js).
    this._view = viewPref('conversations');
    // Deep link: #conversation-<id> opens that thread (used by agent push
    // URLs); #new opens the composer.
    const m = CONV_HASH_RE.exec(location.hash || '');
    const cm = COMPOSER_HASH_RE.exec(location.hash || '');
    if (m) this._active = m[1];
    else if (cm) { this._composing = true; this._setComposeProject(cm[1]); this._takeVoiceFlag(); }
    // The entry the page loaded on is the bottom of this card's stack, even
    // with a hash (a deep link: there is nothing of ours to go back to).
    this._pushDepth = this._stampEntry(0);
    this._onPop = () => this._syncFromLocation();
    window.addEventListener('popstate', this._onPop);
    // Also on hashchange: tapping a push notification navigates an
    // already-open window to #conversation-<id>, and relying on popstate alone
    // for that fragment change is implementation-dependent.
    window.addEventListener('hashchange', this._onPop);
    // Crossing the layout breakpoint changes how many threads fit (see
    // _shownThreads), so re-render when it flips — the list only: an open
    // thread or composer is torn down by a render, which would finish a
    // dictation under way as if the user had left.
    this._offFrame = onFrameChange(() => { if (!this._full && !this._active && !this._composing) this.render(); });
    // What the open conversation tells this card. The events bubble out of
    // the element (and out of the read-aloud bar in the list), so one set of
    // listeners on the host covers every render — and every connection:
    // listeners on the host outlive a disconnect, so they go on once.
    if (!this._listening) {
      this._listening = true;
      this.addEventListener('retinue-back', () => this._openList());
      this.addEventListener('retinue-about', (e) => this._setAboutOpen(!!(e.detail && e.detail.open)));
      this.addEventListener('retinue-created', (e) => this._onCreated(e.detail || {}));
      this.addEventListener('retinue-archived', (e) => this._onArchived(e.detail || {}));
      this.addEventListener('retinue-sent', () => this._changed());
      this.addEventListener('retinue-starred', () => this._changed());
      this.addEventListener('retinue-open', (e) => {
        const id = e.detail && e.detail.id;
        if (id) this._openThread(id);
      });
    }
    // The back button of an open thread is the navigation row's
    // (components/nav.js), which this card shows it on while a thread or the
    // composer is open (_reflectView). The row is a sibling, so its press
    // never bubbles through this host: it gets a listener of its own, on the
    // row itself — not on the document, where the element's own
    // retinue-back (its minimize) would arrive a second time and unwind two
    // entries. The row may not be upgraded yet; listeners and attributes
    // work on it all the same.
    const nav = document.querySelector('retinue-nav');
    if (nav && nav !== this._nav) {
      if (this._nav && this._onNavBack) this._nav.removeEventListener('retinue-back', this._onNavBack);
      this._nav = nav;
      this._onNavBack = () => { if (this.isConnected) this._openList(); };
      nav.addEventListener('retinue-back', this._onNavBack);
    }
    // The home answers the Android shell's wake and home events in place
    // (shell.js sends every other page here for them).
    if (this._viewer && !this._onShell) {
      claimShellEvents();
      this._onShell = (e) => {
        const type = e && e.detail && e.detail.type;
        // Nothing on the page holds either back: a thread's draft stays in
        // its composer (kept on the device), a recording under way is
        // finished for review in its own thread as the thread is left.
        if (type === 'wake') this._wake(true);
        // Home is the first tab: in place when that is this page, else there.
        else if (type === 'home') {
          if (defaultPage().id === 'home') this._rest(); else location.assign('/');
        }
      };
      window.addEventListener('retinue-shell', this._onShell);
    }
    this.render();
    this.refresh();
    this._timer = setInterval(() => this._poll(), POLL_MS);
    // A wake that found the page not loaded loads /?wake=1. The flag leaves
    // the address at once, so a reload or a later visit is not a wake. Only
    // the shell's own load of it opens the mic by itself: anywhere else the
    // address may be a link in a message, and following one is no request
    // to record — the conversation opens in the mode, offering "Start talking".
    if (this._viewer && this._takeWakeFlag()) {
      // Loaded for the wake: nothing of this page is behind the thread it
      // opens, so on a home the user hid or moved it closes back to the page
      // the wake came from, or to the first tab.
      this._wakeLoad = true;
      this._wake(inShell());
    }
  }

  // `voice=1` on the composer hash is consumed like the wake flag: it leaves
  // the address at once (a reload or a restored tab must not open the mic
  // without a gesture), and it opens the mic by itself only inside the shell.
  _takeVoiceFlag() {
    if (!this._composeVoice) return;
    this._composeListen = inShell();
    try {
      const cm = COMPOSER_HASH_RE.exec(location.hash || '');
      const params = new URLSearchParams((cm && cm[1]) || '');
      params.delete('voice');
      const q = params.toString();
      history.replaceState(history.state, '', `${location.pathname}${location.search}${COMPOSER_HASH}${q ? `?${q}` : ''}`);
    } catch (_e) { /* the address keeps the flag; the mic still waits for a tap */ }
  }

  _takeWakeFlag() {
    try {
      const url = new URL(location.href);
      if (url.searchParams.get('wake') !== '1') return false;
      url.searchParams.delete('wake');
      history.replaceState(history.state, '', `${url.pathname}${url.search}${url.hash}`);
      return true;
    } catch (_e) { return false; }
  }

  // A wake: carry on the conversation the user was just having by voice — the
  // thread used in continuous mode within the window — or start a new one,
  // in the mode either way. Whatever is on screen already answers in place.
  // `mic`: the wake came from the shell, so the mic opens by itself;
  // otherwise the conversation opens in the mode and waits for a tap.
  _wake(mic) {
    const id = pickWakeThread(modeEntries(), Date.now());
    const open = this.shadowRoot && this.shadowRoot.querySelector('.content > retinue-conversation, .thread-wrap > retinue-conversation');
    if (id) {
      setContinuous(id, true);
      if (this._active === id && open) { if (mic) open.listen(); else open.render(); return; }
      this._listenNext = id;
      this._listenNextMic = !!mic;
      this._openThread(id);
      return;
    }
    // A composer already open (a project's, say) keeps its context.
    if (this._composing && open) { if (mic) open.listen(); return; }
    this._pushView(COMPOSER_HASH);
    this._setComposeProject(undefined);
    this._composeVoice = true;
    this._composeListen = !!mic;
    this._showComposer();
  }

  // The shell's Home press: the home as it is when nothing is open. All the
  // way back to the list, not one entry: after a wake the entry before the
  // thread may be another thread (one opened by hand, or by an earlier wake).
  // Every view entry this card pushed is unwound in one go, and whatever
  // the stack still holds then (a deep link's hash) is dropped in place.
  _rest() {
    if (this._active || this._composing || location.hash) this._toList();
    else history.replaceState(history.state, '', this._homeAddress());
    const sheet = document.querySelector('retinue-attention-sheet');
    if (sheet && !sheet.hidden && typeof sheet.close === 'function') sheet.close();
    const list = document.querySelector('retinue-attention');
    if (list && typeof list.rest === 'function') list.rest();
    window.scrollTo(0, 0);
  }

  disconnectedCallback() {
    if (this._timer) clearInterval(this._timer);
    this._timer = null;
    if (this._onPop) {
      window.removeEventListener('popstate', this._onPop);
      window.removeEventListener('hashchange', this._onPop);
    }
    this._onPop = null;
    if (this._offFrame) this._offFrame();
    this._offFrame = null;
    if (this._onShell) window.removeEventListener('retinue-shell', this._onShell);
    this._onShell = null;
    if (this._swipe) this._swipe.disconnect();
  }

  // Bring the view in line with the address bar after the browser has already
  // moved through history (back gesture, forward, deep link): adjust the view,
  // never push — pushing here would fight the history stack.
  _syncFromLocation() {
    const hash = location.hash || '';
    // How many view entries are below this one: every entry records it in
    // its state (_pushView, and _stampEntry for the rest), so a back, a
    // forward or a jump of several entries all leave the count right.
    this._pushDepth = this._stampEntry(hash ? this._pushDepth + 1 : 0);
    // Unwinding to the list (_toList): land on it, whatever entry that was.
    if (this._resting) {
      this._resting = false;
      history.replaceState({ retinueDepth: 0 }, '', this._homeAddress());
      this._pushDepth = 0;
      if (this._active || this._composing) this._showList();
      return;
    }
    const m = CONV_HASH_RE.exec(hash);
    if (m) {
      if (this._active !== m[1]) this._showThread(m[1]);
      return;
    }
    const cm = COMPOSER_HASH_RE.exec(hash);
    if (cm) {
      // The project context is snapshotted into the element's attributes at
      // render time, so a change of context while composing re-renders.
      const was = `${this._composeProject || ''}\n${this._composeProjectTitle}\n${this._composeVoice}`;
      const wasVoice = this._composeVoice;
      this._setComposeProject(cm[1]);
      // No voice flag on the address does not switch the mode off: the flag
      // leaves the address as soon as it is read (_takeVoiceFlag), and that
      // same entry is reported again — setting location.hash fires popstate
      // and then hashchange — so the second report must not undo the first.
      // Only a change of context starts the composer afresh.
      if (this._composeVoice) this._takeVoiceFlag();
      else if (this._composing && wasVoice &&
          `${this._composeProject || ''}\n${this._composeProjectTitle}\n${wasVoice}` === was) {
        this._composeVoice = true;
      }
      const now = `${this._composeProject || ''}\n${this._composeProjectTitle}\n${this._composeVoice}`;
      if (!this._composing) this._showComposer();
      else if (now !== was) this.render();
      return;
    }
    if (this._active || this._composing) this._showList();
  }

  // Parse the composer hash's optional query (project=…&title=…&voice=1)
  // into the pending project link and the voice flag. Called with the raw
  // query part, or undefined.
  _setComposeProject(query) {
    this._composeProject = null;
    this._composeProjectTitle = '';
    this._composeVoice = false;
    if (!query) return;
    try {
      const params = new URLSearchParams(query);
      this._composeProject = params.get('project') || null;
      this._composeProjectTitle = params.get('title') || '';
      this._composeVoice = params.get('voice') === '1';
    } catch (_e) { /* malformed hash — plain composer */ }
  }

  get heading() { return this.getAttribute('heading') || 'Conversations'; }

  // True while a page reload would lose in-memory user input — a draft kept
  // for any thread (or the composer) even after leaving it, or files picked
  // for upload. components/update.js consults this before auto-reloading into
  // a freshly activated shell version.
  get dirty() {
    return hasUnsentInput();
  }

  // In full mode the filter can request the archived scope or either of the
  // normally hidden kinds — project edit-command threads and the Ask-Ara MCP
  // connector's cowork audit threads; otherwise we list active chat threads —
  // the default the dashboard card and agents expect.
  _listUrl() {
    if (this._archivedScope()) return `${LIST_URL}?archived=1&limit=${this._limit}`;
    if (this._full && this._scope === 'bin') return `${LIST_URL}?bin=1`;
    if (this._full && this._scope === 'edits') return `${LIST_URL}?all=1&kind=edit`;
    if (this._full && this._scope === 'cowork') return `${LIST_URL}?all=1&kind=cowork`;
    return LIST_URL;
  }

  // How many threads the list shows. The full page shows them all; so does the
  // dashboard card in the wide layout, where the list is a scroll box of its own
  // and a cap would only leave the column half empty. Only the phone layout,
  // where every row lengthens the page, keeps the cap.
  // Starred threads lead, each group still newest first — before any cap.
  _shownThreads() {
    const threads = starredFirst(this._threads);
    return (this._full || isWideFrame())
      ? threads : threads.slice(0, MAX_CARD_THREADS);
  }

  // The list changed on the server because of something done here (a send, an
  // archive, a new thread): fetch it again, and let no answer from before the
  // change land after this one was asked for.
  _changed() {
    this._epoch += 1;
    this.refresh();
  }

  _archivedScope() {
    return this._full && this._scope === 'archived';
  }

  // The timer's tick: the Archived tab is fetched at its own, slower pace.
  _poll() {
    if (this._archivedScope() && Date.now() - this._lastFetch < ARCHIVED_POLL_MS) return;
    this.refresh();
  }

  // "Load more": the same list, one page longer.
  _loadMore() {
    this._limit += ARCHIVED_PAGE;
    this._changed();
  }

  async refresh() {
    // The viewer has no list of its own to keep fresh: only an open thread.
    if (this._viewer && !this._active && !this._composing) return;
    const epoch = this._epoch;
    this._lastFetch = Date.now();
    try {
      const res = await fetch(this._listUrl(), { cache: 'no-store' });
      if (!res.ok) throw new Error(String(res.status));
      const data = await res.json();
      // An archive or a scope switch landed while this was on the wire: the
      // answer predates it. The change already showed itself, and the next
      // tick fetches the list as it now is.
      if (epoch !== this._epoch) return;
      this._threads = Array.isArray(data.conversations) ? data.conversations : [];
      this._hasMore = this._archivedScope() && !!data.has_more;
      // In place: a full render would tear down the open conversation.
      this._partialUpdate();
    } catch (_err) {
      // Offline or gateway down: keep the last rendered state.
    }
  }

  // Apply a list refresh (badge counts, previews, new threads) without
  // rebuilding the shadow DOM. The open conversation keeps itself current.
  _partialUpdate() {
    const root = this.shadowRoot;
    if (!root) return;
    // If we're in a structurally different view than last full render, fall
    // back to a full render so the right widgets exist to update in place.
    const mode = this._active ? 'thread' : (this._composing ? 'composer' : 'list');
    if (mode !== this._lastMode) { this.render(); return; }
    if (mode !== 'list') return;

    // Header badge
    const hdr = root.querySelector('header');
    if (hdr) {
      const n = this._unreadCount();
      let badge = hdr.querySelector('.badge');
      if (n && !badge) {
        // After the heading, not at the end — the view toggle sits at the far
        // right of the header and the badge belongs beside the title.
        hdr.querySelector('h2').insertAdjacentHTML('afterend', `<span class="badge">${n}</span>`);
      } else if (n && badge) {
        if (badge.textContent !== String(n)) badge.textContent = String(n);
      } else if (!n && badge) {
        badge.remove();
      }
    }
    const tabsEl = root.querySelector('.tabs');
    // A rebuild under a finger mid-swipe would drop the tile it drags; the
    // next tick picks the change up (the signature is left stale for it).
    if (tabsEl && !(this._swipe && this._swipe.dragging)) {
      const sig = this._listSignature();
      if (sig !== this._listSig) {
        tabsEl.innerHTML = this._tabsHtml() + this._emptyHtml() + this._moreHtml();
        this._listSig = sig;
        const allLink = root.querySelector('.all-link');
        if (allLink && !this._full) allLink.innerHTML = this._allLinkLabel();
        this._wireRows(tabsEl);
      }
    }
  }

  // The rows' own wiring, after every rebuild of the list: a tap opens a
  // thread; on the full page the tiles swipe and their trays act.
  _wireRows(scope) {
    const more = scope.querySelector('[data-more]');
    if (more) more.addEventListener('click', () => this._loadMore());
    scope.querySelectorAll('[data-open]').forEach((el) =>
      el.addEventListener('click', () => this._openThread(el.getAttribute('data-open'))));
    if (!this._swipe) return;
    this._swipe.wire(scope);
    scope.querySelectorAll('.tray [data-act]').forEach((btn) =>
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        const el = btn.closest('.swipe');
        const id = el && el.dataset.id;
        const act = btn.getAttribute('data-act');
        if (!id) return;
        if (act === 'delete') { if (this._swipe.confirm(id, btn)) this._deleteThread(id); }
        else this._setFlags(id, act, el);
      }));
  }

  // The swipe's and the tray's actions. `action` is one of THREAD_FLAGS, or
  // a flags object: Undo writes back exactly the flags the row had. The row
  // leaves (or joins) the scope at once, from the gateway's own answer, and
  // the refresh that follows confirms it.
  async _setFlags(id, action, el = null) {
    const flags = typeof action === 'string' ? THREAD_FLAGS[action] : action;
    if (!id || !flags || this._flagging) return;
    const t0 = this._threads.find((t) => t.id === id);
    const before = t0 ? { archived: !!t0.archived, muted: !!t0.muted,
      ...((t0.binned_at || 'binned' in flags) ? { binned: !!t0.binned_at } : {}) } : null;
    this._flagging = true;
    try {
      const res = await fetch(`/conversations/${encodeURIComponent(id)}/flags`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(flags),
      });
      if (res.status === 410) { this._dropThread(id); return; } // deleted elsewhere
      if (!res.ok) throw new Error(String(res.status));
      const t = await res.json();
      // The minimized-pages shelf (issue #282) follows, as from the thread
      // bar: a muted thread leaves it whatever put it there; archiving drops
      // only what was parked by itself.
      const key = `thread:${id}`;
      if (t.muted && t.archived) shelf.muted(key);
      else if (t.archived) shelf.archived(key, true, t.pending ? String(t.pending_since || 'pending') : '');
      const scope = this._full ? this._scope : 'active';
      const leaves = (scope === 'active' && t.archived)
        || (scope === 'archived' && (!t.archived || !!t.binned_at))
        || (scope === 'bin' && !t.binned_at);
      this._threads = leaves
        ? this._threads.filter((x) => x.id !== id)
        : this._threads.map((x) => (x.id === id ? Object.assign({}, x, t) : x));
      if (this._swipe) this._swipe.reset();
      this._listSig = '';
      this._partialUpdate();
      this._changed();
      const said = { archive: 'Shelved', mute: 'Muted', restore: 'Restored',
        bin: 'Moved to the Bin', unbin: 'Restored' }[action];
      if (said && before) {
        offerUndo(`${said} · ${t.title || 'Conversation'}`, () => this._setFlags(id, before));
      }
    } catch (_err) {
      // Left as it was; a tile swiped out slides back, and the next swipe or
      // tap can retry.
      if (el && this._swipe) this._swipe.slide(el, 0);
    } finally {
      this._flagging = false;
    }
  }

  // Delete, after its second tap: the gateway erases the thread and keeps it
  // erased. What this device keeps for it goes too (its draft, its shelf
  // item, its continuous-mode entry). Refused (403) anywhere but the
  // dashboard behind the reverse proxy — the button then says so.
  async _deleteThread(id) {
    if (!id || this._flagging) return;
    this._flagging = true;
    const busy = this._swipe && this._swipe.rowEl(id);
    if (busy) busy.classList.add('busy');
    try {
      const res = await fetch(`/conversations/${encodeURIComponent(id)}/delete`, { method: 'POST' });
      if (!res.ok && res.status !== 410) throw new Error(String(res.status));
      this._dropThread(id);
    } catch (err) {
      const el = this._swipe && this._swipe.rowEl(id);
      if (el) {
        el.classList.remove('busy');
        el.classList.add('failed');
        const btn = el.querySelector('.tray [data-act="delete"]');
        if (btn) {
          btn.classList.remove('confirm');
          const refused = err && err.message === '403';
          btn.textContent = refused ? 'Shred refused' : 'Retry shred';
          if (refused) btn.title = 'Deleting is accepted only from the dashboard, through its own address';
        }
      }
    } finally {
      this._flagging = false;
    }
  }

  // The thread is gone (deleted here, or elsewhere and found out now).
  _dropThread(id) {
    forgetThread(id);
    shelf.muted(`thread:${id}`);
    this._threads = this._threads.filter((t) => t.id !== id);
    if (this._swipe) this._swipe.reset();
    this._listSig = '';
    this._partialUpdate();
    this._changed();
  }

  // Switch the full-page thread filter and reload that scope.
  _setScope(scope) {
    if (this._scope === scope) return;
    this._scope = scope;
    if (this._swipe) this._swipe.reset();
    this._threads = [];
    this._limit = ARCHIVED_PAGE;
    this._hasMore = false;
    this.render();
    this._changed(); // a refresh of the old scope in flight must not land here
  }

  // The open thread was archived or restored. The row leaves (or joins) the
  // list at once, from what the thread told us, before the list is shown
  // again: an archived thread is out of the active scope and a restored one
  // out of the archived scope, and no scope holds both. The refresh then
  // confirms it — and any refresh that began before the archive answers from
  // before it, so it is stale by definition and dropped (see _epoch).
  _onArchived(detail) {
    const id = detail.id;
    const archived = !!detail.archived;
    const binned = !!detail.binned;
    const scope = this._full ? this._scope : 'active';
    // Desk · Shelf · Bin (the thread bar's place buttons): a thread leaves
    // the list showing when it is no longer in that list's place.
    const leaves = (scope === 'active' && archived) || (scope === 'archived' && (!archived || binned))
      || (scope === 'bin' && !binned);
    if (id && leaves) this._threads = this._threads.filter((t) => t.id !== id);
    else if (id) {
      this._threads.forEach((t) => {
        if (t.id === id) { t.archived = archived; t.binned_at = binned ? (t.binned_at || new Date().toISOString()) : null; }
      });
    }
    this._openList();
    this._changed();
  }

  // The composer's first message opened a thread: the element already went on
  // as that thread, so only this card's own state and the address bar move.
  // The thread reuses the composer's history entry, so back still lands on
  // the list rather than the (now gone) composer.
  _onCreated(detail) {
    const id = detail.id;
    if (!id) return;
    history.replaceState({ retinueDepth: this._pushDepth }, '', `#conversation-${id}`);
    this._active = id;
    this._composing = false;
    this._setComposeProject(undefined); // link consumed by this thread
    this._lastMode = 'thread';
    this._reflectView('thread');
    this._changed();
  }

  // _open* are user intents: they move the history stack, and the matching
  // _show* brings the view along. _show* alone mutates view state — that is
  // what _syncFromLocation() calls when the browser moved history for us.

  _openThread(id) {
    if (this._active === id) return;
    this._pushView(`#conversation-${id}`);
    this._showThread(id);
  }

  // The depth the current history entry records; an entry without one (the
  // page's first, or one a plain `location.hash =` navigation made — the
  // attention list opens threads that way) is stamped with `fallback`, so
  // coming back to it later reads the same depth.
  _stampEntry(fallback) {
    const st = history.state;
    if (st && Number.isInteger(st.retinueDepth)) return st.retinueDepth;
    try {
      const base = (st && typeof st === 'object') ? st : {};
      history.replaceState(Object.assign({}, base, { retinueDepth: fallback }), '');
    } catch (_e) { /* unstamped: counted again on the next visit */ }
    return fallback;
  }

  _pushView(hash) {
    this._pushDepth += 1;
    history.pushState({ retinueDepth: this._pushDepth }, '', hash);
  }

  // Back to the list from however deep: every entry this card pushed is
  // unwound (popstate then lands in _syncFromLocation, which finishes the
  // job); with none, the hash is dropped in place.
  _toList(depth = this._pushDepth) {
    if (depth > 0) {
      this._resting = true;
      history.go(-depth);
      // A traversal the browser refused never reports: land in place.
      setTimeout(() => { if (this._resting) { this._resting = false; this._toList(0); } }, 1500);
      return;
    }
    history.replaceState({ retinueDepth: 0 }, '', this._homeAddress());
    this._pushDepth = 0;
    this._showList();
  }

  // The address the home rests on: no hash, and none of the deep links that
  // open something over the list (?item= a sheet, ?digest= a digest) — or
  // a reload after Home would bring them back.
  _homeAddress() {
    try {
      const url = new URL(location.href);
      url.searchParams.delete('item');
      url.searchParams.delete('digest');
      return `${url.pathname}${url.search}`;
    } catch (_e) { return location.pathname; }
  }

  _showThread(id) {
    this._active = id;
    this._composing = false;
    this.render();
  }

  // Leaving a thread: if we pushed the entry, unwind it, so the back gesture
  // and the Back button agree and the stack does not grow on every open/close.
  // popstate then runs _showList(). If the hash came from a deep link (we never
  // pushed), going back would leave the PWA — drop the hash in place instead.
  _openList() {
    if (this._pushDepth > 0) { history.back(); return; }
    // A thread opened cold on a home the user hid or moved (a wake, an old
    // link): closing it leaves Zen too — back where the user was, or home.
    if (this._zenAway()) { this._leaveToList(true); return; }
    // The thread's own page (conversations.html): back to where the user
    // came from, as it was left (its own history entry), or home (_leaveToList).
    if (this._listHref()) { this._leaveToList(true); return; }
    if (location.hash) history.replaceState(null, '', location.pathname);
    this._showList();
  }

  _showList() {
    if (this._listHref()) { this._leaveToList(false); return; }
    if (this._wakeLoad && this._zenAway()) { this._leaveToList(true); return; }
    this._wakeLoad = false;
    this._active = null;
    this._composing = false;
    this.render();
  }

  // This is the home page (Zen), but Zen is not the first tab: it was hidden
  // or moved, so a thread that brought the user here must not leave them on it.
  _zenAway() {
    return this._viewer && !this._listHref() && defaultPage().id !== 'home';
  }

  // Whether closing the open thread leaves this page (the thread tells a
  // Bin's Undo to wait for the page the user lands on).
  _leavesOnClose() {
    return !!this._listHref() || ((this._pushDepth === 0 || this._wakeLoad) && this._zenAway());
  }

  // Where the list is when it is another page's (`list-href`), or ''. Not
  // for a list this page still keeps (_keptList).
  _listHref() {
    const href = this.getAttribute('list-href') || '';
    return /^\/[^/]/.test(href) && !this._keptList() ? href : '';
  }

  // The list this page keeps by address: 'edits' or 'cowork', else ''.
  _keptList() {
    try {
      const v = new URLSearchParams(location.search || '').get('list');
      return v === 'edits' || v === 'cowork' ? v : '';
    } catch (_e) { return ''; }
  }

  // Leaving the thread's own page. `back`: a thread opened from a page of
  // the app (the Conversations page, a project, a chat, the home) goes back
  // there, as it was left; one opened cold (a notification, a link from
  // outside) has nothing of the app behind it and goes home — the first
  // visible tab, never a Zen the user hid or moved (components/nav.js).
  // `to` names another place: the list, for this page opened without a
  // thread.
  _leaveToList(back, to = '') {
    // Once on the way out, nothing more: a popstate the step back fires on
    // its way must not navigate a second time.
    if (this._leaving) return;
    this._leaving = true;
    if (this._timer) clearInterval(this._timer);
    this._timer = null;
    if (back && this._openedFromApp() && history.length > 1) { history.back(); return; }
    location.replace(to || defaultPage().href);
  }

  // Whether a page of the app opened this one (nav.js openedFromApp, which
  // sees through root.js's hop). Decided once, at the first ask: the answer
  // is about how this page was loaded.
  _openedFromApp() {
    if (this._fromApp === undefined) this._fromApp = openedFromApp();
    return this._fromApp;
  }

  _openComposer() {
    this._pushView(COMPOSER_HASH);
    this._setComposeProject(undefined); // the "+ New" button starts a plain thread
    this._showComposer();
  }

  _showComposer() {
    this._active = null;
    this._composing = true;
    this.render();
  }

  // Reflect the view on the host so the page can react (styles.css hides
  // every other card while a thread or the composer is open), and on the
  // navigation row, whose back button belongs to an open thread.
  _reflectView(mode) {
    this.setAttribute('data-view', mode);
    if (this._nav) this._nav.toggleAttribute('back', mode !== 'list');
  }

  render() {
    const mode = this._active ? 'thread' : (this._composing ? 'composer' : 'list');
    this._reflectView(mode);
    if (this._viewer && mode === 'list') {
      // Nothing to show: the home's attention list is the list.
      this.shadowRoot.innerHTML = '';
      this._lastMode = mode;
      return;
    }
    const body = this._active ? this._threadView()
      : this._composing ? this._composerView()
      : this._listView();
    // Thread and composer views carry their own top bar (title and actions;
    // back is the navigation row's), so the card header would only repeat
    // it — render it for the list alone.
    const header = mode === 'list'
      ? `<header><h2>${esc(this.heading)}</h2>` +
        `${this._unreadCount() ? `<span class="badge">${this._unreadCount()}</span>` : ''}` +
        `${viewToggleHtml(this._view)}</header>`
      : '';
    this.shadowRoot.innerHTML = `<style>${CSS}${VIEW_TOGGLE_CSS}</style>` +
      `<section class="card">${header}<div class="content">${body}</div></section>`;
    this._lastMode = mode;
    this._listSig = this._lastMode === 'list' ? this._listSignature() : '';
    this._wire();
  }

  _unreadCount() {
    return this._threads.filter((t) => t.unread).length;
  }

  _listSignature() {
    return JSON.stringify([this._hasMore, this._threads.map((t) => [
      t.id, t.title, t.initiator, t.updated, !!t.unread, !!t.pending, t.last_preview,
      t.kind || '', t.project_title || '', !!t.starred, !!t.archived, !!t.muted,
    ])]);
  }

  // An open thread: the conversation element. Back — the navigation row's
  // button, or the element's own minimize — is answered by this card
  // unwinding the history entry it pushed. It feeds the shelf
  // (issue #282): a minimize button parks it there, and leaving it while Ara
  // is still answering parks it by itself.
  _threadView() {
    // Opened by a wake: this one render puts the thread in continuous mode
    // and opens the mic; a later render of the same thread is just the thread.
    const listen = this._listenNext === this._active
      ? (this._listenNextMic ? ' continuous listen' : ' continuous') : '';
    this._listenNext = null;
    this._listenNextMic = false;
    // On the full page, conversations about this one can sit beside it
    // (issue #505): the bar's "About this" shows or hides that panel, which
    // stays shown, per device, until hidden again.
    const about = this._full ? ` about${this._aboutOpen() ? ' about-open' : ''}` : '';
    const panel = this._full && this._aboutOpen()
      ? `<retinue-companions class="about-panel" parent="${esc(this._active)}"></retinue-companions>` : '';
    return `<div class="thread-wrap${panel ? ' with-about' : ''}">` +
      `<retinue-conversation conversation-id="${esc(this._active)}" shelf shelf-leave minimize${about}${listen}>` +
      `</retinue-conversation>${panel}</div>`;
  }

  _aboutOpen() {
    try { return localStorage.getItem('retinue.threads.about') === '1'; } catch (_e) { return false; }
  }

  _setAboutOpen(open) {
    try { localStorage.setItem('retinue.threads.about', open ? '1' : '0'); } catch (_e) { /* private mode */ }
    const wrap = this.shadowRoot && this.shadowRoot.querySelector('.thread-wrap');
    if (!wrap) return;
    const have = wrap.querySelector('retinue-companions');
    if (open && !have) {
      const el = document.createElement('retinue-companions');
      el.className = 'about-panel';
      el.setAttribute('parent', this._active);
      wrap.appendChild(el);
    } else if (!open && have) {
      have.remove();
    }
    wrap.classList.toggle('with-about', open);
  }

  // The new-thread composer: the same element with no thread yet. Coming from
  // a project page, the project it is about rides along as the seed of the
  // thread its first message opens.
  _composerView() {
    const project = (this._composeProject
      ? ` for-project="${esc(this._composeProject)}" project-title="${esc(this._composeProjectTitle)}"`
      : '') + (this._composeVoice ? ' continuous' : '') +
      (this._composeVoice && this._composeListen ? ' listen' : '');
    // The mic opens by itself once: a later render of the composer (a change
    // of context) offers "Start talking" instead.
    this._composeListen = false;
    // `shelf` here too: the thread the first message opens goes on as this
    // element, and from then on it is a thread like any other.
    return `<retinue-conversation shelf shelf-leave minimize${project}></retinue-conversation>`;
  }

  _listView() {
    // A new thread is always an active chat, so the composer would be
    // confusing while the Archived or Edits filter is showing — hide it there.
    const newBtn = (this._full && this._scope !== 'active')
      ? '' : '<button class="new" data-new>+ New conversation with Ara</button>';
    // The tabs area takes all remaining height and scrolls; the New button and
    // page link stay pinned at the bottom, within thumb reach. The read-aloud
    // bar sits between them: a reading follows the user out of its thread.
    return this._filterHtml() +
      `<div class="tabs${this._view === 'list' ? ' as-list' : ''}">` +
      `${this._tabsHtml()}${this._emptyHtml()}${this._moreHtml()}</div>` +
      `<retinue-read-aloud></retinue-read-aloud>` +
      `<div class="list-foot">${newBtn}${this._footerHtml()}</div>`;
  }

  // Active/Archived/Edits/Cowork switch — only in the dedicated full-page view.
  // The last two filters are where the normally hidden kinds remain reachable:
  // project edit-command threads, and the audit threads the Ask-Ara MCP
  // connector writes for every exchange with an outside Claude session.
  _filterHtml() {
    if (!this._full) return '';
    // Edits and Cowork alone, where this page keeps only those (?list=):
    // the rest is the Conversations page's.
    if (this.getAttribute('list-href')) {
      const tab = (scope, label) =>
        `<button class="filter-tab${this._scope === scope ? ' on' : ''}" data-scope="${scope}">${label}</button>`;
      return `<div class="filter">${tab('edits', 'Edits')}${tab('cowork', 'Cowork')}</div>`;
    }
    const tab = (scope, label) =>
      `<button class="filter-tab${this._scope === scope ? ' on' : ''}" data-scope="${scope}">${label}</button>`;
    // Desk and Shelf (issue #505): the same words as the Chats page.
    return `<div class="filter">${tab('active', 'Desk')}${tab('archived', 'Shelf')}` +
      `${tab('edits', 'Edits')}${tab('cowork', 'Cowork')}${tab('bin', 'Bin')}</div>`;
  }

  _emptyHtml() {
    if (this._threads.length) return '';
    const msg = (this._full && this._scope === 'archived')
      ? 'Nothing on the shelf.'
      : (this._full && this._scope === 'bin')
        ? 'The Bin is empty.'
      : (this._full && this._scope === 'edits')
        ? 'No edit commands yet. Dictate or type one on a project page.'
        : (this._full && this._scope === 'cowork')
          ? 'No cowork sessions yet. These appear when an outside Claude session asks Ara something.'
          : 'No conversations yet.';
    return `<div class="empty"><span class="e-ico" aria-hidden="true">&#x1F4AC;</span><p>${msg}</p></div>`;
  }

  // The end of the Archived tab while the gateway holds more of it.
  _moreHtml() {
    if (!this._hasMore || !this._threads.length) return '';
    return '<button type="button" class="more" data-more>Load more</button>';
  }

  // The card links out to the full page; the full page's way home is the
  // navigation row at the top of conversations.html (components/nav.js).
  _footerHtml() {
    if (this._full) return '';
    return `<a class="all-link" href="/chats.html">${this._allLinkLabel()}</a>`;
  }

  _allLinkLabel() {
    // The count is a "there is more over there" hint, so it only earns its place
    // while the list is actually truncated.
    const more = this._threads.length > this._shownThreads().length
      ? ` (${this._threads.length})` : '';
    return `All conversations${more} &rarr;`;
  }

  _tabsHtml() {
    return this._shownThreads().map((t) => {
      const meta = [
        t.initiator === 'agent' ? 'Retinue' : 'You',
        t.updated ? fmtAge(t.updated) : '',
        t.archived ? 'archived' : '',
        t.muted ? 'muted' : '',
      ].filter(Boolean).join(' · ');
      // The project gets its own line: in the meta (which never wraps) a long
      // project title widened the auto column until it pushed the thread's
      // own title out and the tile past the page edge.
      const proj = t.project_title
        ? `<small class="t-proj">${esc(t.project_title)}</small>` : '';
      // Edit-command threads only ever appear under the Edits filter (or on
      // their project's page) — badge them so their nature is obvious there.
      const editTag = t.kind === 'edit' ? '<span class="tag-edit">edit</span>' : '';
      const inner =
        `<span class="t-title">${t.starred ? STAR_MARK : ''}` +
        `${t.unread ? '<span class="dot" role="img" aria-label="Unread"></span>' : ''}` +
        editTag +
        `<span class="t-name">${esc(t.title || 'Conversation')}</span></span>` +
        `<small class="t-meta">${esc(meta)}` +
        `${t.muted ? ' <span class="mute-mark" aria-hidden="true">&#128277;</span>' : ''}</small>` +
        proj +
        (t.last_preview ? `<small class="t-prev">${esc(t.last_preview)}</small>` : '');
      if (!this._swipe) {
        return `<button class="tab${t.unread ? ' unread' : ''}" data-open="${esc(t.id)}">${inner}</button>`;
      }
      // The full page: the tile slides over its quick action and its tray.
      // A tap reaches the thread through the gesture (it swallows the click
      // a swipe ends in), so the tile carries no data-open of its own.
      const inBin = !!t.binned_at;
      const quick = inBin ? 'unbin' : t.archived ? 'restore' : 'archive';
      const act = (label, set, title) =>
        `<button type="button" class="${set}" data-act="${set}" title="${title}">${label}</button>`;
      // Bin (issue #505): kept and restorable until the Shredder takes it;
      // not for a starred thread, nor a chat's companion (it goes with its
      // chat). Shred — erased for good — is the Bin's alone.
      const bin = (t.starred || t.kind === 'companion') ? '' : act('Bin', 'bin',
        `Into the Bin: kept and restorable${t.shred_at ? ` until ${esc(String(t.shred_at).slice(0, 10))}` : ''}, then shredded`);
      const tray = inBin
        ? act('Restore', 'unbin', 'Take this thread out of the Bin') +
          act('Shred', 'delete', 'Erase this thread and its attachments now. What it already did stays done')
        : starButtonHtml(!!t.starred, (set) => `data-act="${set}"`) + (t.archived
        ? act('Restore', 'restore', 'Put this thread back in the list') +
          (t.muted
            ? act('Unmute', 'unmute', 'Stay on the Shelf, but come back when something new arrives')
            : act('Mute', 'mute', 'Keep it out of the list, even when something new arrives')) + bin
        : act('Shelve', 'archive', 'Onto the Shelf until something new arrives') +
          act('Mute', 'mute', 'Onto the Shelf, and something new does not bring it back') + bin);
      const QUICK = { archive: 'Shelve', restore: 'Restore', unbin: 'Restore' };
      return `<div class="swipe" data-id="${esc(t.id)}" data-quick="${quick}">` +
        `<div class="quick ${quick}" aria-hidden="true">${QUICK[quick]}</div>` +
        `<div class="tray">${tray}</div>` +
        `<button type="button" class="tab row${t.unread ? ' unread' : ''}" draggable="false">${inner}</button>` +
        `</div>`;
    }).join('');
  }

  _wire() {
    const root = this.shadowRoot;
    const tabs = root.querySelector('.tabs');
    if (tabs) this._wireRows(tabs);
    const nw = root.querySelector('[data-new]');
    if (nw) nw.addEventListener('click', () => this._openComposer());
    root.querySelectorAll('[data-scope]').forEach((el) =>
      el.addEventListener('click', () => this._setScope(el.getAttribute('data-scope'))));
    root.querySelectorAll('[data-setview]').forEach((el) =>
      el.addEventListener('click', () => {
        this._view = el.getAttribute('data-setview');
        setViewPref('conversations', this._view);
        this.render();
      }));
  }
}

const CSS = `
  :host { display: flex; flex-direction: column; min-height: 0; height: 100%; }
  * { box-sizing: border-box; }
  button { font: inherit; }
  button:focus-visible, a:focus-visible {
    outline: 2px solid var(--accent, #6ea8fe); outline-offset: 1px; }

  /* The card is chrome-less on phones (edge-to-edge, app-like) and becomes a
     framed card again on wide screens where the page has room around it. */
  .card { flex: 1; min-height: 0; display: flex; flex-direction: column; }
  @media (min-width: 700px) {
    .card { background: var(--card, #151922); border: 1px solid var(--line, rgba(231, 235, 242, .08));
            border-radius: var(--radius, 16px); padding: 14px 16px; }
  }
  header { flex: none; display: flex; align-items: center; justify-content: space-between;
           gap: 8px; padding: 0 2px 10px; }
  h2 { font-size: .82rem; font-weight: 600; letter-spacing: .06em; text-transform: uppercase;
       color: var(--muted, #8b93a3); margin: 0; }
  .badge { background: var(--high, #ff6b6b); color: #fff; font-size: .7rem; font-weight: 700;
           border-radius: 10px; padding: 1px 7px; }
  .content { flex: 1; min-height: 0; display: flex; flex-direction: column; }
  /* The open conversation fills the card; it lays itself out inside. */
  retinue-conversation { flex: 1; min-height: 0; }
  /* The open thread, and beside it the conversations about it (issue #505):
     a second column on a wide screen; on a phone the panel takes the lower
     part of the page under the thread. */
  .thread-wrap { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: 10px; }
  .thread-wrap > retinue-conversation { flex: 1 1 auto; min-height: 0; }
  .about-panel { flex: 0 0 45%; min-height: 0; border-top: 1px solid var(--line, rgba(231, 235, 242, .08));
                 padding-top: 8px; }
  @media (min-width: 900px) {
    .thread-wrap.with-about { flex-direction: row; }
    .about-panel { flex: 0 0 clamp(300px, 32vw, 440px); border-top: 0; padding-top: 0;
                   border-left: 1px solid var(--line, rgba(231, 235, 242, .08)); padding-left: 10px; }
  }

  /* ── List view ─────────────────────────────────────────────────────────── */
  /* On phones the PAGE is the scroller (see styles.css), so .tabs must NOT be
     a scroll container there: a touch that starts on a row would latch onto it
     (any subpixel overflow makes it "scrollable") and overscroll-behavior:
     contain would then swallow the gesture instead of chaining it to the page
     — leaving only the thin margin outside the card scrollable by finger.
     Only the wide layout, where the frame is fixed and the list genuinely
     scrolls internally, makes it a (contained) scroller.

     Threads are tiles that reflow into as many columns as fit: one on a phone
     (min(100%, …) collapses the track to whatever width there is), several once
     the card is wide — where the list also shows every thread, not five (see
     _shownThreads). So the room is used in both directions instead of five rows
     being stretched across a desktop column. align-content: start keeps a short
     list at its natural height rather than blowing the tiles up.

     grid-auto-rows: max-content is load-bearing: a swipe wrapper clips
     (overflow: hidden), so its automatic minimum height is zero, and an auto
     row may shrink to that. Once the tiles outgrow the scroller — a page or
     two of "Load more" on the Archived tab — the rows were squeezed into the
     visible height as thin bars instead of the list scrolling. */
  .tabs { flex: 1; min-height: 0; display: grid; align-content: start;
          grid-auto-rows: max-content;
          grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr));
          gap: 8px; padding: 2px; }
  /* The header's view toggle (base.js) forces a single full-width column. */
  .tabs.as-list { grid-template-columns: minmax(0, 1fr); }
  .empty { grid-column: 1 / -1; }
  @media (min-width: 1000px) and (min-height: 480px) {
    .tabs { overflow-y: auto; overscroll-behavior: contain; }
  }
  .tab { flex: none; text-align: left; background: var(--card-2, #1c2230); border: 0;
         border-radius: 14px; padding: 11px 13px; color: var(--fg, #e7ebf2); cursor: pointer;
         display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: baseline;
         gap: 2px 10px; -webkit-tap-highlight-color: transparent;
         user-select: none; -webkit-user-select: none; touch-action: manipulation; }
  /* Hover affordance only where a hover pointer exists — on touch screens the
     sticky :hover outline reads as the row being "selected" by a scroll touch. */
  @media (hover: hover) {
    .tab:hover { outline: 1px solid var(--accent, #6ea8fe); }
  }
  .tab.unread { box-shadow: inset 3px 0 0 0 var(--accent, #6ea8fe); }
  /* The full page's tiles swipe (swipe-rows.js): the tile slides over its
     quick action and its tray, inside a wrapper that is the grid cell. */
  ${SWIPE_CSS}
  .swipe { border-radius: 14px; }
  .swipe > .tab { width: 100%; height: 100%; }
  @media (hover: hover) {
    .swipe > .tab:hover { outline-offset: -1px; }
  }
  .t-meta .mute-mark { font-size: .9em; }
  .t-title { display: flex; align-items: center; gap: 7px; min-width: 0; font-weight: 600; }
  /* Titles are what the list is read for, so give them a second line before
     cutting: agent-opened threads carry a whole subject line, and one line of
     ellipsis hid most of it. */
  .t-name { overflow: hidden; overflow-wrap: anywhere; display: -webkit-box;
            -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
  .dot { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--high, #ff6b6b); }
  .tag-edit { flex: none; font-size: .62rem; font-weight: 700; letter-spacing: .04em;
              text-transform: uppercase; color: var(--accent, #6ea8fe);
              border: 1px solid var(--accent, #6ea8fe); border-radius: 6px; padding: 1px 5px; }
  .t-meta { color: var(--muted, #8b93a3); font-size: .72rem; white-space: nowrap; }
  .t-proj { grid-column: 1 / -1; min-width: 0; color: var(--accent, #6ea8fe); font-size: .74rem;
            white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .t-prev { grid-column: 1 / -1; color: var(--muted, #8b93a3); font-size: .8rem; line-height: 1.35;
            display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .empty { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
           gap: 6px; color: var(--muted, #8b93a3); text-align: center; padding: 24px 12px; }
  .empty .e-ico { font-size: 2rem; opacity: .55; }
  .empty p { margin: 0; max-width: 32ch; }
  .more { grid-column: 1 / -1; background: transparent; color: var(--accent, #6ea8fe);
          border: 1px solid var(--accent, #6ea8fe); border-radius: 14px; padding: 10px;
          font-weight: 600; cursor: pointer; -webkit-tap-highlight-color: transparent; }
  .more:active { filter: brightness(1.12); }
  .list-foot { flex: none; display: flex; flex-direction: column; gap: 10px; padding-top: 12px; }
  .new { width: 100%; background: var(--accent, #6ea8fe); color: #0b0d12; border: 0;
         border-radius: 14px; padding: 12px; font-weight: 650; font-size: .95rem; cursor: pointer;
         -webkit-tap-highlight-color: transparent; }
  .new:active { filter: brightness(1.12); }
  .filter { flex: none; display: flex; background: var(--card-2, #1c2230); border-radius: 12px;
            padding: 3px; margin-bottom: 10px; }
  .filter-tab { flex: 1; background: transparent; border: 0; border-radius: 9px; padding: 7px;
                color: var(--muted, #8b93a3); cursor: pointer; }
  .filter-tab.on { background: var(--accent, #6ea8fe); color: #0b0d12; font-weight: 600; }
  .all-link { color: var(--accent, #6ea8fe); text-decoration: none; font-size: .85rem;
              text-align: center; padding: 2px; }
  .all-link:hover { text-decoration: underline; }
`;

customElements.define('retinue-conversations', RetinueConversations);
