// A project's own page (project.html?id=<project URI>).
//
// Three ways to change a project, in increasing weight:
//  1. Quick command (the bar at the bottom, typed or dictated): the request is
//     handed to Ara as a conversation of kind "edit" — linked to this project,
//     hidden from the normal conversation list — and Ara applies it to the
//     project's source file. The page shows her one-line confirmation and
//     reloads the content.
//  2. Direct editing: the pencil switches the page to a raw-Markdown editor
//     over the whole file (frontmatter included). Saving posts the new content
//     with the sha of what was loaded, so a concurrent change by an agent or
//     another device surfaces as a conflict instead of being clobbered.
//  3. A real conversation: "Discuss with Ara" opens the dashboard composer
//     pre-linked to this project (a normal, visible thread). The page lists
//     the project's threads above its notes, so an ongoing discussion is
//     picked up again rather than started twice.
//
// Data comes from the gateway:
//   GET  /projects/item?id=…   -> {id, title, path, markdown, sha256}
//   POST /projects/item        -> save {id, content, base_sha}
//   POST /conversations        -> quick edit command ({kind:"edit", project})
//   GET  /conversations?all&project=…      -> the project's threads (kind chat)

import { esc, fmtAge, starredFirst, visibleHeight } from './base.js';
import { renderMarkdown, renderInline, MD_CSS } from './markdown.js';
import { canRecord, micErrorText, recordingRowHtml, statusRowHtml, Waveform, VOICE_CSS } from './voice.js';
import { shelf, goLive, takeRestore } from './shelf-store.js';
// Leaving the page never waits on what is typed here: the command bar's text
// and an unsaved edit are kept on the device (drafts.js) and a dictation is
// finished by the service worker (dictation.js), all of it back in its field
// when the user returns.
import { loadDraft, saveDraft } from './drafts.js';
import { requestMessageHealthSync } from './shell.js';
import { transcribe, handOff, adopt } from './dictation.js';
import { dictateButtonHtml, wireDictation, DICTATE_CSS } from './dictate-field.js';
import { shelfReasonText, binProposalText } from './project-places.js';
import { placeButtonsHtml, bindPlaceButtons, PLACE_CSS } from './place-buttons.js';

const APPLY_POLL_MS = 3000;
// The recorder hands over its audio in slices this long, so a page left with
// the mic live has all but the last fraction of a second to hand on.
const REC_SLICE_MS = 250;
// The platform caps keepalive request bodies at 64 KiB in flight per page.
const KEEPALIVE_BYTES = 32 * 1024;
// Frontmatter keys that are rendered elsewhere (or meaningless to the user)
// and therefore left out of the meta chips.
// binned_at, shelved_at and an agent's Bin proposal: the place line under
// the title says them in words (issue #505).
const HIDDEN_FM_KEYS = new Set(['id', 'title', 'binned_at', 'shelved_at',
  'bin_proposed', 'bin_proposed_note', 'bin_proposed_at', 'bin_proposed_by']);
// Frontmatter keys shown as a callout above the chips: what the project needs
// next is the first thing to read on its page.
const LEAD_FM_KEYS = ['current_next_action', 'next_action'];
// Scalar values longer than this read better as a full-width row than a chip.
const LONG_VALUE = 60;
// Lists with more items than this collapse into a disclosure ("Emails · 14").
const INLINE_LIST_MAX = 3;

// Parse the leading --- fenced frontmatter block the way the chambers'
// md2ttl converter does: scalar `key: value` lines plus simple `- item` lists.
// Returns {fields: Map, body: string}.
function splitFrontmatter(markdown) {
  const m = /^---\n([\s\S]*?)\n---\s*\n?/.exec(markdown || '');
  if (!m) return { fields: new Map(), body: markdown || '' };
  const fields = new Map();
  let currentList = null;
  let block = null; // {key, folded, lines} while inside a `key: >-` / `key: |` scalar
  const endBlock = () => {
    if (!block) return;
    const text = block.folded ? block.lines.join(' ').replace(/\s+/g, ' ') : block.lines.join('\n');
    fields.set(block.key, text.trim());
    block = null;
  };
  for (const raw of m[1].split('\n')) {
    if (block) {
      if (/^\s+\S/.test(raw) || raw.trim() === '') { block.lines.push(raw.trim()); continue; }
      endBlock();
    }
    const item = /^\s*-\s+(.*)$/.exec(raw);
    if (item && currentList !== null) {
      fields.get(currentList).push(stripQuotes(item[1].trim()));
      continue;
    }
    const kv = /^([A-Za-z0-9_]+):\s*(.*)$/.exec(raw);
    if (!kv) continue;
    const value = kv[2].trim();
    if (/^[>|][+-]?$/.test(value)) {
      block = { key: kv[1], folded: value[0] === '>', lines: [] };
      currentList = null;
    } else if (value === '') {
      fields.set(kv[1], []);
      currentList = kv[1];
    } else {
      fields.set(kv[1], stripQuotes(value));
      currentList = null;
    }
  }
  endBlock();
  return { fields, body: (markdown || '').slice(m[0].length) };
}

function stripQuotes(v) {
  return (v.length >= 2 && v[0] === v[v.length - 1] && (v[0] === '"' || v[0] === "'"))
    ? v.slice(1, -1) : v;
}

// 'actor:jane-doe' / 'urn:retinue:actor:x' -> 'Jane Doe'
function humanizeRef(v) {
  const tail = String(v).split(':').pop() || '';
  if (!/^[a-z0-9_-]+$/i.test(tail)) return v;
  return tail.split(/[-_]/).map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(' ');
}

// One list entry for display: an Obsidian-style [[wiki-link]] shows as its
// bare name (the page cannot resolve it to a file), anything else as inline
// Markdown.
function listItemHtml(v) {
  const wiki = /^\[\[([^\]|]+)(?:\|([^\]]+))?\]\]$/.exec(String(v).trim());
  return wiki ? esc((wiki[2] || wiki[1]).trim()) : renderInline(v);
}

// A scalar that is really a comma-separated run of [[wiki-links]] (written
// inline instead of as a YAML list) -> its items; otherwise null.
function wikiRun(v) {
  const items = String(v).match(/\[\[[^\]]+\]\]/g);
  if (!items || items.length < 2) return null;
  const rest = String(v).replace(/\[\[[^\]]+\]\]/g, '').replace(/[\s,;]/g, '');
  return rest ? null : items;
}

class RetinueProjectPage extends HTMLElement {
  constructor() {
    super();
    this._id = new URLSearchParams(location.search).get('id') || '';
    this._item = null;       // {id, title, path, markdown, sha256}
    this._threads = [];      // the project's conversation summaries, newest first
    this._state = 'loading'; // loading | ok | missing | offline
    this._mode = 'view';     // view | edit
    this._draft = '';        // editor content while in edit mode
    this._editBase = '';     // the sha the edit was started from (the save's base)
    this._saving = false;
    this._editError = '';    // save failure / conflict message
    this._cmd = '';          // quick-command draft
    this._sending = false;
    this._apply = null;      // {cid, status: 'working'|'done'|'failed', reply}
    this._applyTimer = null;
    this._recState = 'idle'; // idle | recording
    this._recChunks = [];
    this._mediaRecorder = null;
    this._recStream = null;
    this._recIntent = null;  // what to do with the transcript: 'review' | 'send'
    this._recAborted = false; // recording was discarded via the abort button
    // The dictation job in flight, or null: {sending, phase} — it owns the
    // command bar (as a status line) until it completes, so the text field
    // (and with it the phone keyboard) never has to reappear mid-flow.
    this._voiceJob = null;
    this._focusCmdNext = false; // focus the command field after the next render
    this._cmdError = '';
    // Live waveform on the recording row's canvas (shared renderer, voice.js).
    this._wave = new Waveform(this);
    // Frontmatter lists the user expanded — kept across re-renders.
    this._openLists = new Set();
  }

  connectedCallback() {
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    // What an earlier visit left here: the command bar's text, an edit not
    // yet saved (reopened once the project is read, see load), dictations
    // for the command bar. Leaving keeps what is here now (_leaving).
    if (this._id && !this._restored) {
      this._restored = true;
      const cmd = loadDraft(this._cmdKey());
      if (cmd && typeof cmd.text === 'string' && !this._cmd) this._cmd = cmd.text;
      this._keptEdit = loadDraft(this._editKey());
      this._adoptDictations();
    }
    if (!this._onLeave) {
      this._onLeave = () => this._leaving();
      window.addEventListener('pagehide', this._onLeave);
    }
    // Back from the back-forward cache: another page may have written the
    // command bar's draft on the device meanwhile (a dictation of this page's
    // taken there) — this page's copy is the older one.
    if (!this._onShow) {
      this._onShow = (e) => { if (e && e.persisted) this._refreshCmd(); };
      window.addEventListener('pageshow', this._onShow);
    }
    // Where "back" leads, as on the chat page: opened from inside the app (a
    // row on the home, the projects list) there is an entry to return to;
    // opened cold (a push, a bookmark) the home is the landing place.
    this._fromApp = (() => {
      try {
        const ref = document.referrer;
        return !!ref && new URL(ref, location.href).origin === location.origin;
      } catch (_e) { return false; }
    })();
    // The back button is the navigation row's (components/nav.js), at the
    // top of the page; it hands the press here (_onBack).
    this._nav = document.querySelector('retinue-nav');
    if (this._nav && !this._onNavBack) {
      this._onNavBack = () => this._onBack();
      this._nav.addEventListener('retinue-back', this._onNavBack);
    }
    // The shelf (issue #282): this project is the page being shown, and a
    // restore handed over by its shelf item is applied once it is read.
    if (this._id && !this._shelfRelease) {
      this._shelfRelease = goLive(this._shelfKey());
      this._shelfRestore = takeRestore(this._shelfKey());
    }
    this.render();
    this.load();
    // Content may be changed elsewhere (Ara, another device) while the page
    // sits in a background tab — refresh the view (never an open editor) when
    // the user comes back to it.
    this._onVisible = () => {
      if (!document.hidden && this._mode === 'view') this.load();
    };
    document.addEventListener('visibilitychange', this._onVisible);
    // The command bar's cap follows the visible height, which the keyboard
    // changes without a keystroke (viewport.js says when).
    this._onViewport = () => { if (this._grow) this._grow(); };
    window.addEventListener('retinue-viewport', this._onViewport);
  }

  disconnectedCallback() {
    if (this._onLeave) window.removeEventListener('pagehide', this._onLeave);
    this._onLeave = null;
    if (this._onShow) window.removeEventListener('pageshow', this._onShow);
    this._onShow = null;
    if (this._shelfRelease) this._shelfRelease();
    this._shelfRelease = null;
    if (this._nav && this._onNavBack) this._nav.removeEventListener('retinue-back', this._onNavBack);
    this._nav = null;
    this._onNavBack = null;
    document.removeEventListener('visibilitychange', this._onVisible);
    window.removeEventListener('retinue-viewport', this._onViewport);
    if (this._applyTimer) clearTimeout(this._applyTimer);
    this._stopRecording();
    this._wave.stop();
    this._stopStream();
  }

  async load() {
    if (!this._id) { this._state = 'missing'; this.render(); return; }
    const threads = this._loadThreads();
    try {
      const res = await fetch(`/projects/item?id=${encodeURIComponent(this._id)}`,
        { cache: 'no-store' });
      if (res.status === 404) { this._state = 'missing'; this.render(); return; }
      if (!res.ok) throw new Error(String(res.status));
      this._item = await res.json();
      this._state = 'ok';
      this._reopenEdit();
    } catch (_err) {
      // Keep showing the last loaded state if we have one; otherwise offline.
      if (!this._item) this._state = 'offline';
    }
    await threads;
    this.render();
  }

  // ── Kept on the device: what leaving must not cost ─────────────────────────
  _cmdKey() { return `project-cmd:${this._id}`; }
  _editKey() { return `project-edit:${this._id}`; }

  _keepCmd() {
    if (!this._id) return;
    // A command on the wire as the page goes as a keepalive request is one the
    // browser finishes: what is kept is only what was typed after it.
    let text = this._cmd || '';
    if (this._sendingCmd && text.trim().startsWith(this._sendingCmd)) {
      text = text.trim().slice(this._sendingCmd.length).trimStart();
    }
    saveDraft(this._cmdKey(), text.trim() ? { text } : null);
  }

  // The command bar's draft as the device holds it now, into this page.
  _refreshCmd() {
    const kept = loadDraft(this._cmdKey());
    const text = kept && typeof kept.text === 'string' ? kept.text : '';
    if (text === this._cmd) return;
    this._cmd = text;
    if (this._mode === 'view') this.render();
  }

  _keepEdit() {
    if (!this._id) return;
    const unsaved = this._mode === 'edit' && this._item && this._draft !== this._item.markdown;
    saveDraft(this._editKey(), unsaved ? { text: this._draft, base: this._editBase } : null);
  }

  // An edit an earlier visit left unsaved opens again, as it was left, over
  // the version it was started from: a save checks that base, so a change
  // made to the file meanwhile surfaces as the usual conflict instead of
  // being overwritten.
  _reopenEdit() {
    const kept = this._keptEdit;
    this._keptEdit = null;
    if (!kept || typeof kept.text !== 'string' || this._mode === 'edit') return;
    if (kept.text === this._item.markdown) { saveDraft(this._editKey(), null); return; }
    this._mode = 'edit';
    this._draft = kept.text;
    this._editBase = kept.base || this._item.sha256;
    this._editError = '';
  }

  // Dictations an earlier visit left for the command bar: each owns the bar
  // (as a status line) until its text is in the field, for review.
  _adoptDictations() {
    adopt(this._cmdKey(), (job) => {
      this._adopted = (this._adopted || 0) + 1;
      if (!this._voiceJob) this._voiceJob = { sending: false, phase: 'transcribing', adopted: true };
      this.render();
      job.then((text) => {
        if (text) {
          this._cmd = this._cmd ? `${this._cmd.replace(/\s*$/, '')} ${text}` : text;
          this._keepCmd();
        } else {
          this._cmdError = 'No speech was detected in the recording.';
        }
      }, (err) => {
        if (err && err.message === 'elsewhere') this._refreshCmd();
        else this._cmdError = "Couldn't transcribe the recording. Please try again.";
      }).finally(() => {
        this._adopted -= 1;
        if (!this._adopted && this._voiceJob && this._voiceJob.adopted) this._voiceJob = null;
        if (this._mode === 'view') this.render();
      });
    });
  }

  // The page is going: what is typed is written as it stands (it is written
  // as it changes, too), and a live recording is handed on — leaving acts as
  // ✓, the transcript waiting in the command bar.
  _leaving() {
    this._keepCmd();
    this._keepEdit();
    if (this._recState !== 'recording' || this._recAborted) return;
    const chunks = this._recChunks || [];
    this._recAborted = true;
    this._recChunks = [];
    this._stopRecording();
    this._stopStream();
    if (!chunks.length) return;
    const type = (this._mediaRecorder && this._mediaRecorder.mimeType) || chunks[0].type || 'audio/webm';
    handOff(this._cmdKey(), new Blob(chunks, { type }), '/conversations/transcribe');
  }

  // The discussions linked to this project (archived ones included, shown
  // folded). Edit-command threads are left out: each is one applied change,
  // reachable from its own confirmation and under the Edits filter.
  async _loadThreads() {
    try {
      const res = await fetch(`/conversations?all&project=${encodeURIComponent(this._id)}`,
        { cache: 'no-store' });
      if (!res.ok) return;
      const body = await res.json();
      this._threads = Array.isArray(body.conversations) ? body.conversations : [];
    } catch (_err) { /* offline — keep the last list */ }
  }

  // ── Direct editing ─────────────────────────────────────────────────────────

  _startEdit() {
    if (!this._item) return;
    // Switching to the raw editor hides the command bar — like navigating away
    // in the conversations card, it finishes a live recording as if the green
    // check was tapped; the transcript waits in the command draft.
    this._finishRecording('review');
    this._mode = 'edit';
    this._draft = this._item.markdown;
    this._editBase = this._item.sha256;
    this._editError = '';
    this.render();
  }

  // Back goes back, editing or not — the edit is kept on the device and the
  // editor opens again with it on the next visit (_reopenEdit). It used to be
  // the editor's cancel while editing, which dropped the changes; the bar's ×
  // is the one deliberate way to do that now.
  _onBack() {
    this._goBack();
  }

  // The editor's ×: the changes are dropped, for good.
  _cancelEdit() {
    this._mode = 'view';
    this._editError = '';
    this._keepEdit();
    this.render();
    this.load(); // pick up anything that changed while the editor was open
  }

  async _save() {
    if (this._saving || !this._item) return;
    this._saving = true;
    this._editError = '';
    this.render();
    try {
      const res = await fetch('/projects/item', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: this._item.id, content: this._draft, base_sha: this._editBase || this._item.sha256,
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (res.status === 409) {
        // Adopt the server's sha so a deliberate second Save overwrites.
        this._item.sha256 = body.sha256 || this._item.sha256;
        this._editBase = this._item.sha256;
        this._keepEdit();
        this._editError = 'This project changed in the background while you were '
          + 'editing. Save again to overwrite that change, or Cancel to see it.';
        return;
      }
      if (!res.ok) throw new Error(String(res.status));
      this._item.markdown = this._draft;
      this._item.sha256 = body.sha256 || '';
      this._mode = 'view';
      this._keepEdit();
    } catch (_err) {
      this._editError = "Couldn't save — check the connection and try again.";
    } finally {
      this._saving = false;
      this.render();
    }
  }

  // ── Quick commands via Ara (typed or dictated) ─────────────────────────────

  async _sendCommand(text) {
    const cmd = (text || '').trim();
    if (!cmd || this._sending || !this._item) return;
    // A keepalive request: should the page be left while it is on the wire,
    // the browser still delivers it, and the bar keeps only what was typed
    // after it (_keepCmd). A command too long for one is kept whole.
    const keepalive = cmd.length * 3 <= KEEPALIVE_BYTES;
    this._sending = true;
    this._sendingCmd = keepalive ? cmd : '';
    this._cmdError = '';
    this.render();
    try {
      const body = {
        message: cmd,
        kind: 'edit',
        project: this._item.id,
        project_title: this._item.title,
        title: `Edit: ${this._item.title}`,
      };
      // Inside the Android shell the phone syncs its health data with every
      // message, as from a thread's composer (shell.js, RetinueShell/8).
      const sync = requestMessageHealthSync();
      if (sync) body.shell_health_sync = { id: sync };
      const res = await fetch('/conversations', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        keepalive,
      });
      if (!res.ok) throw new Error(String(res.status));
      const conv = await res.json();
      this._cmd = '';
      this._sendingCmd = '';
      this._keepCmd();
      this._apply = { cid: conv.id, status: 'working', reply: '' };
      this._pollApply();
    } catch (_err) {
      this._cmdError = "Couldn't reach Ara — check the connection and try again.";
    } finally {
      this._sending = false;
      this._sendingCmd = '';
      this.render();
    }
  }

  async _pollApply() {
    if (this._applyTimer) clearTimeout(this._applyTimer);
    const apply = this._apply;
    if (!apply || apply.status !== 'working') return;
    try {
      const res = await fetch(`/conversations/${apply.cid}`, { cache: 'no-store' });
      if (res.ok) {
        const conv = await res.json();
        const msgs = conv.messages || [];
        const last = msgs[msgs.length - 1] || {};
        if (!conv.pending && last.role === 'assistant') {
          apply.status = 'done';
          apply.reply = last.text || 'Done.';
          this.render();
          this.load(); // the file most likely changed
          return;
        }
      }
    } catch (_err) { /* offline blip — keep polling */ }
    this._applyTimer = setTimeout(() => this._pollApply(), APPLY_POLL_MS);
  }

  _dismissApply() {
    if (this._applyTimer) clearTimeout(this._applyTimer);
    this._apply = null;
    this.render();
  }

  // ── Voice input for the command bar ────────────────────────────────────────
  // Same flow as the conversation composer (see conversations.js): the mic
  // swaps the bar for a recording row — abort ✕ | live waveform | review ✓ |
  // send ➤ — then a status line while the dictation is transcribed (and, on
  // the send path, sent), so the text field and the phone keyboard never
  // reappear mid-flow.

  async _startRecording() {
    if (this._recState !== 'idle' || this._voiceJob) return;
    if (!canRecord()) {
      this._cmdError = 'Voice recording is not supported on this device.';
      this.render();
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      this._recStream = stream;
      this._recChunks = [];
      this._recIntent = null;
      this._recAborted = false;
      const mr = new MediaRecorder(stream);
      this._mediaRecorder = mr;
      mr.addEventListener('dataavailable', (e) => {
        if (e.data && e.data.size) this._recChunks.push(e.data);
      });
      mr.addEventListener('stop', () => this._onRecordingStopped());
      // In slices, so a page left with the mic live has the audio in hand
      // (_leaving).
      mr.start(REC_SLICE_MS);
      this._recState = 'recording';
      this._cmdError = '';
      this.render();
      this._wave.start(stream);
    } catch (err) {
      this._recState = 'idle';
      this._cmdError = micErrorText(err);
      this._stopStream();
      this.render();
    }
  }

  // Abort: throw the recording away and return to the plain command bar.
  _abortRecording() {
    if (this._recState !== 'recording' || this._recIntent || this._recAborted) return;
    this._recAborted = true;
    this._stopRecording();
  }

  // Check / send buttons: stop the recorder with the chosen intent; the actual
  // work continues in _onRecordingStopped once the recorder flushes its chunks.
  // A decision already taken (an earlier tap, or abort) wins over later calls.
  _finishRecording(intent) {
    if (this._recState !== 'recording' || this._recIntent || this._recAborted) return;
    this._recIntent = intent;
    this._stopRecording();
  }

  _stopRecording() {
    try {
      if (this._mediaRecorder && this._mediaRecorder.state !== 'inactive') {
        this._mediaRecorder.stop();
      }
    } catch (_e) { /* ignore */ }
  }

  _stopStream() {
    if (this._recStream) {
      try { this._recStream.getTracks().forEach((tr) => tr.stop()); } catch (_e) { /* ignore */ }
      this._recStream = null;
    }
  }

  async _onRecordingStopped() {
    this._wave.stop();
    this._stopStream();
    const chunks = this._recChunks || [];
    this._recChunks = [];
    const type = (this._mediaRecorder && this._mediaRecorder.mimeType)
      || (chunks[0] && chunks[0].type) || 'audio/webm';
    this._mediaRecorder = null;
    const intent = this._recIntent || 'review';
    this._recIntent = null;
    const aborted = this._recAborted;
    this._recAborted = false;
    this._recState = 'idle';
    if (aborted || !chunks.length) {
      this.render();
      return;
    }
    this._voiceJob = { sending: intent === 'send', phase: 'transcribing' };
    this.render();
    let toSend = '';
    try {
      // The service worker transcribes (dictation.js): a page left meanwhile
      // still gets the text into this command bar, for review.
      const text = await transcribe(this._cmdKey(), new Blob(chunks, { type }), '/conversations/transcribe');
      if (text) {
        // Append to anything already typed, like a dictation in the composer.
        this._cmd = this._cmd ? `${this._cmd.replace(/\s*$/, '')} ${text}` : text;
        this._keepCmd();
        if (intent === 'send') toSend = this._cmd;
      } else {
        this._cmdError = 'No speech was detected in the recording.';
      }
    } catch (err) {
      // Taken by another page while this one was frozen (dictation.js,
      // 'elsewhere'): its text is in the bar's draft on the device.
      if (err && err.message === 'elsewhere') this._refreshCmd();
      else this._cmdError = "Couldn't transcribe the recording. Please try again.";
    }
    if (toSend) {
      // Send path: the status row stays in place of the text field until the
      // command is handed to Ara, so the keyboard never appears. On failure
      // _sendCommand leaves _cmd in place for an unfocused manual retry.
      this._voiceJob.phase = 'sending';
      await this._sendCommand(toSend);
    }
    this._voiceJob = null;
    // Completion must not yank the user out of the raw editor if they switched
    // to it meanwhile — the transcript shows in the bar when they return to
    // the view mode. Only the deliberate review flow raises the keyboard.
    if (this._mode === 'view') {
      this._focusCmdNext = intent === 'review';
      this.render();
    }
  }

  // ── Rendering ──────────────────────────────────────────────────────────────

  render() {
    let body;
    if (this._state === 'loading') {
      body = `<div class="bar"><span class="bar-title muted">&#8230;</span></div>`;
    } else if (this._state === 'missing') {
      body = `<div class="bar"><span class="bar-title">Project</span></div>`
        + '<p class="muted">This project could not be found. It may have been renamed or finished.</p>';
    } else if (this._state === 'offline') {
      body = `<div class="bar"><span class="bar-title">Project</span></div>`
        + '<p class="muted">Offline &ndash; no current data.</p>';
    } else if (this._mode === 'edit') {
      body = this._editorHtml();
    } else {
      body = this._viewHtml();
    }
    // A re-render (a background reload, the apply status) must not throw the
    // reader back to the top of the page.
    const prev = this.shadowRoot.querySelector('.scroll');
    const scrollTop = prev ? prev.scrollTop : 0;
    this.shadowRoot.innerHTML = `<style>${CSS}${PLACE_CSS}${VOICE_CSS}${MD_CSS}${DICTATE_CSS}</style>`
      + `<section class="card">${body}</section>`;
    const next = this.shadowRoot.querySelector('.scroll');
    if (next && scrollTop) next.scrollTop = scrollTop;
    if (next && this._shelfRestore && this._state === 'ok') {
      next.scrollTop = Number(this._shelfRestore.scrollTop) || 0;
      this._shelfRestore = null;
    }
    this._wire();
    wireDictation(this.shadowRoot);
  }

  // ── The shelf (shelf-store.js, issue #282) ─────────────────────────────────
  // A project on the shelf is a parked page: its place is how far down it was
  // read. It never carries an Ara state.
  _shelfKey() { return `project:${this._id}`; }

  _minimize() {
    const it = this._item || {};
    const { fields } = splitFrontmatter(it.markdown || '');
    const sc = this.shadowRoot.querySelector('.scroll');
    shelf.minimize({
      key: this._shelfKey(), kind: 'project', id: this._id,
      title: fields.get('title') || it.title || 'Project',
      href: `/project.html?id=${encodeURIComponent(this._id)}`,
      location: { scrollTop: sc ? Math.round(sc.scrollTop) : 0 },
    });
    this._goBack();
  }

  // Back to wherever the project was opened from inside the app, or the home
  // when it was opened cold (a push, a bookmark) — see _fromApp.
  _goBack() {
    if (this._fromApp && history.length > 1) history.back();
    else location.href = '/';
  }

  _micHtml() {
    if (!canRecord()) return '';
    const disabled = this._sending ? 'disabled' : '';
    return `<button type="button" class="mic" data-mic title="Dictate a change" `
      + `aria-label="Dictate a change" ${disabled}>\u{1F3A4}</button>`;
  }

  _viewHtml() {
    const it = this._item;
    const { fields, body } = splitFrontmatter(it.markdown);
    const title = fields.get('title') || it.title || 'Project';
    // Editing should feel nearby but never shout: one muted pencil in the bar.
    const bar = `<div class="bar">`
      + `<span class="bar-title">${esc(title)}</span>`
      + `<button class="iconbtn" data-edit title="Edit this page" aria-label="Edit this page">&#9998;</button>`
      + `<button class="iconbtn" data-minimize title="Minimize to the shelf" aria-label="Minimize">`
      + `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4" `
      + `stroke-linecap="round" aria-hidden="true"><path d="M6 17h12"/></svg></button>`
      + `</div>`
      + this._placeHtml(fields);
    // Metadata and notes scroll together as one page between the fixed title
    // bar and the fixed footer/command bar — so a long frontmatter never
    // squeezes the notes into a sliver of their own.
    return bar
      + `<div class="scroll">`
      + this._metaHtml(fields)
      + this._threadsHtml()
      + `<div class="body">${body.trim() ? renderMarkdown(body) : '<p class="muted">No notes yet.</p>'}</div>`
      + `</div>`
      + `<div class="foot">`
      + `<a class="discuss" href="/conversations.html#new?project=${encodeURIComponent(it.id)}&title=${encodeURIComponent(title)}">`
      + `&#x1F4AC; Discuss with Ara</a>`
      + `<span class="path" title="${esc(it.path)}">${esc(it.path)}</span>`
      + `</div>`
      + this._applyHtml()
      + this._commandBarHtml();
  }

  // Desk · Shelf · Bin (issue #505), under the title: where the project is
  // and why ("On the Shelf — waiting on Anna until 3 Jan"), and the three
  // place buttons every conversation carries (place-buttons.js), the current
  // place marked and off. Desk is POST /projects/place `desk` (whatever holds
  // it on the Shelf ends, the Bin too), Shelf `shelve` (out of the Bin as
  // well), Bin `bin`. In the Bin, Shred beside them (two taps: the file is
  // deleted with a commit, so its content stays in the chamber's git
  // history). An agent's proposal to bin the project stands below, with Bin
  // it / Keep it. The place comes with the item (GET /projects/item
  // `place`); without it (an older gateway) the frontmatter's binned_at
  // decides, and otherwise the Desk.
  _placeHtml(fields) {
    const pl = (this._item && this._item.place) || {};
    const binned = pl.place ? pl.place === 'bin' : !!fields.get('binned_at');
    const btn = (act, label, title, cls = '') =>
      `<button type="button" class="place${cls}" data-place="${act}" title="${title}">${label}</button>`;
    const current = binned ? 'bin' : (pl.place === 'shelf' ? 'shelf' : 'desk');
    let where;
    let acts = '';
    if (binned) {
      const since = pl.binned_at || fields.get('binned_at');
      const armed = this._shredArmed;
      where = `In the Bin since ${esc(String(since || '').slice(0, 10))}`
        + (pl.shred_at ? ` · shredded ${esc(String(pl.shred_at).slice(0, 10))}` : '');
      acts = btn('shred', armed ? 'Shred? Stays in git history' : 'Shred',
        "Deletes the file with a commit; its content stays in the chamber's git history",
        ` danger${armed ? ' confirm' : ''}`);
    } else if (pl.place === 'shelf') {
      where = `On the Shelf — ${esc(shelfReasonText(pl).replace(/^\w/, (c) => c.toLowerCase()))}`;
    } else {
      where = pl.place === 'desk' ? 'On the Desk' : '';
    }
    const places = placeButtonsHtml(current, {
      label: 'Place of this project',
      titles: {
        desk: binned ? 'Out of the Bin, back on the Desk' : 'Back on the Desk, the next move yours',
        shelf: binned ? 'Out of the Bin, onto the Shelf until you take it back'
          : 'Onto the Shelf until you take it back, or its date comes',
        bin: 'Into the Bin: hidden from every list, restorable, then shredded',
      },
    });
    const proposal = !binned && pl.bin_proposal
      ? `<div class="proposal" role="note"><span>${esc(binProposalText(pl.bin_proposal))}</span>`
        + btn('bin', 'Bin it', 'Into the Bin, as proposed', ' danger')
        + btn('keep', 'Keep it', 'Keep the project; the proposal goes') + '</div>'
      : '';
    const note = this._placeNote ? `<span class="place-note" role="alert">${esc(this._placeNote)}</span>` : '';
    return `<div class="placebar${binned ? ' binned' : ''}"><span class="where">${where}</span>${places}${acts}${note}</div>`
      + proposal;
  }

  async _place(action) {
    if (action === 'shred' && !this._shredArmed) {
      this._shredArmed = true;
      this.render();
      return;
    }
    this._shredArmed = false;
    this._placeNote = '';
    let res;
    try {
      res = await fetch('/projects/place', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: this._id, action }),
      });
    } catch (_e) {
      this._placeNote = 'Offline: not changed.';
      this.render();
      return;
    }
    if (!res.ok) {
      let reason = `The server answered ${res.status}.`;
      try { const j = await res.json(); if (j && j.error) reason = j.error; } catch (_e) { /* not JSON */ }
      this._placeNote = `Not changed: ${reason}`;
      this.render();
      return;
    }
    if (action === 'shred') { this._goBack(); return; }
    await this.load();
  }

  _metaHtml(fields) {
    const lead = [];   // full-width callouts: the next action, long values
    const chips = [];  // short scalars
    const lists = [];  // collapsible lists
    const label = (key) => esc(key.replace(/_/g, ' '));
    for (const [key, raw] of fields) {
      if (HIDDEN_FM_KEYS.has(key)) continue;
      const value = Array.isArray(raw) ? raw : (wikiRun(raw) || raw);
      if (Array.isArray(value)) {
        if (!value.length) continue;
        if (value.length <= INLINE_LIST_MAX) {
          chips.push(`<span class="chip"><b>${label(key)}</b> `
            + `${value.map(listItemHtml).join(', ')}</span>`);
          continue;
        }
        const open = this._openLists.has(key) ? ' open' : '';
        lists.push(`<details class="list" data-list="${esc(key)}"${open}>`
          + `<summary><b>${label(key)}</b> <span class="count">${value.length}</span></summary>`
          + `<ul>${value.map((v) => `<li>${listItemHtml(v)}</li>`).join('')}</ul></details>`);
        continue;
      }
      // Noise: an unset flag and the page's own type say nothing here.
      if (value === '' || value === 'false' || (key === 'type' && value === 'project')) continue;
      const shown = /^(current_actor|actor|waiting_on)$/.test(key) ? humanizeRef(value) : value;
      if (LEAD_FM_KEYS.includes(key) || shown.length > LONG_VALUE) {
        const cls = LEAD_FM_KEYS.includes(key) ? 'field next' : 'field';
        lead.push(`<div class="${cls}"><b>${label(key)}</b><span>${renderInline(shown)}</span></div>`);
        continue;
      }
      chips.push(`<span class="chip"><b>${label(key)}</b> ${esc(shown)}</span>`);
    }
    if (!lead.length && !chips.length && !lists.length) return '';
    return `<div class="meta">${lead.join('')}`
      + (chips.length ? `<div class="chips">${chips.join('')}</div>` : '')
      + lists.join('') + `</div>`;
  }

  // The project's conversations: open ones as rows, archived ones folded,
  // starred ones first in each.
  _threadsHtml() {
    const active = starredFirst(this._threads.filter((t) => !t.archived));
    const archived = starredFirst(this._threads.filter((t) => t.archived));
    if (!active.length && !archived.length) return '';
    const row = (t) => {
      const age = fmtAge(t.updated);
      const unread = t.unread ? '<span class="dot" aria-label="Unread"></span>' : '';
      const star = t.starred
        ? '<span class="star-mark" role="img" aria-label="Starred" title="Starred">&#9733;</span>' : '';
      return `<a class="thread-row" href="/conversations.html#conversation-${esc(t.id)}">`
        + `${star}${unread}<span class="t-title">${esc(t.title || 'Conversation')}</span>`
        + (age ? `<span class="t-age">${esc(age)}</span>` : '')
        + `</a>`;
    };
    const key = 'threads:archived';
    const open = this._openLists.has(key) ? ' open' : '';
    const folded = archived.length
      ? `<details class="list" data-list="${key}"${open}>`
        + `<summary><b>Archived</b> <span class="count">${archived.length}</span></summary>`
        + `<div class="thread-rows">${archived.map(row).join('')}</div></details>`
      : '';
    return `<div class="threads"><div class="threads-head">Threads</div>`
      + (active.length ? `<div class="thread-rows">${active.map(row).join('')}</div>` : '')
      + folded + `</div>`;
  }

  _applyHtml() {
    if (this._apply) {
      const a = this._apply;
      if (a.status === 'working') {
        return `<div class="apply working"><span class="spin"></span>`
          + `<span>Ara is applying your change &#8230;</span></div>`;
      }
      return `<div class="apply done"><div class="apply-reply">${renderMarkdown(a.reply)}</div>`
        + `<div class="apply-actions">`
        + `<a href="/conversations.html#conversation-${esc(a.cid)}">Open thread</a>`
        + `<button type="button" data-dismiss aria-label="Dismiss">&times;</button>`
        + `</div></div>`;
    }
    return '';
  }

  _commandBarHtml() {
    const err = this._cmdError ? `<div class="cmd-err">${esc(this._cmdError)}</div>` : '';
    // The voice flow owns the bar while it runs: the recording row while the
    // mic is live, then a status line until the dictation is transcribed (and,
    // on the send path, handed to Ara) — the text field never reappears
    // mid-flow, so the phone keyboard stays down. See conversations.js.
    if (this._recState === 'recording') {
      return `<div class="cmdbar">${err}${recordingRowHtml()}</div>`;
    }
    if (this._voiceJob) {
      const label = this._voiceJob.phase === 'sending' ? 'Sending …'
        : (this._voiceJob.sending ? 'Transcribing & sending …' : 'Transcribing …');
      return `<div class="cmdbar">${err}${statusRowHtml(label)}</div>`;
    }
    const disabled = this._sending ? 'disabled' : '';
    // A textarea, not an input: change requests are often multi-sentence, so
    // the field takes multiple lines and grows with its content (see _wire).
    // Enter breaks the line; Cmd/Ctrl+Enter or the button sends.
    return `<div class="cmdbar">${err}<form class="row" data-cmd-form>`
      + this._micHtml()
      + `<textarea rows="1" data-dictate-own placeholder="Tell Ara what to change &#8230;" `
      + `aria-label="Tell Ara what to change" autocomplete="off" ${disabled}>${esc(this._cmd)}</textarea>`
      + `<button type="submit" title="Send" aria-label="Send" ${disabled}>&#10148;</button>`
      + `</form></div>`;
  }

  _editorHtml() {
    const saving = this._saving ? 'disabled' : '';
    const err = this._editError ? `<div class="cmd-err">${esc(this._editError)}</div>` : '';
    return `<div class="bar">`
      + `<button class="iconbtn" data-cancel title="Cancel" aria-label="Cancel editing">&times;</button>`
      + `<span class="bar-title">Editing</span>`
      + `<button class="save" data-save ${saving}>${this._saving ? 'Saving …' : 'Save'}</button>`
      + `</div>` + err
      + `<div class="dict-field editor-box"><textarea class="editor" spellcheck="false" `
      + `data-dictate-field="${esc(this._editKey())}" ${saving}>${esc(this._draft)}</textarea>`
      + `${dictateButtonHtml(this._editKey(), 'Dictate into the page')}</div>`;
  }

  _wire() {
    const root = this.shadowRoot;
    const on = (sel, fn) => { const el = root.querySelector(sel); if (el) el.addEventListener('click', fn); };
    on('[data-edit]', () => this._startEdit());
    on('[data-minimize]', () => this._minimize());
    on('[data-cancel]', () => this._cancelEdit());
    on('[data-save]', () => this._save());
    on('[data-dismiss]', () => this._dismissApply());
    on('[data-mic]', () => this._startRecording());
    root.querySelectorAll('[data-place]').forEach((el) =>
      el.addEventListener('click', () => this._place(el.getAttribute('data-place'))));
    const placebar = root.querySelector('.placebar');
    if (placebar) {
      bindPlaceButtons(placebar, (p) => this._place({ desk: 'desk', shelf: 'shelve', bin: 'bin' }[p]));
    }
    root.querySelectorAll('details[data-list]').forEach((d) => {
      d.addEventListener('toggle', () => {
        if (d.open) this._openLists.add(d.dataset.list);
        else this._openLists.delete(d.dataset.list);
      });
    });
    on('[data-rec-abort]', () => this._abortRecording());
    on('[data-rec-check]', () => this._finishRecording('review'));
    on('[data-rec-send]', () => this._finishRecording('send'));
    const editor = root.querySelector('.editor');
    if (editor) {
      editor.addEventListener('input', () => { this._draft = editor.value; this._keepEdit(); });
    }
    const form = root.querySelector('[data-cmd-form]');
    if (form) {
      const input = form.querySelector('textarea');
      // Grow with the content (a change request is often more than one line),
      // capped so a long dictation never swallows the page.
      const grow = () => {
        input.style.height = 'auto';
        input.style.height = `${Math.min(input.scrollHeight, Math.round(visibleHeight() * 0.3))}px`;
      };
      this._grow = grow;  // re-run when the visible height changes
      input.addEventListener('input', () => { this._cmd = input.value; this._keepCmd(); grow(); });
      // Cmd/Ctrl+Enter sends, as in the conversation composer; plain Enter
      // breaks the line in this multi-line field.
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          form.requestSubmit();
        }
      });
      grow();
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        this._sendCommand(input.value);
      });
      // The review flow drops the transcript here and opens the keyboard on
      // purpose; nothing else steals focus.
      if (this._focusCmdNext) {
        this._focusCmdNext = false;
        setTimeout(() => {
          if (!input.isConnected) return;
          input.focus();
          const end = input.value.length;
          try { input.setSelectionRange(end, end); } catch (_err) { /* ignore */ }
        }, 0);
      }
    }
  }
}

const CSS = `
  :host { display: flex; flex-direction: column; min-height: 0; flex: 1; }
  * { box-sizing: border-box; }
  button, input, textarea { font: inherit; }
  button:focus-visible, a:focus-visible, input:focus-visible, textarea:focus-visible {
    outline: 2px solid var(--accent, #6ea8fe); outline-offset: 1px; }

  /* Chrome-less on phones, a framed card on wide screens — like the other
     dashboard regions. */
  .card { flex: 1; min-height: 0; display: flex; flex-direction: column; padding: 2px; }
  @media (min-width: 700px) {
    .card { background: var(--card, #151922); border: 1px solid var(--line, rgba(231, 235, 242, .08));
            border-radius: var(--radius, 16px); padding: 14px 16px; }
  }
  .muted { color: var(--muted, #8b93a3); margin: 4px 0; }

  .bar { flex: none; display: flex; align-items: center; gap: 10px; padding: 2px 0 10px;
         border-bottom: 1px solid var(--line, rgba(231, 235, 242, .08)); }
  .bar-title { flex: 1; min-width: 0; font-weight: 650; font-size: 1.05rem;
               overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .iconbtn { flex: none; width: 34px; height: 34px; border-radius: 50%; background: transparent;
             border: 1px solid var(--line, rgba(231, 235, 242, .08)); color: var(--muted, #8b93a3);
             cursor: pointer; font-size: .95rem; display: inline-flex; align-items: center;
             justify-content: center; padding: 0; -webkit-tap-highlight-color: transparent; }
  .iconbtn:hover { border-color: var(--accent, #6ea8fe); color: var(--accent, #6ea8fe); }

  /* The one scrolling region: metadata and notes together. */
  .scroll { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; }

  .meta { display: flex; flex-direction: column; gap: 8px; padding: 12px 0 4px; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .chip { background: var(--card-2, #1c2230); border-radius: 12px; padding: 4px 11px;
          font-size: .78rem; color: var(--fg2, #c3cad6); max-width: 100%;
          overflow-wrap: anywhere; }
  .chip b, .field b, .list summary b { font-weight: 600; color: var(--muted, #8b93a3);
            text-transform: capitalize; margin-right: 4px; }
  .chip a, .field a, .list a { color: var(--accent, #6ea8fe); }
  .field { background: var(--card-2, #1c2230); border-radius: 12px; padding: 7px 12px;
           font-size: .84rem; color: var(--fg2, #c3cad6); overflow-wrap: anywhere; }
  .field b { display: block; font-size: .72rem; margin-bottom: 2px; }
  .field.next { border-left: 3px solid var(--accent, #6ea8fe); color: var(--fg, #e7ebf2); }
  .list { background: var(--card-2, #1c2230); border-radius: 12px; font-size: .78rem;
          color: var(--fg2, #c3cad6); }
  .list summary { cursor: pointer; padding: 5px 11px; list-style: none;
                  -webkit-tap-highlight-color: transparent; }
  .list summary::-webkit-details-marker { display: none; }
  .list summary::after { content: '\\25B8'; margin-left: 6px; color: var(--muted, #8b93a3); }
  .list[open] summary::after { content: '\\25BE'; }
  .count { color: var(--fg2, #c3cad6); }
  .list ul { margin: 0; padding: 0 11px 8px 26px; }
  .list li { padding: 2px 0; overflow-wrap: anywhere; }

  .threads { display: flex; flex-direction: column; gap: 6px; padding: 10px 0 2px; }
  .threads-head { font-size: .72rem; font-weight: 600; color: var(--muted, #8b93a3);
                  text-transform: uppercase; letter-spacing: .04em; }
  .thread-rows { display: flex; flex-direction: column; gap: 4px; }
  .list .thread-rows { padding: 0 6px 6px; }
  .thread-row { display: flex; align-items: center; gap: 8px; padding: 7px 12px;
                border-radius: 12px; background: var(--card-2, #1c2230); text-decoration: none;
                color: var(--fg, #e7ebf2); font-size: .86rem;
                -webkit-tap-highlight-color: transparent; }
  .thread-row:hover { outline: 1px solid var(--accent, #6ea8fe); }
  .t-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .t-age { flex: none; color: var(--muted, #8b93a3); font-size: .72rem; }
  .dot { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--accent, #6ea8fe); }
  .star-mark { flex: none; color: #e3b341; font-size: .9em; line-height: 1; }

  .body { padding: 10px 2px 14px; }

  .foot { flex: none; display: flex; align-items: center; justify-content: space-between;
          gap: 10px; padding: 8px 0; border-top: 1px solid var(--line, rgba(231, 235, 242, .08)); }
  .discuss { flex: none; white-space: nowrap; color: var(--accent, #6ea8fe); text-decoration: none; font-weight: 600;
             font-size: .9rem; }
  .discuss:hover { text-decoration: underline; }
  .path { min-width: 0; color: var(--muted, #8b93a3); font-size: .68rem; overflow: hidden;
          text-overflow: ellipsis; white-space: nowrap; direction: rtl; text-align: left; }

  .apply { flex: none; display: flex; align-items: center; gap: 10px; margin: 8px 0 0;
           padding: 9px 12px; border-radius: 12px; background: var(--card-2, #1c2230);
           border: 1px solid var(--accent, #6ea8fe); font-size: .88rem; }
  .apply.working { color: var(--muted, #8b93a3); font-style: italic; }
  .apply.done { align-items: flex-start; }
  .apply-reply { flex: 1; min-width: 0; }
  .apply-actions { flex: none; display: flex; align-items: center; gap: 8px; }
  .apply-actions a { color: var(--accent, #6ea8fe); font-size: .78rem; }
  .apply-actions button { background: none; border: 0; color: var(--muted, #8b93a3);
                          font-size: 1.1rem; line-height: 1; cursor: pointer; padding: 0 2px; }
  .spin { flex: none; width: 14px; height: 14px; border-radius: 50%;
          border: 2px solid var(--line, rgba(231, 235, 242, .2));
          border-top-color: var(--accent, #6ea8fe); animation: spin 0.9s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }

  .cmdbar { flex: none; margin-top: 8px; padding-top: 10px;
            border-top: 1px solid var(--line, rgba(231, 235, 242, .08)); }
  .cmd-err { color: var(--high, #ff6b6b); font-size: .76rem; margin-bottom: 8px; }
  .row { display: flex; gap: 6px; align-items: flex-end; }
  .row textarea { flex: 1; min-width: 0; min-height: 40px; max-height: 30vh;
                  background: var(--card-2, #1c2230); border: 0; border-radius: 20px;
                  padding: 9px 14px; color: var(--fg, #e7ebf2); font: inherit;
                  line-height: 1.35; resize: none; overflow-y: auto; }
  .row textarea::placeholder { color: var(--muted, #8b93a3); }
  .row button[type="submit"] { flex: none; display: inline-flex; align-items: center;
      justify-content: center; width: 40px; height: 40px; border-radius: 50%;
      background: var(--accent, #6ea8fe); color: #0b0d12; border: 0; font-size: 1.05rem;
      cursor: pointer; padding: 0 0 0 2px; -webkit-tap-highlight-color: transparent; }
  /* Mic button, recording row and status row styles come from the shared
     VOICE_CSS (voice.js), appended to this sheet in render(). */
  button[disabled], input[disabled], textarea[disabled] { opacity: .6; cursor: default; }

  .save { flex: none; background: var(--accent, #6ea8fe); color: #0b0d12; border: 0;
          border-radius: 999px; padding: 7px 18px; font-weight: 650; cursor: pointer; }
  .dict-field.editor-box { flex: 1; display: flex; flex-direction: column; }
  .editor { flex: 1; min-height: 55vh; width: 100%; margin-top: 10px; resize: none;
            background: var(--card-2, #1c2230); color: var(--fg, #e7ebf2); border: 0;
            border-radius: 12px; padding: 12px;
            font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
            font-size: .86rem; line-height: 1.5; }

  /* Desk · Shelf · Bin (issue #505), under the title bar. */
  .placebar, .proposal { flex: none; display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px;
    padding: 6px 0; font-size: .82rem; color: var(--muted, #8b93a3); }
  .placebar .where { flex: 1; min-width: 0; }
  .placebar.binned .where { color: #ffb74d; }
  .proposal { color: #ffb74d; border-bottom: 1px solid var(--line, rgba(231, 235, 242, .08)); }
  .proposal span { flex: 1; min-width: 0; }
  .place { background: none; border: 1px solid var(--line, #334); color: inherit;
    border-radius: 6px; padding: 2px 8px; font: inherit; font-size: .9em; cursor: pointer; }
  .placebar .place { color: var(--fg2, #c3cad6); }
  .place.danger { color: #ff8a80; }
  .place.confirm { background: #b3261e; color: #fff; border-color: #b3261e; }
  .place-note { flex-basis: 100%; color: #ff8a80; }
`;

customElements.define('retinue-project-page', RetinueProjectPage);
