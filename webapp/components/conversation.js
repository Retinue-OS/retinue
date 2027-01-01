// One conversation with Ara, as an element: <retinue-conversation>.
//
// The thread and everything that talks to it are one object — the message
// bubbles (Markdown via the shared renderer, blockquote/code copy buttons,
// click-to-fill chips that land in THIS composer, attachments, the model and
// cost meta), the pending state while Ara answers, the composer with its
// text, file attachments (picked or pasted) and voice dictation, the model
// picker, and the read-aloud player over Ara's replies. Every surface that
// shows a conversation embeds this element: the conversations card for an
// open thread and the new-thread composer, and (next) the chat page's
// companion pane. What a host adds is only where the element sits and what "back"
// means there — so the two surfaces render identically because they are the
// same code, not because one copies the other.
//
// Attributes:
//   conversation-id   an existing thread: it is read, polled, replied to.
//   for-project       no thread yet: a composer whose first message opens one
//   project-title     linked to that project (the project page's "Discuss").
//   back              show a back button; a tap dispatches `retinue-back`.
//                     The dashboard's hosts leave it off: their back button
//                     is the navigation row's (components/nav.js).
//   bar="none"        no top bar (title, model picker, autoplay, archive) —
//                     for a host whose own header carries those.
//   bar="actions"     the bar's actions only — model picker and autoplay, no
//                     title and no archive — for a host that names the thread
//                     itself and whose thread is not the user's to file away
//                     (a messenger chat's companion belongs to its chat).
//                     A child with slot="bar-start" is shown at the bar's
//                     left end (the host's pane name, a help button), and
//                     keeps the bar up before the thread exists; one with
//                     slot="bar-end" at its right end (the chat page's
//                     cross that closes a companion). The bar is
//                     exposed as part="bar" so a host can hide it (the chat
//                     page does, while the phone keyboard is up).
//   stamp="clock"     stamp messages with the clock time instead of an age,
//                     for a host that sits beside a clock-stamped timeline.
//   placeholder       what the composer's box is called, where the host's own
//                     framing names it better than "Reply".
//   no-autofocus      do not take focus when connected (on a touch device it
//                     never does: the keyboard would cover the
//                     conversation). The default suits a
//                     host that mounts the element BECAUSE the user just asked
//                     for this conversation (the card opening a thread), where
//                     the composer is what they came for. A host that keeps it
//                     mounted whether or not it is on screen must set this:
//                     taking focus scrolls the element into view, which on the
//                     chat page's phone strip is a tab switch nobody asked for.
//   shelf-key         the shelf item this conversation feeds (shelf-store.js,
//                     issue #282): thread:<id> for a thread, chat:<id> for a
//                     chat's companion. The element then reports what it
//                     reads (Ara working, her newest message) and when her
//                     newest message has actually been on screen, takes a
//                     restore handed over by the shelf, and marks the key as
//                     the page being shown.
//   shelf-leave       leaving this thread while Ara's turn is running puts it
//                     on the shelf by itself (thread keys only — a chat page
//                     does that for its own chat).
//   about             a button in the bar that asks the host (event
//                     `retinue-about`) to show or hide a side panel of
//                     conversations about this one (issue #505);
//                     `about-open` marks it pressed while that shows.
//   minimize          a minimize button in the bar: the thread goes on the
//                     shelf where it is, and the host gets `retinue-back`.
//   continuous        open in continuous conversation (components/continuous.js):
//                     a thread is put in the mode, a composer starts in it.
//   listen            with `continuous`: the mic opens as soon as there is
//                     nothing to wait for (Ara's answer read, if she is
//                     answering) — what a wake in the shell opens. Without
//                     it the conversation offers "Start talking", as a mic
//                     needs a gesture or the shell behind it.
//   create-url        no thread yet, and the HOST owns creating it: the first
//                     turn POSTs here (no body) for a {id}, then goes in as an
//                     ordinary reply to that thread. For a thread that belongs
//                     to something else and is minted by its own endpoint —
//                     POST /chats/<id>/companion. Without it a first message
//                     opens the thread itself (POST /conversations).
//
// Methods a host may call:
//   fill(text)        put text in the composer for the user to read, edit and
//                     send — the same contract as a chip's prefill.
//   ask(text)         send a turn as though the user had typed it and pressed
//                     Send, for a host whose own control IS the send press.
//   listen()          put this conversation in continuous mode and open the
//                     mic: now, or — while Ara is still answering — once her
//                     answer is in and has been read. A wake arriving while
//                     the conversation is already on screen; on a hidden
//                     page it waits for the page to come back (60 s).
//
// Events (all bubble and cross the shadow boundary):
//   retinue-back      the back button.
//   retinue-created   the first message opened a thread: {id, conversation}.
//                     The element goes on as that thread; the host adjusts its
//                     own state (an address bar entry, say).
//   retinue-sent      a message went out: {id, conversation}.
//   retinue-archived  the thread moved between Desk, Shelf and Bin: {id, archived, binned}.
//   retinue-starred   the thread was starred or unstarred: {id, starred}.
//   retinue-thread    the thread was (re)read: {id, conversation}.
//   retinue-open      the read-aloud bar asks for another thread: {id} — it
//                     follows the user out of a thread and offers a way back.
//
// State that must outlive one element instance lives at module level, keyed
// by conversation id (or the composer key): drafts and picked files — a user
// who leaves a thread and comes back finds their text — dictation jobs in
// flight, which land their transcript in that draft (and send it, on the
// send path) whether or not the thread is still on screen, and the read-aloud
// reader, which keeps speaking when its thread is left and shows its bar
// (<retinue-read-aloud>, defined here too) wherever a host places one.
//
// What must outlive the page as well — leaving it is never held back — is
// kept on the device: every draft, as it changes (drafts.js, under
// `conv:<key>`), so the text is in the box when the user comes back to the
// thread, even after a reload; and every dictation, which the service worker
// transcribes (dictation.js) and whose text lands in that draft whether or
// not this page is still open. A recording still running when the page goes
// is handed to the worker with what it holds so far; a dictation left by an
// earlier page is picked up when its thread is shown again. A send on the
// wire as the page goes is kept in the draft, marked, and settled when the
// thread is next shown: dropped from the box if the thread holds it by then,
// left in it with a note if not.
//
// The gateway's conversation API this element speaks:
//   GET  /conversations/<id>            the thread with its messages
//   POST /conversations                 open a thread ({message, project?,
//                                       project_title?, model?, attachments?})
//   POST /conversations/<id>/messages   reply ({message, attachments?})
//   POST /conversations/<id>/read       clear the unread badge
//   POST /conversations/<id>/model      pin the thread's model
//   POST /conversations/<id>/archive|unarchive
//   POST /conversations/transcribe      dictation audio → {text, lang}
//   GET  /conversation-models           the offered models (once per page)

import { esc, fmtAge, framesWholePdf, isInlineSafeType, softKeyboard, visibleHeight } from './base.js';
import { renderMarkdown, MD_CSS, callOf, calledBefore, copyableMarkdown } from './markdown.js';
import { canRecord, micErrorText, recordingRowHtml, statusRowHtml, Waveform, VOICE_CSS } from './voice.js';
import { pastedFiles, pastedText } from './clipboard.js';
import { Reader, speechAvailable } from './speech.js';
import { openAttentionSheet } from './attention-sheet.js';
import { shelf, goLive, takeRestore, threadFacts } from './shelf-store.js';
import { placeButtonsHtml, bindPlaceButtons, placeOfFlags, PLACE_CSS } from './place-buttons.js';
import { offerMoveUndo } from './move-undo.js';
import {
  isContinuous, setContinuous, touchContinuous, forgetContinuous, voiceTimeouts, Vad, VAD_DEFAULTS, LevelMeter,
  modeEntries, endedByAra, noteAraOff,
  chime, primeAudio, cue, takeCue, keepThrough,
} from './continuous.js';
import {
  setVoiceActive, canPlaceCall, placeCall, onCall,
  hasKeyboard, keyboardOpen, onKeyboard, hasShellSettingsPage, openShellSettings,
  requestMessageHealthSync,
} from './shell.js';
import * as kbd from './shell-keyboard.js';
import { loadDraft, saveDraft, loadFiles, saveFiles } from './drafts.js';
import { transcribe, handOff, adopt } from './dictation.js';

// Where an approval link was tapped (_noteSendsReturn); read by the gateway's
// /sends pages, which share this tab's sessionStorage.
const SENDS_RETURN_KEY = 'retinue.sends.return';

const LIST_URL = '/conversations';
const POLL_MS = 4000;
// How long a mic the loop wanted while the page was hidden (a wake in the
// background, an answer read in a pocket) waits for the page to come back.
const CONT_PENDING_MS = 60 * 1000;
// An engaged loop with nothing going on — no mic, no take on its way, no
// answer awaited or being read — for this long has stopped without saying
// so (a thread that never loads, the network gone): it lets the shell's
// voice flag go (see _contWatch). Looked at every CONT_WATCH_MS.
const CONT_IDLE_MS = 90 * 1000;
const CONT_WATCH_MS = 5 * 1000;
// A take that cancelled a call tells Ara so (`cancelled_call`) only while
// the conversation it answered can still be going on: one sent later than
// this after its transcript came (after it was recorded, where the worker
// restarted it) — a page that died before sending it, its
// take adopted by a page opened since — goes out as words alone, or Ara
// could place a call nobody is waiting for, with the mic shut. The worker
// keeps the same window for the sends it makes (sw.js, DICT_CALL_FRESH_MS).
const CALL_FRESH_MS = CONT_IDLE_MS;
// A call the loop places ([[call: …]] in the answer, see _contCall) waits
// this long after the answer was read, on screen with a Cancel button and,
// unless the directive says otherwise, the mic open: speech cancels it.
const CALL_DELAY_MS = 5000;
// How long the call waits for that mic to close again before it dials.
const CALL_MIC_RELEASE_MS = 2000;
// How long the loop holds the shell's voice flag for the shell's answer to a
// call it was handed — the shell places calls only while the flag is up.
const CALL_ANSWER_MS = 10 * 1000;
// While Ara is answering the reply is what the user is waiting for.
const PENDING_POLL_MS = 1500;
const PENDING_WARN_SECONDS = 2 * 60;
const PENDING_STALE_SECONDS = 10 * 60;
const TEXTAREA_MAX_HEIGHT_RATIO = 0.35;
// A frame this short (the keyboard is up, or a landscape phone) drops the
// empty state's decoration so the hint and the model picker still fit. The
// stylesheet's max-height query says the same; it cannot see a keyboard that
// shrinks only the visual viewport (iOS), so the element decides too.
const SHORT_FRAME = 520;
// Keep the client cap in step with the gateway's CONVERSATION_MAX_ATTACHMENT_BYTES
// (default 25 MiB) so oversized files are rejected before a doomed upload.
const MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024;
// How long a request of this element may go unanswered (see within). The
// gateway stores a turn and answers at once — the reply itself comes by
// polling — so silence this long means the request is lost: a phone that
// changed networks under it, a WebView that froze it. fetch() has no deadline
// of its own, and a send that never settled kept its composer locked for good.
// Attachments get time on top for the upload, at a slow uplink's pace, so a
// large file is never cut off while it is still going up.
const REQUEST_TIMEOUT_MS = 30 * 1000;
const UPLOAD_BYTES_PER_SECOND = 64 * 1024;
// A turn this small goes out as a keepalive request, which the browser
// finishes even when the page is left while it is on the wire (the platform
// caps keepalive bodies at 64 KiB, shared by all of a page's requests in
// flight). One with attachments is larger and is cut off by a navigation;
// the draft keeps it until it is known whether it went (settleLeftSend).
const KEEPALIVE_BYTES = 32 * 1024;
// The recorder hands over its audio in slices this long, so a page left with
// the mic live has all but the last fraction of a second to hand the worker.
const REC_SLICE_MS = 250;
// How long a turn left on the wire by an earlier page is given to arrive
// before the thread is read for it a second time (settleLeftSend), and how
// far a stored timestamp may trail the server's clock when such a turn is
// looked for by when it was sent.
const LEFT_SEND_RECHECK_MS = 2500;
const CLOCK_SKEW_MS = 60 * 1000;
// Where the read-aloud player remembers how far it got (see savePosition):
// leaving the page kills the browser's speech, and this is what lets the
// thread offer to carry on from that passage instead of from the top.
const POSITION_KEY = 'retinue-voice-position';
const POSITION_TTL_MS = 7 * 24 * 60 * 60 * 1000;
const AUTOPLAY_KEY = 'retinue-voice-autoplay';
// Where a file row's view link goes (see _attachmentsHtml): the dashboard's
// file viewer around the attachment (viewer.html, components/viewer-page.js),
// so the way back to the thread stays on screen. A PDF goes there only where a
// frame shows all of it (framesWholePdf, base.js); elsewhere the bare
// `?inline=1` file is the better view, and the way back is the platform's own:
// the Android shell opens it in the phone's viewer app, an Android browser in
// its own viewer or as a download, iOS in WebKit's full PDF view.
function viewerHref(url, name, type) {
  const bare = `${url}?inline=1`;
  if (type === 'application/pdf' &&
      ((typeof window !== 'undefined' && window.RetinueShell) || !framesWholePdf())) return bare;
  const q = new URLSearchParams({ src: url, name, type });
  return `/viewer.html?${q}`;
}
// The inline preview of an image attachment: at most this wide, and never
// taller than the second bound (the width shrinks to keep the true ratio).
const IMG_PREVIEW_MAX_W = 360;
const IMG_PREVIEW_MAX_H = 420;
// The draft key of a composer that has no thread yet: one per context, so a
// plain composer, each project's composer and each host-minted composer (a
// chat's companion, keyed by its `create-url`) keep their own text, files,
// model choice and dictation — the text typed towards a plain new thread
// follows the user to the next plain composer, and a dictation for one
// project or one chat can never send or clear what was typed towards
// another. Drafts are kept on the device under these keys, so two surfaces
// that share one would share one box across pages.
const NEW_KEY = 'new';
function newKey(seed, createUrl) {
  if (seed && seed.project) return `${NEW_KEY}:${seed.project}`;
  if (createUrl) return `${NEW_KEY}:@${createUrl}`;
  return NEW_KEY;
}
function isNewKey(key) {
  return key === NEW_KEY || String(key).startsWith(`${NEW_KEY}:`);
}

// ── Module state: what outlives one element instance ─────────────────────────
// Drafts and picked files per conversation (or composer key): {text, files},
// and for a composer the model picked for the thread about to open — all of
// what a composer holds before a send, so leaving and returning finds it.
const DRAFTS = new Map();
// Dictation jobs in flight per key: {sending, phase}. A job owns that
// conversation's input row until it completes — every other conversation
// keeps its normal row, so text and voice stay usable there meanwhile.
const VOICE_JOBS = new Map();
// Dictations an earlier page left under a key, still being transcribed by the
// service worker (see adoptDictations): how many. They own the input row as
// a job of this page's does.
const ADOPTED = new Map();
const ADOPTING = new Set();
// Transcription errors per key, surfaced by that conversation's composer —
// a background job's failure must not pop up in whatever is open. A turn left
// on the wire by an earlier page and not found in its thread says so here too.
const VOICE_ERRORS = new Map();
// Picked files still being read (see _addFiles): unsent input that no draft
// holds yet, so hasUnsentInput counts them.
let FILE_READS = 0;
// Sends in flight per key: the snapshot that went out ({text, files}).
// Module state like the drafts: a composer torn down and re-created while
// its message is on the wire (the user left and came back) renders as
// sending too, so no second copy can go out, and the outcome lands in
// whichever element is live when it comes.
const SENDS = new Map();
// Model pins in flight per thread: a promise chain, so rapid re-selections
// are stored in order, and a send waits for the pins queued before it (see
// _send) — the gateway serves requests concurrently, so a turn posted right
// after a pick could otherwise start on the model the picker no longer
// shows. Each entry resolves to whether the gateway stored that pin.
const MODEL_PINS = new Map();
// How many pins a thread has had: a read started before the latest pin
// carries a model older than the picker's, and keeps its hands off it.
const PIN_GEN = new Map();
function pinGen(id) { return PIN_GEN.get(id) || 0; }
// Threads whose latest pin the gateway refused: the picker may still show
// that choice, so a send waits until a pin is stored or a read has put the
// server's model back into the picker (see _load).
const FAILED_PINS = new Set();
// Archives in flight, by key — like sends, so any element showing the
// thread is locked meanwhile and no other element ever is.
const ARCHIVES = new Set();
function pinModel(id, model) {
  PIN_GEN.set(id, pinGen(id) + 1);
  const prev = MODEL_PINS.get(id) || Promise.resolve(true);
  const run = prev.then(async () => {
    try {
      // Bounded: a send waits for this pin (settledPins), so a pin that
      // never answered would hold that send — and the composer — forever.
      return await within(REQUEST_TIMEOUT_MS, async (signal) => {
        const res = await fetch(`/conversations/${encodeURIComponent(id)}/model`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ model }), signal,
        });
        return res.ok;
      });
    } catch (_err) {
      return false;
    }
  });
  MODEL_PINS.set(id, run);
  run.then((ok) => {
    if (MODEL_PINS.get(id) !== run) return;
    MODEL_PINS.delete(id);
    if (ok) FAILED_PINS.delete(id); else FAILED_PINS.add(id);
  });
  return run;
}
// Resolves once no pin for the thread is queued or in flight — one started
// while waiting is waited for too — to how the last one went (true when
// there was none, or the last one was stored, or a read has since put the
// server's model back).
async function settledPins(id) {
  let ok = !FAILED_PINS.has(id);
  for (;;) {
    const p = MODEL_PINS.get(id);
    if (!p) return ok;
    ok = await p;
    if (MODEL_PINS.get(id) === p) return ok;
  }
}
// The connected element per key, so a job that outlived its element can
// still refresh the thread if the user is back on it.
const LIVE = new Map();
// Autoplay bookkeeping per thread: replies already voiced or seen, and
// whether the thread's history has been marked so only new replies speak.
const SPOKEN = new Map();
const AUTO_READY = new Map();
// The read-aloud bars on the page (see RetinueReadAloud).
const BARS = new Set();
// The offered model list, fetched once per page; '' means the gateway default.
let MODELS = [];
let modelsPromise = null;
let autoplay = false;
try { autoplay = localStorage.getItem(AUTOPLAY_KEY) === '1'; } catch (_e) { /* ignore */ }

// The read-aloud player: one engine, one message at a time, cut into
// passages (speech.js). It is deliberately not per element — speech is one
// thing per page, and a reading goes on after its thread is left.
const READER = new Reader();
let PLAYING = null;     // {conv, ts, who, title} of the loaded message
// The reply the continuous loop is reading ({conv, ts}): when that reading
// ends, its thread opens the mic. A reading the user started by hand is not
// the loop's, and its end opens nothing.
let CONT_READ = null;
// The call in the answer the loop is reading ({conv, ts, number, name}): where
// the end of that reading would open the mic, the thread places it instead.
let CONT_CALL = null;
// Calls speech cancelled, per thread ({number, name}): the take that did it
// goes out in any case, telling Ara (`cancelled_call` on the send) so she can
// place the call again when what was said shows no wish to stop it — noise,
// a word to someone else, a "yes". Its transcript empty, the call goes ahead
// at once (_contResumeCall). Gone once that take is sent, dropped or kept.
const CANCELLED_CALLS = new Map();
let SCRUBBING = false;  // the user is dragging a bar's position slider
// The Android shell's voice flag (shell.js, setVoiceActive): "a voice
// conversation is engaged — keep the screen on, pause the wake phrase". It is
// asserted while any element holds the mic (from before the mic is asked for:
// the shell's wake detector must let go of it first) and while any thread's
// continuous loop is engaged — from a take sent until the loop stops. Covering
// only the open-mic spans let the screen time out while Ara was answering,
// and the loop died with it. One flag for the page, so it moves only when the
// last holder lets go.
const MIC_HOLDS = new Set();
const ENGAGED = new Set();
let shellVoice = false;
function syncShellVoice() {
  const on = MIC_HOLDS.size > 0 || ENGAGED.size > 0;
  if (on === shellVoice) return;
  shellVoice = on;
  setVoiceActive(on);
}
READER.onprogress = (ev) => onReaderProgress(ev);
// A backgrounded engine may drop the utterance it was speaking without a
// word; on return the reader checks and picks the passage up again.
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') READER.resync();
});

// True while a page reload would lose typed-but-unsent input in any
// conversation, a dictation still being transcribed or sent for one, or a
// picked file still being read — components/update.js consults this before
// auto-reloading. Nothing is lost by leaving any more (drafts are kept on the
// device, dictations finished by the service worker), but a reload under a
// user who is writing would still be one they did not ask for.
export function hasUnsentInput() {
  if (VOICE_JOBS.size || ADOPTED.size || FILE_READS) return true;
  for (const d of DRAFTS.values()) {
    if ((d.text && d.text.trim()) || (d.files && d.files.length)) return true;
  }
  return false;
}

// The thread `id` was deleted: what this device keeps for it goes too — its
// draft (which would otherwise count as unsent input for good, holding back
// every shell update) and its continuous-mode entry.
export function forgetThread(id) {
  const key = String(id);
  DRAFTS.delete(key);
  saveDraft(storeKey(key), null);
  saveFiles(storeKey(key), []);
  forgetContinuous(key);
}

// Leaving the page: every draft is written as it stands (they are written as
// they change, too — this is for the turns on the wire, which are marked so
// the next page can settle them), and every element recording hands its
// audio on.
addEventListener('pagehide', () => {
  for (const key of DRAFTS.keys()) keepDraft(key);
  for (const el of MIC_HOLDS) el._handOffRecording();
});
// Back from the back-forward cache: while this page was frozen another page
// may have written these drafts on the device (a dictation of this page's
// taken there, the words sent from there) — what it holds in memory is the
// older copy, and must not be written back over the newer one.
addEventListener('pageshow', (e) => {
  if (e && e.persisted) for (const key of DRAFTS.keys()) refreshDraft(key);
});

// The offered model list, fetched once and shared. A failure (or a
// single-model list) simply leaves every picker hidden.
export function loadModels() {
  if (!modelsPromise) {
    modelsPromise = (async () => {
      try {
        const res = await fetch('/conversation-models', { cache: 'no-store' });
        if (!res.ok) return MODELS;
        const data = await res.json();
        if (Array.isArray(data.models)) MODELS = data.models;
      } catch (_err) { /* picker stays hidden */ }
      return MODELS;
    })();
  }
  return modelsPromise;
}

// The draft under `key`, read back from the device the first time this page
// asks for it: the text and the model choice at once, the attachments as
// soon as they are read, and a turn an earlier page left on the wire settled
// against its thread (settleLeftSend).
function draftOf(key) {
  let d = DRAFTS.get(key);
  if (!d) {
    const kept = loadDraft(storeKey(key)) || {};
    d = { text: String(kept.text || ''), files: [], model: String(kept.model || '') };
    DRAFTS.set(key, d);
    d.filesReady = restoreFiles(key, d);
    if (kept.sending && kept.sending.text) settleLeftSend(key, d, kept.sending);
  }
  return d;
}

// The draft under `key` as the device holds it now, into this page's copy:
// another page wrote it meanwhile (see pageshow above, and 'elsewhere' in
// dictation.js). Only the text: files are not written by a dictation.
function refreshDraft(key) {
  const d = DRAFTS.get(key);
  if (!d) return;
  const kept = loadDraft(storeKey(key));
  const text = kept ? String(kept.text || '') : '';
  if (text === d.text) return;
  d.text = text;
  const el = LIVE.get(key);
  if (el && el.isConnected) el.render();
}

function storeKey(key) { return `conv:${key}`; }

// The thread is context for the transcript's cleanup pass: it is what tells
// the model which names and topics a dictation is likely to be about. A
// composer key is not a thread — only a real thread id is sent.
function transcribeUrl(key) {
  return `/conversations/transcribe${!isNewKey(key) ? `?thread=${encodeURIComponent(key)}` : ''}`;
}

// The key draft `d` lives under now (it moves to a thread's id once its first
// message opened one, see threadOpened).
function keyOf(d) {
  for (const [key, draft] of DRAFTS) if (draft === d) return key;
  return null;
}

// Write the draft under `key` to the device as it stands; nothing to keep
// removes it. A turn on the wire goes with it, marked — its words are still
// in the draft (they leave it once the send is answered), and the page that
// comes next settles whether they went.
function keepDraft(key) {
  const d = DRAFTS.get(key);
  if (!d) return;
  const out = SENDS.get(key) || (VOICE_JOBS.get(key) && VOICE_JOBS.get(key).out) || null;
  // A turn an earlier page left that could not be settled yet (settleLeftSend)
  // keeps its mark while its words are still in the box.
  const left = d.leftSend && d.text.startsWith(String(d.leftSend.text || '').replace(/\s*$/, '')) ? d.leftSend : null;
  const sending = out && out.posted && out.fromDraft
    ? { text: out.text, files: out.files.map((f) => f.name), target: out.target || '',
        before: Number.isFinite(out.before) ? out.before : -1, keepalive: !!out.keepalive,
        at: out.at || '', project: out.project || '' }
    : left;
  const has = (d.text && d.text.trim()) || d.model || sending;
  saveDraft(storeKey(key), has ? { text: d.text, model: d.model, sending } : null);
}

function keepFiles(key) {
  const d = DRAFTS.get(key);
  if (d) saveFiles(storeKey(key), d.files);
}

// The attachments kept for this draft, put back in front of anything picked
// since the page opened.
function restoreFiles(key, d) {
  return loadFiles(storeKey(key)).then((files) => {
    if (!files.length) return;
    const have = new Set(d.files);
    d.files = files.filter((f) => f && !have.has(f)).concat(d.files);
    const k = keyOf(d);
    if (k !== null) keepFiles(k);
    const el = liveShowing(d);
    if (el) el.render();
  });
}

// A turn an earlier page sent from this draft and left before it was
// answered. Its words stayed in the draft; whether they went is read off the
// thread while the composer stays locked, as for any send on the wire: the
// thread holds the words more often than before the send, or — when that
// count could not be taken at send time (offline then) — holds them in a
// turn from the moment of the send on. A keepalive request may still be on
// its way when the next page reads, so one not found yet is looked for once
// more a moment later. A first message has no thread to read: the thread it
// opened, if it did, is looked for among those the user opened from the
// moment of the send on. That the request went out as a keepalive one is
// never taken for delivery: the browser finishes those, but not offline.
// Not found, the words stay in the box with a note; not knowable (the
// server unreachable now), with a note that says so — and the mark stays,
// so the next visit looks again.
async function settleLeftSend(key, d, s) {
  const text = String(s.text || '');
  const lock = { text, files: [], fromDraft: true, posted: false };
  SENDS.set(key, lock);
  let went = null;
  try {
    // The kept attachments must be in hand before the sent ones can be told
    // apart from them below.
    await d.filesReady;
    if (s.target) {
      for (let tries = s.keepalive ? 2 : 1; tries > 0 && !went; tries -= 1) {
        if (went === false) await new Promise((r) => setTimeout(r, LEFT_SEND_RECHECK_MS));
        const t = await readThread(s.target);
        if (t) went = s.before >= 0 ? sameTurns(t, text) > s.before : hasTurnSince(t, text, s.at);
      }
    } else {
      went = await openedThreadSince(text, s.at, s.project);
    }
  } finally {
    if (SENDS.get(key) === lock) SENDS.delete(key);
  }
  const k = keyOf(d) || key;
  d.leftSend = went === null ? s : null;
  if (went) {
    const names = Array.isArray(s.files) ? s.files : [];
    clearSent(d, text, d.files.filter((f) => names.includes(f.name)));
  } else {
    VOICE_ERRORS.set(k, went === false
      ? "The page was left before this message went out. It is still in the box."
      : "The page was left while this message was being sent. It is still in the box — "
        + 'if it turns up in the thread, there is no need to send it again.');
  }
  keepDraft(k);
  const el = LIVE.get(k);
  if (el) el.render();
}

// Whether thread document `t` holds a turn of the user's with exactly `text`
// (trimmed, as the gateway stores it) from `at` on, less the clock skew; with
// no usable `at`, whether it holds one at all.
function hasTurnSince(t, text, at) {
  const want = String(text || '').trim();
  const since = Date.parse(at || '') - CLOCK_SKEW_MS;
  return ((t && t.messages) || []).some((m) => m.role === 'user' && String(m.text || '').trim() === want &&
    (!Number.isFinite(since) || Date.parse(m.ts || '') >= since));
}

// A first message sent from a composer: did it open a thread? The threads the
// user opened from `at` on (less the skew) for the same project are read and
// looked through for the turn. True/false when the list could be read, null
// when it could not — or when there is no time to go by.
async function openedThreadSince(text, at, project) {
  const since = Date.parse(at || '') - CLOCK_SKEW_MS;
  if (!Number.isFinite(since)) return null;
  let list = null;
  try {
    list = await within(REQUEST_TIMEOUT_MS, async (signal) => {
      const res = await fetch(LIST_URL, { cache: 'no-store', signal });
      return res.ok ? res.json() : null;
    });
  } catch (_e) { return null; }
  if (!list || !Array.isArray(list.conversations)) return null;
  const opened = list.conversations.filter((c) => c && c.id && (c.initiator || 'user') === 'user' &&
    String(c.project || '') === String(project || '') && Date.parse(c.created || '') >= since);
  for (const c of opened) {
    const t = await readThread(c.id);
    if (t && hasTurnSince(t, text, at)) return true;
  }
  return false;
}

// A chip's prefill or a dictation APPENDS to what is there: it augments the
// draft, it never wipes work in progress.
function appendToDraft(key, text) {
  const d = draftOf(key);
  d.text = d.text ? `${d.text.replace(/\s*$/, '')} ${text}` : text;
  keepDraft(key);
}
// The composer under `key` just opened thread `id`: its model choice is
// spent on that thread, and its draft object goes on as the thread's — a
// file read that finishes after the send (see _addFiles) holds that object,
// and the attachment belongs to the thread now, not to the composer opened
// next. Whether an element adopted the thread makes no difference here.
function threadOpened(key, id) {
  const d = DRAFTS.get(key);
  if (!d) return;
  d.model = '';
  DRAFTS.delete(key);
  DRAFTS.set(String(id), d);
  saveDraft(storeKey(key), null);
  saveFiles(storeKey(key), []);
  keepDraft(String(id));
  keepFiles(String(id));
}
// What went out is cleared from draft `d`, and only that: the draft may have
// grown while the message was on the wire — a chip clicked in the thread, a
// dictation or a file read finished in the background — and what it grew by
// stays.
function clearSent(d, text, files) {
  const base = text.replace(/\s*$/, '');
  d.text = d.text.startsWith(base) ? d.text.slice(base.length).trimStart() : d.text;
  const left = d.files.filter((f) => !files.includes(f));
  const filesChanged = left.length !== d.files.length;
  d.files = left;
  const key = keyOf(d);
  if (key === null) return;
  keepDraft(key);
  if (filesChanged) keepFiles(key);
}

// Dictations an earlier page left under `key` are this page's once the
// conversation is shown: the worker hands them over (dictation.js), each one
// owns the input row as a job of this page's would. One the user sent into
// this thread (➤, or a take of the continuous loop ending on a pause) the
// worker has sent by now (sw.js, "Sent dictations"): it is in the thread,
// which is read again. Any other — kept for review (✓, leaving with the mic
// live), or a send that failed or may have failed — goes into the draft for
// review, a failed send with a note saying so.
function adoptDictations(key) {
  if (ADOPTING.has(key)) return;
  ADOPTING.add(key);
  adopt(storeKey(key), (job) => {
    ADOPTED.set(key, (ADOPTED.get(key) || 0) + 1);
    const el = LIVE.get(key);
    if (el) el.render();
    job.then(async ({ text, sent, unsent, send, at, textAt, call }) => {
      if (sent) { VOICE_ERRORS.delete(key); refreshSent(key); return; }
      // A sent dictation whose page went after the transcript was in but
      // before that page could send it: the send is this page's. Unless the
      // thread holds it already — that page may have got it out just before
      // it went — so a message is never sent twice.
      if (send && text && !unsent) {
        const el = LIVE.get(key);
        const t = el && !isNewKey(key) ? await readThread(key) : null;
        if (t && hasTurnSince(t, text, new Date(at || Date.now()).toISOString())) { refreshSent(key); return; }
        if (t && el.isConnected) {
          VOICE_ERRORS.delete(key);
          // A take that cancelled a call tells Ara so from here too, while
          // it is fresh (CALL_FRESH_MS) — counted from its transcript, as
          // the worker counts it, or from its recording where the worker
          // restarted it. Its own call, handed to this send alone:
          // CANCELLED_CALLS[key] belongs to a take of this page's, which may
          // be on its way right now and is left untouched.
          const fresh = call && Date.now() - (textAt || at || 0) < CALL_FRESH_MS;
          await el._send(text, { fromDraft: false, call: fresh ? { number: call.number, name: call.name } : null });
          return;
        }
      }
      if (text) {
        appendToDraft(key, text);
        if (unsent) VOICE_ERRORS.set(key, unsentNote(unsent));
        else VOICE_ERRORS.delete(key);
      } else VOICE_ERRORS.set(key, 'No speech was detected in the recording.');
    }, (err) => {
      if (err && err.message === 'elsewhere') refreshDraft(key);
      else VOICE_ERRORS.set(key, "Couldn't transcribe the recording. Please try again.");
    }).finally(() => {
      const n = (ADOPTED.get(key) || 1) - 1;
      if (n > 0) ADOPTED.set(key, n); else ADOPTED.delete(key);
      const now = LIVE.get(key);
      if (now) now.render();
    });
  }, { outcome: true });
}

// Why a dictation the worker was to send is in the box after all.
function unsentNote(why) {
  return why === 'maybe'
    ? 'This dictation was being sent when the page was left. It is in the box — '
      + "if it turns up in the thread, there is no need to send it again."
    : "This dictation couldn't be sent. It is in the box — send it again.";
}

// The worker sent a dictation into thread `key`: the thread on screen, if it
// is, shows it (and Ara's answer as it comes) without waiting for the poll.
function refreshSent(key) {
  const el = LIVE.get(key);
  if (!el || !el.isConnected) return;
  el._load().then(() => {
    if (!el.isConnected) return;
    el._partialUpdate();
    el._schedulePoll();
  }, () => {});
}

// The messages URL a sent dictation recorded under `key` goes to should its
// page be gone by the time the transcript is in: a thread's only — a first
// message has no thread yet to go to, and waits in its composer's draft.
function sendUrlFor(key) {
  return isNewKey(key) ? '' : `/conversations/${encodeURIComponent(key)}/messages`;
}
// The connected element whose composer shows draft `d`, if any: the one
// under the key the draft lives under by now — it may have moved to a
// thread's key since it was picked up (threadOpened).
function liveShowing(d) {
  for (const [key, draft] of DRAFTS) {
    if (draft === d) return LIVE.get(key) || null;
  }
  return null;
}

function fmtSize(n) {
  if (!Number.isFinite(n) || n <= 0) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

// Cost with enough precision to stay meaningful for cheap turns: sub-cent
// values get more decimals so they don't collapse to "~$0.00".
function fmtCost(v) {
  const c = Math.abs(v);
  if (c === 0) return '0';
  if (c < 0.01) return c.toFixed(4);
  if (c < 1) return c.toFixed(3);
  return c.toFixed(2);
}

function fmtClock(iso) {
  const t = new Date(iso);
  return Number.isNaN(t.getTime()) ? ''
    : t.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

// Strip Markdown so the synthesizer reads clean prose: no code fences,
// backticks, emphasis marks, quote markers, list bullets or table rules;
// links and chips read as their labels, a call as its name (or number), a raw
// URL as its host. A call's no-voice-cancel written in the name's place is
// its flag, not a name (markdown.js), so the number is read instead.
function plainForSpeech(text) {
  return String(text == null ? '' : text)
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[\[chip:\s*([^|\]]+?)\s*(?:\|[^\]]*)?\]\]/gi, '$1')
    .replace(/\[\[call:\s*([^|\]]*?)\s*(?:\|\s*([^|\]]*?)\s*)?(?:\|[^\]]*)?\]\]/gi, (_m, num, name) => (name && !/^no-voice-cancel$/i.test(name) ? name : num))
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\((?:[^)]+)\)/g, '$1')
    .replace(/\bhttps?:\/\/([^\s/)]+)[^\s)]*/g, '$1')
    .replace(/^\s*>\s?/gm, '')
    .replace(/^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/gm, ' ')
    .replace(/^\s*[-*_]{3,}\s*$/gm, ' ')
    .replace(/^\s*[-+*•]\s+/gm, ' ')
    .replace(/\|/g, ', ')
    .replace(/[*_#]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

// Whether an answer holds anything besides chips — a cheap test for showing
// its Copy link; what the link copies is copyableMarkdown's, on the tap.
function hasCopyableText(text) {
  return String(text || '').replace(/\[\[chip:[^\]]*(?:\][^\]]+)*\]\]/gi, '').trim() !== '';
}

async function copyToClipboard(btn, root, given) {
  const text = given != null ? given : (btn.getAttribute('data-copy') || '');
  let ok = true;
  try {
    await navigator.clipboard.writeText(text);
  } catch (_err) {
    // Fallback for contexts without the async clipboard API (older WebViews).
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      (root || document.body).appendChild(ta);
      ta.focus();
      ta.select();
      document.execCommand('copy');
      ta.remove();
    } catch (_e) {
      ok = false;
    }
  }
  const prev = btn.dataset.label || btn.textContent;
  btn.dataset.label = prev;
  btn.textContent = ok ? 'Copied ✓' : 'Error';
  btn.classList.toggle('done', ok);
  setTimeout(() => {
    if (!btn.isConnected) return;
    btn.textContent = btn.dataset.label || 'Copy';
    btn.classList.remove('done');
  }, 1500);
}

// ── The read-aloud reader's bookkeeping ──────────────────────────────────────

function playingInfo(conv, m) {
  const who = m.agent || (m.role === 'agent' ? 'Retinue' : 'Ara');
  return { conv: conv.id, ts: m.ts, who, title: conv.title || '' };
}

// Is `m` (of the thread with id `convId`) the message in the player?
function isLoaded(convId, m) {
  const p = PLAYING;
  return !!(p && convId && m && READER.loaded && p.conv === convId && p.ts === m.ts);
}

// Load message `m` of thread `conv` into the player and speak it from
// `fraction` (0..1) of its text. Called from a tap where possible: the first
// speak of a page load must sit inside a user gesture on iOS.
// Returns whether there was anything to read.
//
// Another message taking the player from the loop's reading (the user
// played an earlier answer, say) ends the spoken conversation, as the ✕ on
// the bar does: said so here, at once, rather than left to a stop event that
// a reading replaced by another never sends. The mode stays on; the mic
// button or a wake resumes. Opening the mic when the user's own reading
// ends instead would turn any message they play into a turn they never
// asked to take.
function playMessage(conv, m, fraction) {
  if (!conv || !m) return false;
  return playInPlayer(playingInfo(conv, m), m.lang, m.text, fraction);
}

// The player takes `info` ({conv, ts, who, title}, `external` for a reading
// that is not a thread's) with the text `text`, from `fraction` of it.
function playInPlayer(info, lang, text, fraction) {
  if (!speechAvailable()) return false;
  const clean = plainForSpeech(text);
  if (!clean) return false;
  if (CONT_READ && (CONT_READ.conv !== info.conv || CONT_READ.ts !== info.ts)) {
    const el = LIVE.get(CONT_READ.conv);
    CONT_READ = null;
    if (el) el._contDisengage();
  }
  PLAYING = info;
  if (!READER.load([{ id: info.ts, lang, text: clean }], { fraction: fraction || 0 })) return false;
  READER.resume();
  return true;
}

// ── Reading aloud for other surfaces ─────────────────────────────────────────
// A messenger chat's bubbles (chat-page.js) are read in this same player —
// speech is one thing per page, so a chat message and an answer of Ara's
// can never talk over each other, and one bar pauses either. Such a reading
// is keyed by the surface's own `key` (chat:<id>) and the message's `id`;
// it is not a thread's, so no position is kept for it across page loads and
// no bar offers it as a thread to open. A bar placed with `here` set to that
// key shows it (see RetinueReadAloud); a thread's bar on the same page then
// leaves it to that one.
const READING_WATCHERS = new Set();

// Read `item` ({key, id, text, who?, title?, lang?}) aloud, or pause/resume
// it when it is the one in the player. Called from the tap: the first speak
// of a page load must sit inside a user gesture on iOS. → whether it plays.
export function readAloud(item) {
  if (!item || !item.key || !item.id) return false;
  const key = String(item.key);
  const id = String(item.id);
  if (readingOf(key, id).loaded) {
    userReader(() => READER.toggle());
    return READER.speaking;
  }
  return playInPlayer({
    conv: key, ts: id, who: String(item.who || ''), title: String(item.title || ''), external: true,
  }, item.lang, item.text, 0);
}

// Where the reading of message `id` under `key` stands: in the player at
// all (`loaded`), and speaking right now (`playing`).
export function readingOf(key, id) {
  const p = PLAYING;
  const loaded = !!(p && READER.loaded && p.conv === String(key) && p.ts === String(id));
  return { loaded, playing: loaded && READER.speaking };
}

// `fn()` on every change of the player but its ticks, so a surface brings
// its buttons in line in place. → a function that stops it.
export function onReadingChange(fn) {
  READING_WATCHERS.add(fn);
  return () => READING_WATCHERS.delete(fn);
}

// The button a message's reading is driven by, as a thread's own looks:
// 🔊 to start, ⏸ while it speaks, ▶ to resume.
export function speakState(state) {
  const label = state.playing ? 'Pause' : (state.loaded ? 'Resume reading' : 'Read aloud');
  const glyph = state.playing ? '⏸' : (state.loaded ? '▶' : '\u{1F50A}');
  return { label, glyph };
}

// The user's own pause or play/pause tap, told apart from a pause the
// platform imposes (another app taking the audio, an engine that dropped the
// utterance): only the latter may carry the continuous loop on to the mic.
let USER_PAUSE = false;
function userReader(fn) {
  USER_PAUSE = true;
  try { fn(); } finally { USER_PAUSE = false; }
}

// A thread this page just opened or wrote to (a send's answer, see _take) has
// no history to keep quiet about: what it holds now is marked as seen, so the
// reply still to come counts as fresh. Without this, the first read of a
// thread opened here would find that reply already in it and file it as old
// — and a thread opened by voice would never answer aloud.
function primeSpoken(t) {
  if (!t || !t.id || AUTO_READY.get(t.id)) return;
  const seen = SPOKEN.get(t.id) || new Set();
  (t.messages || []).forEach((m) => { if (m.role !== 'user') seen.add(m.ts); });
  SPOKEN.set(t.id, seen);
  AUTO_READY.set(t.id, true);
}

function savedPosition() {
  try {
    const raw = localStorage.getItem(POSITION_KEY);
    if (!raw) return null;
    const p = JSON.parse(raw);
    if (!p || typeof p !== 'object' || !p.conv || !p.ts) return null;
    if (!(Date.now() - (Number(p.at) || 0) < POSITION_TTL_MS)) return null;
    const fraction = Number(p.fraction);
    if (!(fraction > 0 && fraction < 1)) return null;
    return { conv: String(p.conv), ts: String(p.ts), fraction };
  } catch (_e) { return null; }
}

// Remember where the reading is. A position at the very start is not worth
// keeping (nothing is lost by starting over), and one at the end is done.
function savePosition(ev) {
  const p = PLAYING;
  if (!p || p.external) return;
  try {
    if (!(ev.fraction > 0 && ev.fraction < 1)) { localStorage.removeItem(POSITION_KEY); return; }
    localStorage.setItem(POSITION_KEY, JSON.stringify({
      conv: p.conv, ts: p.ts, fraction: ev.fraction, at: Date.now(),
    }));
  } catch (_e) { /* ignore */ }
}

function clearPosition() {
  try { localStorage.removeItem(POSITION_KEY); } catch (_e) { /* ignore */ }
}

// The ✕ on the bar: stop for good, and forget the place — a thread's place.
// A surface's reading kept none, so the thread place saved before it stays.
// Read before the stop, which forgets what was playing.
function closePlayer() {
  const external = !!(PLAYING && PLAYING.external);
  READER.stop();
  if (!external) clearPosition();
}

// Every reader transition lands here (and a tick every quarter second while
// it plays). Bookkeeping first, then every bar and every open thread — in
// place, never a re-render: a full render mid-reading would drop a composer's
// focus and a thread's scroll.
function onReaderProgress(ev) {
  // The loop's reading is over — read to the end, refused by the engine (an
  // iOS page with no gesture yet, a voice that failed), or halted by the
  // platform: either way it is the user's turn now, so the thread listens.
  // Before the stop that follows an end, which forgets what was playing. A
  // pause the user made is theirs: the reading waits there, and its end
  // still opens the mic once they resume it.
  const loopRead = CONT_READ && PLAYING &&
    PLAYING.conv === CONT_READ.conv && PLAYING.ts === CONT_READ.ts;
  if (loopRead && (ev.event === 'end' || ev.event === 'error' ||
      (ev.event === 'pause' && !USER_PAUSE))) {
    const el = LIVE.get(CONT_READ.conv);
    CONT_READ = null;
    if (el) setTimeout(() => el._contListen({ loop: true }), 0);
  }
  // Stopped with the loop's reading still on: the user's ✕ on the bar. That
  // ends the spoken conversation, not just the reading.
  if (ev.event === 'stop' && CONT_READ) {
    const el = LIVE.get(CONT_READ.conv);
    CONT_READ = null;
    if (el) el._contDisengage();
  }
  // A surface's reading keeps no place, so its end is no thread's either.
  if (ev.event === 'end') { if (!(PLAYING && PLAYING.external)) clearPosition(); }
  else if (ev.event === 'load' || ev.event === 'start' || ev.event === 'piece' ||
           ev.event === 'pause' || ev.event === 'seek') savePosition(ev);
  if (ev.event === 'stop') PLAYING = null;
  const tick = ev.event === 'tick';
  BARS.forEach((bar) => bar.sync(tick));
  if (!tick) {
    LIVE.forEach((el) => el._applyReading());
    READING_WATCHERS.forEach((fn) => { try { fn(); } catch (_e) { /* a surface's own */ } });
  }
}

// The engine's reason for a failed utterance (SpeechSynthesisErrorEvent.error,
// or the Ara shell's native stand-in, which reports the same names), in words:
// "Could not play" alone leaves no way to tell a broken engine from a missing
// voice or a network voice offline.
const SPEECH_ERRORS = {
  'audio-busy': 'audio output busy',
  'audio-hardware': 'no audio output',
  'network': 'voice needs a network connection',
  'synthesis-unavailable': 'speech engine unavailable',
  'synthesis-failed': 'speech engine failed',
  'language-unavailable': 'no voice for this language',
  'voice-unavailable': 'voice unavailable',
  'text-too-long': 'text too long',
  'invalid-argument': 'invalid speech request',
  'not-allowed': 'speech not allowed yet — tap once on the page',
};

export function speechErrorText(kind) {
  const k = String(kind || 'error');
  return SPEECH_ERRORS[k] || (k === 'error' ? 'speech engine error' : k.replace(/[^\w -]/g, '').slice(0, 40));
}

function positionLabel(pr, fraction, previewing) {
  const pct = `${Math.round(fraction * 100)}%`;
  if (previewing) return pct;
  if (pr.error) return `Could not play (${speechErrorText(pr.error)}) — tap ▶ to try again`;
  if (pr.state === 'paused') return `Paused · ${pct}`;
  if (pr.starting) return 'Starting …';
  // Time left at the measured speaking rate: an estimate, hence the tilde.
  const left = pr.remaining;
  const eta = left >= 90 ? `~${Math.round(left / 60)} min left` : `~${left} s left`;
  return `${pct} · ${eta}`;
}

// ── <retinue-read-aloud>: the player bar ─────────────────────────────────────
// Shows what is being read and where, with pause, seek and passage skips.
// Empty (and invisible) while nothing is loaded, so a host can place it once
// and the bar appears without a re-render. `here` names the conversation the
// bar sits in; a reading from another thread names that thread and makes it a
// way back (a tap dispatches `retinue-open`). `here` may also name another
// surface's key (a chat page's chat:<id>, see readAloud), and `only` keeps
// the bar to the readings of its `here` alone.
class RetinueReadAloud extends HTMLElement {
  connectedCallback() {
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    this._key = '';
    BARS.add(this);
    this.shadowRoot.innerHTML = `<style>${BAR_CSS}</style><div class="host"></div>`;
    this._wire();
    this.sync(false);
    // Which bar shows a surface's reading depends on the bars there are.
    BARS.forEach((bar) => { if (bar !== this) bar.sync(false); });
  }

  disconnectedCallback() {
    BARS.delete(this);
    BARS.forEach((bar) => bar.sync(false));
  }

  get here() { return this.getAttribute('here') || ''; }

  // Whether this bar shows the reading in the player. A bar with `only`
  // shows its own (`here`) readings and no other — the chat pane's, beside a
  // companion whose bar has the threads. A surface's reading (readAloud) is
  // left to the bar placed for it where the page has one, so two bars side
  // by side never show the same reading.
  _shows(p) {
    if (p.conv === this.here) return true;
    if (this.hasAttribute('only')) return false;
    if (!p.external) return true;
    for (const bar of BARS) {
      if (bar !== this && bar.isConnected && bar.here === p.conv) return false;
    }
    return true;
  }

  // What the bar's structure depends on; when it changes the bar is rebuilt,
  // otherwise only its slider and label move.
  _barKey() {
    const p = PLAYING;
    if (!READER.loaded || !p || !this._shows(p)) return 'idle';
    return [READER.state, p.conv, p.ts, READER.error || '', p.conv === this.here ? 'here' : 'away'].join('|');
  }

  _html() {
    const p = PLAYING;
    if (!READER.loaded || !p || !this._shows(p)) return '';
    const playing = READER.speaking;
    // Read from another view (a list, or a different thread): name the thread
    // too, and make it a way back to the message. A surface's reading is no
    // thread to open: it is named, not linked.
    const elsewhere = p.conv !== this.here;
    const who = esc(p.who) + (elsewhere && p.title ? ` · ${esc(p.title)}` : '');
    const whoEl = elsewhere && !p.external
      ? `<button type="button" class="p-who p-link" data-p-open="${esc(p.conv)}" ` +
        `title="Open this conversation">${who}</button>`
      : `<span class="p-who">${who}</span>`;
    const main = playing ? 'Pause' : 'Play';
    return `<div class="player" role="group" aria-label="Read aloud">` +
      `<button type="button" class="p-btn" data-p-back title="Back a passage" ` +
      `aria-label="Back a passage">⏮</button>` +
      `<button type="button" class="p-btn p-main" data-p-toggle title="${main}" aria-label="${main}">` +
      `${playing ? '⏸' : '▶'}</button>` +
      `<button type="button" class="p-btn" data-p-fwd title="Forward a passage" ` +
      `aria-label="Forward a passage">⏭</button>` +
      `<div class="p-track">` +
      `<input type="range" class="p-seek" min="0" max="1000" step="1" value="0" ` +
      `aria-label="Position in the message" data-p-seek>` +
      `<div class="p-info">${whoEl}<span class="p-pos" data-p-pos></span></div></div>` +
      `<button type="button" class="p-btn p-close" data-p-close title="Stop reading" ` +
      `aria-label="Stop reading">✕</button></div>`;
  }

  // Listeners live on the host box, which the in-place rebuilds keep.
  _wire() {
    const host = this.shadowRoot.querySelector('.host');
    host.addEventListener('click', (e) => {
      if (e.target.closest('[data-p-toggle]')) { userReader(() => READER.toggle()); return; }
      if (e.target.closest('[data-p-back]')) { READER.back(); return; }
      if (e.target.closest('[data-p-fwd]')) { READER.forward(); return; }
      if (e.target.closest('[data-p-close]')) { closePlayer(); return; }
      const open = e.target.closest('[data-p-open]');
      if (open) {
        this.dispatchEvent(new CustomEvent('retinue-open', {
          bubbles: true, composed: true, detail: { id: open.getAttribute('data-p-open') } }));
      }
    });
    // Dragging previews the position; releasing seeks there. While the drag
    // lasts the reader's ticks leave the bar alone.
    host.addEventListener('input', (e) => {
      if (!e.target.matches('[data-p-seek]')) return;
      SCRUBBING = true;
      this._update(Number(e.target.value) / 1000);
    });
    host.addEventListener('change', (e) => {
      if (!e.target.matches('[data-p-seek]')) return;
      SCRUBBING = false;
      READER.seek(Number(e.target.value) / 1000);
    });
    // A release that lands on the value the drag started from fires no change
    // event; the bar must not stay frozen on the preview then. The check runs
    // a task later, after any change event of the same release.
    const unscrub = (e) => {
      if (!e.target.matches('[data-p-seek]')) return;
      setTimeout(() => {
        if (!SCRUBBING) return;
        SCRUBBING = false;
        this._update();
      }, 0);
    };
    host.addEventListener('pointerup', unscrub);
    host.addEventListener('pointercancel', unscrub);
  }

  // Bring the bar in line with the reader: rebuilt when its structure
  // changed, otherwise (and on every tick) only the slider and label move.
  sync(tickOnly) {
    const host = this.shadowRoot && this.shadowRoot.querySelector('.host');
    if (!host) return;
    const key = this._barKey();
    if (!tickOnly && key !== this._key) {
      this._key = key;
      host.innerHTML = this._html();
    }
    this._update();
  }

  // Slider and label only. `preview` (0..1) is the value under the user's
  // finger while dragging; otherwise the reader's own position is shown —
  // except during a drag, when only the drag's own previews may touch the bar.
  _update(preview) {
    const previewing = typeof preview === 'number';
    if (SCRUBBING && !previewing) return;
    const bar = this.shadowRoot && this.shadowRoot.querySelector('.player');
    if (!bar) return;
    const pr = READER.progress();
    const fraction = previewing ? preview : pr.fraction;
    const seek = bar.querySelector('[data-p-seek]');
    if (seek) {
      seek.value = String(Math.round(fraction * 1000));
      seek.style.setProperty('--p', `${(fraction * 100).toFixed(1)}%`);
      seek.setAttribute('aria-valuetext', `${Math.round(fraction * 100)}%`);
    }
    const pos = bar.querySelector('[data-p-pos]');
    if (pos) {
      const text = positionLabel(pr, fraction, previewing);
      if (pos.textContent !== text) pos.textContent = text;
    }
  }
}

// ── <retinue-conversation> ───────────────────────────────────────────────────

class RetinueConversation extends HTMLElement {
  static get observedAttributes() { return ['conversation-id']; }

  constructor() {
    super();
    this._id = '';           // the thread; '' while this is a new-thread composer
    this._thread = null;     // the thread document as last read
    this._attachError = '';  // last attach error (e.g. file too big)
    this._focusNext = false; // focus the input after the next render
    this._hadFocus = false;  // the input had focus before the current re-render
    this._threadSig = '';
    this._pollTimer = null;
    // Shell actions (shell-keyboard.js): the keys of the messages this element
    // has seen, so a message that arrives later is known to be live (its own
    // field — _seenTs is the shelf's); the outcome of each action run here,
    // by id, for its row.
    this._kbdSeen = null;
    this._kbdOutcome = new Map();
    this._loadSeq = 0;       // reads issued: only the newest one commits
    this._pickerStale = false; // a refused pick to put back, even under focus
    this._adopting = false;  // the id is being set from within (a created thread)
    this._missing = false;   // the id points at no thread (the read said 404 or 410)
    this._deleted = false;   // …because the user deleted it (410)
    // Voice: record a message (server transcribes) — the recorder is one per
    // element, its job (see VOICE_JOBS) belongs to the conversation.
    this._recState = 'idle'; // idle | acquiring | recording
    this._recChunks = [];
    this._recStamps = [];     // each slice's arrival time (Date.now), in order
    this._recStartedAt = null; // when the recorder started (Date.now)
    this._recLastVoiceAt = null; // the detector's last voiced frame, on a pause end
    this._mediaRecorder = null;
    this._recStream = null;
    this._recKey = '';       // the key the recording under way was started for
    this._recIntent = null;  // what to do with the transcript: 'review' | 'send'
    this._recAborted = false;
    this._wave = new Waveform(this);
    // Continuous conversation (components/continuous.js). A thread's mode is
    // its stored flag; a composer has no id to store it under, so its mode
    // is this element's until the first message opens the thread.
    this._contNew = false;
    this._contRec = false;   // the recording under way is a take of the loop
    this._vadHeard = false;  // …and the detector has heard speech in it
    this._meter = null;      // the detector's level meter for that take
    this._vadLive = null;    // …which hears the stream (true), cannot (false), or is not up yet
    this._contTimers = [];   // the plain timers standing in for a meter that cannot hear
    this._recTouched = false; // the user has touched the recording row of this take
    this._recByTouch = false; // this take was ended for review by the row's ✓
    this._listenOnOpen = false; // open the mic once the thread is read
    this._contArmed = false; // the next answer is to this element's own turn (see _contEngage)
    this._contPending = null; // {loop}: a listen asked for while the page was hidden
    this._contPendingTimer = null;
    this._contWatchTimer = null; // the engaged loop's watchdog (see _contWatch)
    this._contReady = false; // opened in the mode without a gesture: offer "Start talking"
  }

  connectedCallback() {
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    this._id = this.getAttribute('conversation-id') || '';
    // The visible height changes without a keystroke when the keyboard comes
    // up or goes away (viewport.js says so): refit the composer's cap and the
    // empty state to the frame that is left.
    this._onViewport = () => this._fitFrame();
    window.addEventListener('retinue-viewport', this._onViewport);
    this._fitFrame();
    this._offKeyboard = onKeyboard((d) => this._onKeyboardEvent(d));
    // A sensitive text reported typed is deleted by the gateway: read again.
    this._offKbdReported = kbd.onOutcomeReported((r) => {
      if (r.ok && r.threadId === this._id && r.state === 'typed' && kbd.isSensitive(r.action)) {
        this._threadSig = '';
        this._load();
      }
    });
    // While the page is hidden the user is not looking: what arrives then
    // never types by itself, so coming back only learns what is there.
    this._onKbdVisibility = () => { if (document.hidden) this._kbdSeen = null; };
    document.addEventListener('visibilitychange', this._onKbdVisibility);
    LIVE.set(this._key(), this);
    adoptDictations(this._key());
    this._shelfEnter();
    loadModels().then(() => this._syncPicker());
    // Opened in continuous mode (a wake, #new?voice=1): the mode is set now.
    // With `listen` the mic opens as soon as there is nothing to wait for —
    // at once in a composer, after the first read in a thread, or after
    // Ara's answer if she is still answering. Without it (an address typed,
    // reloaded or followed from a link, outside the shell) nobody asked for
    // the mic by a gesture: the conversation offers "Start talking" instead.
    if (this.hasAttribute('continuous')) {
      if (this._id) setContinuous(this._id, true); else this._contNew = true;
      if (this.hasAttribute('listen')) {
        this._listenOnOpen = true;
        this._contEngage();
      } else {
        this._contReady = true;
      }
    }
    // A hidden page ends listening: a phone in a pocket is not a user
    // talking, and the browser takes the mic away from a background tab
    // anyway, on some platforms without a word.
    this._onContVis = () => this._onContVisibility();
    document.addEventListener('visibilitychange', this._onContVis);
    this._focusOnOpen();
    this.render();
    if (this._id) {
      this._load().then(() => this.render());
      this._schedulePoll();
    } else if (this._listenOnOpen) {
      this._listenOnOpen = false;
      this._contListen({ loop: true, asked: true });
    }
  }

  disconnectedCallback() {
    // A take of the continuous loop with nothing said in it is simply
    // dropped; one with speech goes the way of any dictation, below.
    this._contStopListening();
    // Leaving with the mic live is the same as tapping the green check: the
    // recording stops, and its transcript lands in this conversation's draft,
    // waiting there, reviewed on return.
    this._finishRecording('review');
    if (this._onContVis) document.removeEventListener('visibilitychange', this._onContVis);
    this._onContVis = null;
    this._listenOnOpen = false;
    this._contDisengage();
    if (this._meter) this._meter.stop();
    this._meter = null;
    this._stopPolling();
    this._shelfExit();
    if (LIVE.get(this._key()) === this) LIVE.delete(this._key());
    if (this._onViewport) window.removeEventListener('retinue-viewport', this._onViewport);
    this._onViewport = null;
    if (this._offKeyboard) this._offKeyboard();
    this._offKeyboard = null;
    if (this._offKbdReported) this._offKbdReported();
    this._offKbdReported = null;
    if (this._onKbdVisibility) document.removeEventListener('visibilitychange', this._onKbdVisibility);
    this._onKbdVisibility = null;
    this._wave.stop();
    this._stopStream();
    // The reader is not stopped: a reading follows the user out of the thread.
  }

  // Fit what depends on the visible height: the `short` attribute drops the
  // empty state's decoration, and a multi-line draft is re-capped so it never
  // keeps its keyboard-less height and pushes the send row off the frame.
  _fitFrame() {
    this.toggleAttribute('short', visibleHeight() <= SHORT_FRAME);
    if (this._grow) this._grow();
  }

  attributeChangedCallback(name, was, now) {
    if (name !== 'conversation-id' || was === now || this._adopting || !this.isConnected) return;
    // A recording under way belongs to the thread it was started in: it is
    // finished for review there, as on leaving (disconnectedCallback) — the
    // new thread must not show its controls, nor send its audio.
    this._contStopListening();
    this._finishRecording('review');
    this._listenOnOpen = false;
    this._contDisengage();
    this._contReady = false;
    // Pointed at another thread: forget this one and read that one.
    this._shelfExit();
    if (LIVE.get(this._key()) === this) LIVE.delete(this._key());
    this._stopPolling();
    this._id = now || '';
    this._thread = null;
    this._threadSig = '';
    this._kbdSeen = null;
    this._kbdOutcome = new Map();
    this._attachError = '';
    this._missing = false;
    LIVE.set(this._key(), this);
    adoptDictations(this._key());
    this._shelfEnter();
    this._focusOnOpen();
    this.render();
    if (this._id) {
      this._load().then(() => this.render());
      this._schedulePoll();
    }
  }

  // Opening a conversation focuses its composer: a host that connects the
  // element, or points it at another thread, has been asked for that
  // conversation, and the composer is what the user came for. A host that
  // keeps the element mounted whether or not it is on screen has been asked
  // for nothing, and says so with `no-autofocus` — taking focus scrolls the
  // element into view, which on the chat page's phone strip is a switch to
  // the Ara tab nobody asked for. Both openings go through here, because the
  // one that does not is the one that gets missed: the attribute path fires
  // at upgrade too, before the element is ever "re-pointed" at anything.
  // On a touch device opening never focuses: focus there pops the on-screen
  // keyboard, which halves the room for reading the conversation and is in
  // the way of the user who came to talk (the mic). The keyboard comes when
  // they tap the field (see softKeyboard).
  _focusOnOpen() {
    if (this.hasAttribute('no-autofocus') || softKeyboard()) return;
    this._focusNext = true;
  }

  // ── The shelf (shelf-store.js, issue #282) ─────────────────────────────────
  // The key this element feeds: a host-given one (a chat's companion feeds
  // its chat), or its own thread's when the host asked for `shelf`.
  _shelfKey() {
    const k = this.getAttribute('shelf-key');
    if (k) return k;
    return this.hasAttribute('shelf') && this._id ? `thread:${this._id}` : '';
  }

  _shelfEnter() {
    // Idempotent: at upgrade the attribute path runs before connectedCallback,
    // and both enter — a second registration would keep the key live forever.
    this._shelfDetach();
    const key = this._shelfKey();
    this._shelfKeyNow = key;
    if (!key) return;
    this._shelfRelease = goLive(key);
    this._lastLoc = null;
    // A chat page takes its own restore (it holds the pane and the mirror);
    // a thread's is this element's.
    if (key.startsWith('thread:')) this._shelfRestore = takeRestore(key) || this._shelfRestore || null;
    // Navigating away with a turn running counts as leaving it; nothing is
    // disconnected on a page unload, so that is caught here.
    this._onPageHide = () => this._shelfLeave(true);
    window.addEventListener('pagehide', this._onPageHide);
    this._onShelfVis = () => { if (this._seenVisible) this._reportSeen(); };
    document.addEventListener('visibilitychange', this._onShelfVis);
  }

  _shelfExit() {
    this._shelfDetach();
    this._shelfLeave(false);
  }

  _shelfDetach() {
    if (this._onPageHide) window.removeEventListener('pagehide', this._onPageHide);
    if (this._onShelfVis) document.removeEventListener('visibilitychange', this._onShelfVis);
    this._onPageHide = null;
    this._onShelfVis = null;
    if (this._seenIO) this._seenIO.disconnect();
    this._seenIO = null;
    this._seenVisible = false;
    if (this._shelfRelease) this._shelfRelease();
    this._shelfRelease = null;
  }

  // Left while Ara is working: the thread goes on the shelf by itself. A
  // host re-rendering puts a new element on the same thread at once — that
  // is not leaving, so the decision waits a tick to see who is live then.
  _shelfLeave(unloading) {
    const key = this._shelfKeyNow;
    if (!key || !key.startsWith('thread:') || !this.hasAttribute('shelf-leave')) return;
    if (!this._thread || !this._thread.pending) return;
    const item = this._shelfItem(key);
    if (unloading) { shelf.left(item); return; }
    const convKey = this._key();
    setTimeout(() => {
      const live = LIVE.get(convKey);
      if (live && live !== this && live.isConnected) return;
      shelf.left(item);
    }, 0);
  }

  _shelfItem(key) {
    const t = this._thread || {};
    return {
      key, kind: 'thread', id: this._id,
      title: t.title || 'Conversation',
      href: this.getAttribute('shelf-href') || `${location.pathname}#conversation-${this._id}`,
      location: this.isConnected ? this.shelfLocation() : (this._lastLoc || null),
      ...threadFacts(this._thread),
    };
  }

  _minimize() {
    const key = this._shelfKey();
    if (!key || !this._id) return;
    shelf.minimize(this._shelfItem(key));
    this._emit('retinue-back', { id: this._id });
  }

  _shelfObserve(t) {
    const key = this._shelfKey();
    if (!key) return;
    const f = threadFacts(t);
    // A companion reports only Ara's side: the chat's own mute and title are
    // the chat page's to say.
    if (key.startsWith('thread:')) f.title = t.title || 'Conversation'; else delete f.muted;
    shelf.observe(key, f);
  }

  // Ara's newest message counts as seen once it is actually on screen — in
  // the viewport, in a visible tab — not merely rendered: on the chat page's
  // phone strip the companion pane is rendered while the mirror is showing.
  _watchSeen() {
    if (this._seenIO) this._seenIO.disconnect();
    this._seenIO = null;
    this._seenVisible = false;
    if (!this._shelfKey() || typeof IntersectionObserver === 'undefined') return;
    const all = this.shadowRoot ? this.shadowRoot.querySelectorAll('.thread .msg[data-ara]') : [];
    const el = all[all.length - 1];
    if (!el) return;
    this._seenTs = el.getAttribute('data-ts') || '';
    this._seenIO = new IntersectionObserver((entries) => {
      for (const e of entries) {
        this._seenVisible = e.isIntersecting &&
          (e.intersectionRatio >= 0.5 || e.intersectionRect.height >= 120);
        if (this._seenVisible) this._reportSeen();
      }
    }, { threshold: [0, 0.25, 0.5, 0.75, 1] });
    this._seenIO.observe(el);
  }

  _reportSeen() {
    const key = this._shelfKey();
    if (!key || !this._seenTs || document.visibilityState === 'hidden') return;
    shelf.seen(key, this._seenTs);
  }

  // Where the reader is in the thread: at the bottom, or the first message
  // still (partly) in view and how far below the top it sits. A place, never
  // content — a restore reads the thread afresh and finds that message.
  shelfLocation() {
    const threadEl = this.shadowRoot && this.shadowRoot.querySelector('.thread');
    if (!threadEl || !this.isConnected) return this._lastLoc || null;
    if (threadEl.scrollHeight - threadEl.scrollTop - threadEl.clientHeight < 40) return { bottom: true };
    const at = this._firstInView(threadEl);
    return at ? { anchor: at.anchor, offset: Math.round(at.offset) } : { bottom: true };
  }

  // The first message still (partly) in view, and how far below the thread's
  // top it sits, unrounded (a redraw puts it back to the subpixel, so polls do
  // not creep); null when none is (the reader is in the live reply or the
  // status line below the last message).
  _firstInView(threadEl) {
    const top = threadEl.getBoundingClientRect().top;
    for (const m of threadEl.querySelectorAll('.msg[data-ts]')) {
      const ts = m.getAttribute('data-ts');
      if (!ts) continue; // an old message without a time cannot be found again
      const r = m.getBoundingClientRect();
      if (r.bottom > top + 1) return { anchor: ts, offset: r.top - top };
    }
    return null;
  }

  // An approval link (/sends/…) tapped here: note which thread it was tapped
  // in, where in it the reader was, and on which page, so the approval page's
  // "Back to the thread" (gateway/sends.js, #back-thread) and its return after
  // a decision land at this very place — also when the browser reloads the
  // page instead of bringing it back from its cache. Per tab, like the shelf's
  // own restore, which is the format the approval page hands it on in.
  _noteSendsReturn(link) {
    if (!this._id) return;
    let url;
    try { url = new URL(link.getAttribute('href'), location.href); } catch (_e) { return; }
    if (url.origin !== location.origin || !/^\/sends\//.test(url.pathname)) return;
    try {
      sessionStorage.setItem(SENDS_RETURN_KEY, JSON.stringify({
        id: this._id,
        location: this.shelfLocation(),
        href: `${location.pathname}${location.search}#conversation-${this._id}`,
        at: Date.now(),
      }));
    } catch (_e) { /* no return place: the thread opens at its newest message */ }
  }

  // Put the thread back at a place shelfLocation() described. False when the
  // message is gone (the thread then stays at its newest message).
  applyLocation(loc) {
    const threadEl = this.shadowRoot && this.shadowRoot.querySelector('.thread');
    if (!threadEl || !loc || loc.bottom || !loc.anchor) return false;
    const el = Array.from(threadEl.querySelectorAll('.msg[data-ts]'))
      .find((m) => m.getAttribute('data-ts') === loc.anchor);
    if (!el) return false;
    threadEl.scrollTop += el.getBoundingClientRect().top - threadEl.getBoundingClientRect().top - (loc.offset || 0);
    this._lastLoc = loc;
    return true;
  }

  get conversationId() { return this._id; }
  get thread() { return this._thread; }
  get dirty() {
    const d = draftOf(this._key());
    return !!((d.text && d.text.trim()) || d.files.length);
  }

  _key() { return this._id || newKey(this._seed(), this.getAttribute('create-url')); }
  // Locked while this conversation's send or archive is on the wire —
  // whichever element instance started it, as both are tracked by key.
  get _busy() { return SENDS.has(this._key()) || ARCHIVES.has(this._key()); }
  // Where a finished operation lands: this element while it is still
  // connected and still on the key the operation started under; otherwise
  // whatever is live under that key now — the element the user came back
  // to — or nothing. A detached element, or one the host has pointed at
  // another thread meanwhile, never takes the result.
  _liveFor(key) {
    return (this.isConnected && this._key() === key) ? this : (LIVE.get(key) || null);
  }
  // Install a document newer than any read in flight — a reply just sent, a
  // thread just opened — so an older answer landing later is dropped.
  _take(conv) {
    this._loadSeq += 1;
    this._thread = conv;
    primeSpoken(conv);
    // A turn sent in continuous mode: its answer carries the loop on.
    if (conv && conv.id && isContinuous(String(conv.id))) this._contEngage();
  }
  // The model picked for the thread about to open. Module state like the
  // draft it belongs to: the element is torn down whenever the host leaves
  // the composer, and a choice made before the first message must survive
  // that as the text does.
  get _newModel() { return draftOf(this._key()).model || ''; }
  set _newModel(v) { draftOf(this._key()).model = v || ''; keepDraft(this._key()); }
  _emit(name, detail) {
    this.dispatchEvent(new CustomEvent(name, { bubbles: true, composed: true, detail: detail || {} }));
  }

  // What a first message carries: the project this composer is about.
  _seed() {
    return {
      project: this.getAttribute('for-project') || '',
      project_title: this.getAttribute('project-title') || '',
    };
  }

  // ── Reading the thread ─────────────────────────────────────────────────────
  async _load() {
    if (!this._id) return;
    // The read is for the thread of this moment: pointed elsewhere by the
    // time an answer comes, the answer is dropped (a 404 for the old thread
    // must not mark the new one missing, nor its document replace it).
    const id = this._id;
    // Reads overlap (a poll, a pick's read, the first read): only the newest
    // commits, so an older answer landing last cannot undo a newer one.
    const seq = ++this._loadSeq;
    // Pins queued for the thread are stored first, so the read reflects the
    // latest pick; one queued during the read is caught by the generation.
    await settledPins(id);
    if (this._id !== id || seq !== this._loadSeq) return false;
    const gen = pinGen(id);
    try {
      // Bounded like a send: the poll waits for this read before it schedules
      // the next, so a read that never answered stopped the thread updating.
      const res = await within(REQUEST_TIMEOUT_MS, async (signal) => {
        const r = await fetch(`/conversations/${encodeURIComponent(id)}`, { cache: 'no-store', signal });
        return { status: r.status, ok: r.ok, doc: r.ok ? await r.json() : null };
      });
      if (this._id !== id || seq !== this._loadSeq) return false;
      if (res.status === 404 || res.status === 410) {
        // Deleted, or a stale link: nothing to show, poll or reply to — a
        // document read earlier is gone with it, or the bar and the reply
        // row would go on as if it were there. A re-point
        // (attributeChangedCallback) starts afresh. 410 is the user's own
        // Delete (on this device or another), and the thread says so.
        if (!this._missing) {
          this._missing = true;
          this._deleted = res.status === 410;
          this._thread = null;
          this._threadSig = '';
          this._stopPolling();
          // No conversation to carry on: the loop stops (a wake into a
          // deleted thread would otherwise hold the shell's voice flag for
          // good), and the thread leaves the mode for wakes to come. One the
          // user deleted (here, or on another device) takes its local draft
          // with it too — left behind, it would count as unsent input for
          // good and hold back every shell update.
          this._listenOnOpen = false;
          if (res.status === 410) forgetThread(id);
          else forgetContinuous(id);
          this._contDisengage();
          this.render();
        }
        return false;
      }
      if (!res.ok) throw new Error(String(res.status));
      const t = res.doc;
      if (!t || (t.id && t.id !== id)) return false;
      // A pin stored while this read was under way: the read's model is
      // older than the picker's, which the pin's own read confirms. No pin
      // since, and the read's model is the server's truth — a refused pick,
      // if any, is off the picker with it.
      if (gen !== pinGen(id) && this._thread) { t.model = this._thread.model; t.escalated = this._thread.escalated; }
      if (gen === pinGen(id) && FAILED_PINS.delete(id)) this._pickerStale = true;
      const wasPending = !!(this._thread && this._thread.pending);
      this._thread = t;
      this._missing = false;
      this._contEndedByAra(t);
      this._shelfObserve(t);
      if (t.unread) this._markRead();
      this._maybeAutoplay(t);
      this._shellActionsArrived(t);
      this._restorePosition(t);
      // Ara's turn is over: in continuous mode the mic opens — now, or when
      // the reading of her answer ends (see onReaderProgress).
      if (wasPending && !t.pending) this._contReplyDone();
      if (this._listenOnOpen) {
        this._listenOnOpen = false;
        // After the render the caller does with this read. Armed (see
        // connectedCallback, listen), so a thread still answering opens the
        // mic once that answer is in and read.
        setTimeout(() => this._contListen({ loop: true, asked: true }), 0);
      }
      this._emit('retinue-thread', { id, conversation: t });
      return true;
    } catch (_err) {
      // Offline or gateway down: keep the last rendered state.
      return false;
    }
  }

  async _markRead() {
    try { await fetch(`/conversations/${encodeURIComponent(this._id)}/read`, { method: 'POST' }); }
    catch (_err) { /* the badge is cosmetic; a later read retries */ }
  }

  _schedulePoll() {
    this._stopPolling();
    if (!this._id || this._missing) return;
    const pending = !!(this._thread && this._thread.pending);
    this._pollTimer = setTimeout(() => this._poll(), pending ? PENDING_POLL_MS : POLL_MS);
  }

  _stopPolling() {
    if (this._pollTimer) clearTimeout(this._pollTimer);
    this._pollTimer = null;
  }

  async _poll() {
    this._pollTimer = null;
    if (!this.isConnected || !this._id) return;
    if (!document.hidden) {
      await this._load();
      // Partial update only: never replace the input form (would cancel the
      // browser dictation session) or the scroll container (would jump).
      this._partialUpdate();
    }
    this._schedulePoll();
  }

  // Apply what a read brought (new messages, the pending state, the title,
  // the model) without rebuilding the shadow DOM: the input stays alive so
  // dictation, IME composition, focus and selection survive, and the thread
  // keeps its scroll position.
  _partialUpdate() {
    const root = this.shadowRoot;
    const t = this._thread;
    if (!root || !t) return;
    // Ara ended the mode (_contEndedByAra): the bar's toggle and the input
    // row change with it, so the frame is rebuilt — the user is not in the
    // middle of a take any more, which is what a partial update protects.
    if (this._contModeChanged) { this._contModeChanged = false; this.render(); return; }
    // A cold start renders the frame before the thread is read, so the
    // message container, or the reply row that waits for the first read,
    // may not exist yet — only a full render introduces them.
    const threadEl = root.querySelector('.thread');
    if (!threadEl || !root.querySelector('.composer')) { this.render(); return; }
    const titleEl = root.querySelector('[data-title]');
    if (titleEl) {
      const want = t.title || 'Conversation';
      if (titleEl.textContent !== want) titleEl.textContent = want;
    }
    const sig = this._signature(t);
    if (sig !== this._threadSig) {
      // Preserve scroll position. Only auto-stick to bottom when the user was
      // already near the bottom before new content arrived; otherwise a
      // background poll must not fight the user's reading/scrolling. A reader
      // further up keeps the message they read where it was: what changes
      // below it (a live reply growing or shrinking with every poll of a turn
      // over ACP, the reply that replaces it) must not move it. Keeping the
      // distance to the bottom instead moved the whole thread with each poll.
      const stickToBottom = threadEl.scrollHeight - threadEl.scrollTop - threadEl.clientHeight < 40;
      const prevTop = threadEl.scrollTop;
      const keep = stickToBottom ? null : this._firstInView(threadEl);
      threadEl.innerHTML = this._messagesHtml(t);
      this._threadSig = sig;
      if (stickToBottom) threadEl.scrollTop = threadEl.scrollHeight;
      else {
        threadEl.scrollTop = prevTop;
        const el = keep && Array.from(threadEl.querySelectorAll('.msg[data-ts]'))
          .find((m) => m.getAttribute('data-ts') === keep.anchor);
        if (el) threadEl.scrollTop += el.getBoundingClientRect().top - threadEl.getBoundingClientRect().top - keep.offset;
      }
      this._watchSeen();
    }
    this._updatePendingStatus(t);
    this._syncPicker();
  }

  _signature(t) {
    return JSON.stringify([
      (t.messages || []).map((m) => [m.role, m.text, m.ts, (m.attachments || []).length,
        m.model_name || '', m.cost_usd ?? '', m.agent || '',
        kbd.actionsOf(m).map((a) => [a.id, (this._kbdOutcome.get(a.id) || {}).state || '',
          (kbd.storedOutcome(a) || {}).state || '', kbd.isPurged(a, m) ? 'x' : ''].join(':')).join(',')]),
      !!t.pending,
      t.pending_since || '',
      t.pending_status || '',
      t.pending_error || '',
      t.title || '',
      t.live_text || '',
      (t.permission && t.permission.id) || '',
    ]);
  }

  // ── Rendering ──────────────────────────────────────────────────────────────
  render() {
    const root = this.shadowRoot;
    if (!root) return;
    // Remember whether our input had focus so a re-render can restore it (and
    // not steal focus when the user wasn't typing).
    const prev = root.querySelector('[data-form] textarea');
    this._hadFocus = !!(prev && root.activeElement === prev);
    // The loop toggle too: switching it re-renders (and so does the mic it
    // opens), and a keyboard user must not be thrown back to the page's top.
    const prevToggle = root.querySelector('[data-continuous]');
    const toggleFocus = !!(prevToggle && root.activeElement === prevToggle);
    const mode = this._id ? 'thread' : 'new';
    const here = esc(this._id);
    root.innerHTML = `<style>${CSS}${PLACE_CSS}${VOICE_CSS}${MD_CSS}</style>` +
      `<div class="conv" data-mode="${mode}">` +
      this._barHtml() +
      (mode === 'thread' ? this._threadHtml() : this._newHtml()) +
      `<retinue-read-aloud here="${here}"></retinue-read-aloud>` +
      // A thread's reply row waits for the thread document: a cold link to
      // a deleted or misspelt thread must not offer a reply that could only
      // fail. The new-thread composer needs no document.
      (mode === 'thread' && !this._thread ? '' : this._inputRow(this._placeholder(mode))) +
      `</div>`;
    this._threadSig = this._thread ? this._signature(this._thread) : '';
    this._pickerStale = false; // rebuilt from the state just now
    this._wire();
    if (toggleFocus) {
      const toggle = root.querySelector('[data-continuous]');
      if (toggle) toggle.focus();
    }
    // After a full render of a thread, scroll to bottom so the latest message
    // is visible (matches typical chat-app behaviour on open).
    const threadEl = root.querySelector('.thread');
    if (threadEl) threadEl.scrollTop = threadEl.scrollHeight;
    // …unless the shelf handed over the place the thread was left at.
    if (threadEl && this._shelfRestore && this._thread) {
      this.applyLocation(this._shelfRestore);
      this._shelfRestore = null;
    }
    this._watchSeen();
  }

  _barHtml() {
    const bar = this.getAttribute('bar');
    if (bar === 'none') return '';
    // The actions-only bar has nothing to show until there is a thread to act
    // on: before the first turn the model is picked in the body instead (see
    // _newHtml), where the choice is the one thing worth making.
    // A host may put its own lead into the actions-only bar (slot "bar-start":
    // the chat page's pane name and help button); that lead is there from the
    // start, so the bar is too, holding only the slot until a thread exists.
    const lead = bar === 'actions' && this.querySelector(':scope > [slot="bar-start"]')
      ? '<slot name="bar-start"></slot>' : '';
    // And its end (slot "bar-end": the chat page's cross that closes the
    // companion, issue #505), last in the bar, at the top right.
    const end = bar === 'actions' && this.querySelector(':scope > [slot="bar-end"]')
      ? '<slot name="bar-end"></slot>' : '';
    const leadOnly = lead ? `<div class="thread-bar bar-slim" part="bar">${lead}${end}</div>` : '';
    if (bar === 'actions' && !this._id) return leadOnly;
    const back = this.hasAttribute('back')
      ? '<button class="back" data-back aria-label="Back">&#8249;</button>' : '';
    if (!this._id) {
      return `<div class="thread-bar">${back}<span class="bar-title">New conversation</span>` +
        `<span class="bar-actions">${this._contBtnHtml()}</span></div>`;
    }
    const t = this._thread;
    if (!t) {
      if (bar === 'actions') return leadOnly;
      const title = this._missing
        ? (this._deleted ? 'Conversation deleted' : 'Conversation not found') : '&#8230;';
      return `<div class="thread-bar">${back}<span class="bar-title muted" data-title>${title}</span></div>`;
    }
    // Desk · Shelf · Bin (place-buttons.js, as on a chat's page): where the
    // thread is, the current place marked, and the moves to the other two.
    // A chat's companion goes with its chat and is never placed on its own
    // (the server answers 409 to its Bin): no buttons for one.
    const placeBtns = t.kind === 'companion' ? '' : placeButtonsHtml(placeOfFlags(t), {
      label: 'Place of this conversation',
      titles: {
        desk: t.binned_at ? 'Out of the Bin, back on the Desk' : 'Back on the Desk (unmuted)',
        shelf: t.binned_at ? 'Out of the Bin, onto the Shelf'
          : 'Onto the Shelf: comes back when something new arrives, unless muted',
        bin: `Into the Bin: kept and restorable${t.shred_at ? ` until ${String(t.shred_at).slice(0, 10)}` : ''}, ` +
          `then shredded${t.starred ? ' (unstars it)' : ''}`,
      },
    });
    // The user's mark: the thread leads the Threads list while it is on. It
    // sits before the title, hollow or full, as on the chat page's header.
    const starBtn = `<button class="star-btn${t.starred ? ' on' : ''}" data-star ` +
      `aria-pressed="${!!t.starred}" aria-label="Star" ` +
      `title="${t.starred ? 'Starred — first in the Threads list. Tap to unstar' : 'Star: keep it at the top of the Threads list'}">` +
      `${t.starred ? '&#9733;' : '&#9734;'}</button>`;
    const autoBtn = speechAvailable()
      ? `<button class="iconbtn${autoplay ? ' on' : ''}" data-autoplay ` +
        `title="Speak Ara's replies as they arrive" aria-label="Speak replies as they arrive" ` +
        `aria-pressed="${autoplay}">${autoplay ? '\u{1F50A}' : '\u{1F507}'}</button>`
      : '';
    // Actions only: the host names the pane, and archiving is not offered for
    // a thread the user does not own separately from what it belongs to.
    if (bar === 'actions') {
      return `<div class="thread-bar bar-slim" part="bar">${lead}` +
        `<span class="bar-actions"><span data-picker>${this._modelPickerHtml()}</span>` +
        `${this._contBtnHtml()}${autoBtn}</span>${end}</div>`;
    }
    // The attention sheet — importance, urgency, delivery and their
    // corrections — for the threads the model lists: those an agent opened.
    const attentionBtn = (t.initiator === 'agent' || t.attention)
      ? `<button class="iconbtn" data-attention title="Importance, urgency, delivery — and their corrections" ` +
        `aria-label="Attention details">&#9432;</button>`
      : '';
    const minBtn = this.hasAttribute('minimize')
      ? `<button class="iconbtn" data-minimize title="Minimize to the shelf" aria-label="Minimize">` +
        `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4" ` +
        `stroke-linecap="round" aria-hidden="true"><path d="M6 17h12"/></svg></button>`
      : '';
    // The host's side panel of conversations about this one (attribute
    // `about`, issue #505): the button asks the host (`retinue-about`) to
    // show or hide it; `about-open` says it is showing.
    const aboutBtn = this.hasAttribute('about')
      ? `<button class="iconbtn${this.hasAttribute('about-open') ? ' on' : ''}" data-about ` +
        `aria-pressed="${this.hasAttribute('about-open')}" ` +
        `title="Ask Ara about this conversation, beside it" aria-label="About this conversation">` +
        `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" ` +
        `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h11v8H8l-4 3z"/>` +
        `<path d="M15 9h5v8l-3-2h-6v-2"/></svg></button>`
      : '';
    // The places and Minimize act on the thread as a whole, so they are kept
    // apart from its settings: on a phone they stay on the title row, where
    // they cannot be pushed off the edge by a long model name (see the CSS).
    // The DOM follows that phone order, so a screen reader and the tab key
    // meet them right after the title they belong to.
    return `<div class="thread-bar">${back}` +
      `${starBtn}<span class="bar-title" data-title>${esc(t.title || 'Conversation')}</span>` +
      `<span class="bar-thread" role="group" aria-label="Conversation">${placeBtns}${aboutBtn}${minBtn}</span>` +
      `<span class="bar-actions" role="group" aria-label="Conversation settings">` +
      `<span data-picker>${this._modelPickerHtml()}</span>` +
      `${attentionBtn}${this._contBtnHtml()}${autoBtn}</span></div>`;
  }

  // The loop toggle: this conversation in continuous mode, or not. Offered
  // wherever the mic is — the mode is nothing without one.
  _contBtnHtml() {
    if (!canRecord()) return '';
    const on = this._contOn();
    const label = on ? 'Continuous conversation on — tap to stop'
      : 'Continuous conversation: answers read aloud, then the mic opens';
    return `<button class="iconbtn${on ? ' on' : ''}" data-continuous title="${label}" ` +
      `aria-label="Continuous conversation" aria-pressed="${on}">` +
      `<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" ` +
      `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">` +
      `<path d="M17 2l4 4-4 4"/><path d="M3 11V9a3 3 0 0 1 3-3h15"/>` +
      `<path d="M7 22l-4-4 4-4"/><path d="M21 13v2a3 3 0 0 1-3 3H3"/></svg></button>`;
  }

  // What the composer's box is called. A host that frames the element its own
  // way names it too: "Reply" reads right beside a list of threads, "Ask Ara"
  // beside a messenger chat the thread is about.
  _placeholder(mode) {
    return this.getAttribute('placeholder')
      || (mode === 'thread' ? 'Reply …' : 'Ask Ara something …');
  }

  _threadHtml() {
    const t = this._thread;
    if (this._missing) {
      return `<div class="thread"><div class="empty"><span class="e-ico" aria-hidden="true">&#x1F4AC;</span>` +
        `<p>${this._deleted ? 'You deleted this conversation.' : 'This conversation is no longer here.'}</p>` +
        `</div></div>`;
    }
    if (!t) return `<div class="thread"></div>`;
    // A thread about a project leads back to it — the way home from a
    // "Discuss with Ara" started on the project page.
    const about = t.project
      ? `<a class="about-chip about-link" href="/project.html?id=${encodeURIComponent(t.project)}">`
        + `About: ${esc(t.project_title || t.project)} &#8250;</a>` : '';
    return `${about}<div class="thread">${this._messagesHtml(t)}</div>`;
  }

  // The composer that has no thread yet: what the first message will be about.
  _newHtml() {
    const seed = this._seed();
    const chip = seed.project
      ? `<div class="about-chip">About: ${esc(seed.project_title || seed.project)}</div>` : '';
    const hint = seed.project
      ? `<p>Ask Ara about this project &mdash; she reads its current state first.</p>`
      : `<p>Ask Ara anything &mdash; she picks it up with full context.</p>`;
    // The picker sits in the body as a labeled, full-width row — cramped into
    // the top bar it truncated its labels and was easy to miss, and picking the
    // model is exactly the choice to make before the first message goes out
    // (it can still be switched later from the thread bar).
    return chip +
      `<div class="empty"><span class="e-ico" aria-hidden="true">&#x1F4AC;</span>` + hint +
      `<span data-picker>${this._modelPickerHtml({ wide: true })}</span></div>`;
  }

  _messagesHtml(t) {
    const canSpeak = speechAvailable();
    const msgs = (t.messages || []).map((m, idx) => {
      const cls = m.role === 'user' ? 'me' : (m.role === 'agent' ? 'agent' : 'ara');
      const reading = isLoaded(t.id, m) ? ' reading' : '';
      // The sender label: the acting agent's own name when a relay set one
      // (e.g. "Coach"), else the role default. "You" / "Retinue" / "Ara".
      const defaultWho = m.role === 'user' ? 'You' : (m.role === 'agent' ? 'Retinue' : 'Ara');
      const who = (m.role !== 'user' && m.agent) ? m.agent : defaultWho;
      const speakBtn = (canSpeak && m.role !== 'user' && (m.text || '').trim())
        ? this._speakBtnHtml(t, m, idx) : '';
      // Every answer carries a quiet "Copy" in its header: the whole reply as
      // Markdown, to paste into a document or another chat. The text is made
      // on the tap (copyableMarkdown), not on every render; a reply that is
      // nothing but chips has nothing to copy and no link.
      const copyBtn = (m.role !== 'user' && hasCopyableText(m.text))
        ? `<button class="copy msg-copy" type="button" data-copy-msg="${idx}" ` +
          `title="Copy the answer as Markdown">Copy</button>` : '';
      const mark = ` data-ts="${esc(m.ts || '')}"${m.role === 'user' ? '' : ' data-ara'}`;
      return `<div class="msg ${cls}${reading}"${mark}><div class="msg-head">` +
        `<small class="who">${esc(who)}</small>` +
        this._metaHtml(m) +
        speakBtn + copyBtn + `</div>` +
        `<div class="bubble">${this._renderBubble(m.text)}` +
        this._attachmentsHtml(t.id, m.attachments) +
        this._shellActionsHtml(m) +
        `</div></div>`;
    }).join('');
    // A turn over ACP (docs/dashboard.md, "Turns over ACP") shows the reply
    // while it is written, and may stop to ask: a tool call the session is
    // not allowed to make by itself waits here for the user's answer.
    const live = t.pending && t.live_text
      ? `<div class="msg ara live-msg"><div class="bubble">${this._renderBubble(t.live_text)}</div></div>`
      : '';
    const pending = t.pending
      ? live + `<div class="msg ara pending-msg"><div class="bubble pending">` +
        `<span data-pending-status>${esc(this._pendingStatusText(t))}</span>` +
        (t.permission ? this._permissionHtml(t.permission)
          : `<small class="pending-help">${esc(this._pendingHelpText(t))}</small>`) +
        `</div></div>`
      : '';
    // A turn the host sent (the chat page's Proofread and its siblings) was
    // never in the composer, so while it is on the wire it shows here: with
    // nothing but a locked, empty box to see, the press looked like it had
    // done nothing, and was pressed again. A typed turn needs no such bubble
    // — its words stay in the box, greyed, until they are out.
    const out = SENDS.get(this._key());
    const sending = out && !out.fromDraft && out.text.trim()
      ? `<div class="msg me sending"><div class="msg-head"><small class="who">You</small>` +
        `<small class="msg-meta">Sending &#8230;</small></div>` +
        `<div class="bubble">${this._renderBubble(out.text)}</div></div>`
      : '';
    return msgs + sending + pending;
  }

  // ── Permission questions (turns over ACP) ─────────────────────────────────
  // What the running turn wants to do, in its own words and in full (the
  // command, the path, the address), and the answers: once, for the rest of
  // this thread where the gateway offers that, or no. Writing a message
  // instead also answers it — with no.
  _permissionHtml(q) {
    const busy = this._permissionSent === q.id;
    const dis = busy ? ' disabled' : '';
    const btn = (decision, label, cls = '') =>
      `<button type="button" class="perm-btn ${cls}" data-permission="${decision}"${dis}>${esc(label)}</button>`;
    return `<div class="perm" data-permission-id="${esc(q.id)}">` +
      `<div class="perm-what">Ara asks for permission to use <b>${esc(q.tool || 'a tool')}</b></div>` +
      (q.reason ? `<div class="perm-reason">${esc(q.reason)}</div>` : '') +
      (q.detail ? `<pre class="perm-detail">${esc(q.detail)}</pre>` : '') +
      `<div class="perm-actions">` +
      btn('allow', 'Allow once', 'yes') +
      (q.thread_rule ? btn('allow_thread', `Allow ${q.tool} in this thread`) : '') +
      btn('deny', 'Deny', 'no') +
      `</div></div>`;
  }

  async _answerPermission(decision) {
    const q = this._thread && this._thread.permission;
    if (!q || this._permissionSent === q.id) return;
    this._permissionSent = q.id;
    this._threadSig = ''; this._partialUpdate();
    try {
      const res = await fetch(`/conversations/${encodeURIComponent(this._id)}/permission`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: q.id, decision }),
      });
      // 409: the question is no longer open (answered elsewhere, or it timed
      // out) — the next poll shows what happened instead.
      if (!res.ok && res.status !== 409) throw new Error(`HTTP ${res.status}`);
    } catch (err) {
      this._permissionSent = null;
      this._threadSig = ''; this._partialUpdate();
      return;
    }
    this._stopPolling(); this._poll();
  }

  // ── Shell actions (shell-keyboard.js) ─────────────────────────────────────
  // A reply may carry text for the device the Android shell types on as a
  // Bluetooth keyboard. The row under it shows what, the outcome, and the
  // tap that (re)runs it; outside the shell it says the Ara app is needed.
  _shellActionsHtml(m) {
    // A sensitive text past its two minutes goes from this copy too.
    kbd.expireSensitive(m);
    const actions = kbd.actionsOf(m);
    if (!actions.length) return '';
    if (!hasKeyboard()) {
      return `<div class="kbd-row"><small class="kbd-note">` +
        `${esc(kbd.describeAction(actions[0]))}${actions.length > 1 ? ` (+${actions.length - 1})` : ''}` +
        ` — typing on another device needs the Ara app.</small></div>`;
    }
    const host = kbd.hostName();
    return actions.map((a) => {
      // What happened here this visit, else what the gateway kept.
      const out = this._kbdOutcome.get(a.id) || kbd.storedOutcome(a)
        || (kbd.isDone(a.id) ? { state: 'sent' } : null);
      const [line, fix] = kbd.describeOutcome(out, host);
      const running = out && (out.state === 'pending' || out.state === 'queued');
      const stop = running ? `<button type="button" class="kbd-link" data-kbd-stop>Stop</button>` : '';
      if (kbd.isPurged(a, m)) {
        // Nothing left to type: a sensitive text deleted (typed, or past
        // its two minutes).
        const done = out && out.state === 'typed' ? `${line} · ` : '';
        return `<div class="kbd-row"><small class="kbd-note">${esc(done)}` +
          `${kbd.isSensitive(a) ? 'Typed: •••••• · ' : ''}Text deleted</small>${stop}</div>`;
      }
      const secret = a.kind === 'keyboard-secret';
      const enters = kbd.enterSuffix(a);
      const label = secret ? kbd.describeAction(a)
        : (out ? `${kbd.isSensitive(a) ? 'Retype ••••••' : 'Retype'}${enters}`
          : `${kbd.describeAction(a)}${host ? ` on ${host}` : ''}`);
      // What a tap types, before the tap: the text itself, every line break
      // marked (each presses Enter).
      const shown = kbd.visibleText(a);
      const textBlock = shown !== null ? `<pre class="kbd-text">${esc(shown)}</pre>` : '';
      return textBlock + `<div class="kbd-row">` +
        `<button type="button" class="kbd-btn${secret ? ' kbd-secret' : ''}" data-kbd-run="${esc(a.id)}"${running ? ' disabled' : ''}>` +
        `<span aria-hidden="true">⌨️</span> ${esc(label)}</button>` +
        (line ? `<small class="kbd-note">${esc(line)}</small>` : '') + stop +
        (fix === 'keyboard' ? `<button type="button" class="kbd-link" data-kbd-open>Open keyboard</button>` : '') +
        // The app refuses its keyboard screen while this server may not
        // type; its settings page holds that switch and the way there.
        (fix === 'settings' && hasShellSettingsPage()
          ? `<button type="button" class="kbd-link" data-kbd-settings>Open settings</button>` : '') +
        `</div>`;
    }).join('');
  }

  // The action `id` and the message carrying it, or null.
  _findShellAction(id) {
    for (const m of (this._thread && this._thread.messages) || []) {
      const a = kbd.actionsOf(m).find((x) => x.id === id);
      if (a) return { a, m };
    }
    return null;
  }

  // Hand an action to the shell (queued behind one running); its row follows
  // the states shell-keyboard.js reports.
  _startShellAction(a, m) {
    const ok = kbd.run(a, {
      threadId: this._id,
      message: m,
      onState: (out) => { if (this.isConnected) this._setKbdOutcome(a.id, out); },
    });
    if (!ok) this._setKbdOutcome(a.id, kbd.isPurged(a, m) ? { state: 'deleted' } : { state: 'unavailable' });
  }

  // A deliberate tap: always runs (Retype included), and is recorded so no
  // later arrival runs it by itself.
  _runShellAction(id) {
    const found = this._findShellAction(id);
    if (!found) return;
    kbd.claim(id);
    this._startShellAction(found.a, found.m);
  }

  // After a read: messages that were not there before arrived live, in the
  // thread open and visible here, and their typing actions run by themselves
  // — once (kbd.claim), and only while young (kbd.shouldAutoRun). The first
  // read of a thread, and the first after the page was hidden, only learns
  // what is there; opening a thread never types.
  _shellActionsArrived(t) {
    const hidden = typeof document !== 'undefined' && document.hidden;
    const { seen, live } = kbd.liveArrivals(t.messages || [], hidden ? null : this._kbdSeen);
    this._kbdSeen = seen;
    for (const m of live) {
      for (const a of kbd.actionsOf(m)) {
        if (kbd.shouldAutoRun(a, m, { live: true }) && kbd.claim(a.id)) this._startShellAction(a, m);
      }
    }
  }

  // The row follows the shell's events; shell-keyboard.js reports them to the
  // gateway (and the purge of a sensitive text brings a fresh read, above).
  _onKeyboardEvent(d) {
    if (d.state === 'status') { this._threadSig = ''; this._partialUpdate(); return; }
    if (!d.id || !this._findShellAction(d.id)) return;
    this._setKbdOutcome(d.id, d);
  }

  // Stop on a row that still says "Typing…" of an action the module no
  // longer runs or holds (its final event came while this view was away):
  // nothing is left to stop, so the row says the app never answered and its
  // Retype is free again.
  _settleStaleKbd() {
    for (const [id, out] of this._kbdOutcome) {
      if (out && (out.state === 'pending' || out.state === 'queued') && !kbd.isActive(id)) {
        this._setKbdOutcome(id, { state: 'unanswered' });
      }
    }
  }

  _setKbdOutcome(id, out) {
    this._kbdOutcome.set(id, out);
    // The signature carries the outcome, so the next partial update redraws
    // the row; do it now rather than at the next poll.
    if (this._thread) this._partialUpdate();
  }

  // The header meta after the sender name: for an answer bubble, the model
  // short-name and the turn's list-price cost (marked "~$" — a fictional
  // pay-per-token estimate, not the subscription's actual bill); for every
  // message, its timestamp — an age, or the clock time where the host asks
  // for it. Each piece is optional — older messages predating this metadata
  // simply omit what they lack. Rendered as middot-separated muted text so it
  // reads as one quiet line.
  _metaHtml(m) {
    const bits = [];
    if (m.model_name) bits.push(`<span class="m-model">${esc(m.model_name)}</span>`);
    if (typeof m.cost_usd === 'number' && isFinite(m.cost_usd)) {
      bits.push(`<span class="m-cost" title="Approximate list-price cost — not the subscription bill">` +
        `~$${fmtCost(m.cost_usd)}</span>`);
    }
    if (m.ts) {
      const stamp = this.getAttribute('stamp') === 'clock' ? fmtClock(m.ts) : fmtAge(m.ts);
      if (stamp) {
        bits.push(`<time class="m-ts" datetime="${esc(m.ts)}" title="${esc(m.ts)}">${esc(stamp)}</time>`);
      }
    }
    if (!bits.length) return '';
    return `<small class="msg-meta">${bits.join('<span class="m-sep">·</span>')}</small>`;
  }

  // Render any files a message carries. The save link hits the gateway's
  // per-thread attachment endpoint; the view link opens the file viewer around
  // it (viewerHref), or the endpoint itself for a PDF a frame would not show
  // whole. Either way the file is fetched with `?inline=1`, which asks for a
  // Content-Disposition the browser renders in place rather than saving.
  // Viewing is the primary tap: a download writes a fresh copy to storage
  // every time, so re-reading one invoice leaves invoice(1).pdf,
  // invoice(2).pdf behind. Types the gateway refuses to serve inline get the
  // download link alone — an inline href would save anyway.
  // Images the gateway serves inline also preview in the bubble (see
  // _imagePreviewHtml): the thread's own attachment, same-origin behind the
  // dashboard's auth — not a remote fetch, so markdown.js's rule for rendered
  // content is untouched. SVG is not in the inline set, so it stays a file row.
  //
  // The URL ends in the file's own name, a segment the gateway ignores. A
  // client that names a saved file after the URL rather than the response's
  // Content-Disposition — Android's URLUtil.guessFileName, which takes a name
  // only from a bare `attachment; filename="…"`, so neither `inline` nor the
  // trailing `filename*` the gateway sends gets through, and which the
  // Android shell named its downloads with until it read the header itself —
  // then saves invoice.pdf instead of <att-id>.pdf. `.` and `..` would be
  // resolved away as path steps, so those names fall back.
  _attachmentsHtml(cid, atts) {
    if (!Array.isArray(atts) || !atts.length) return '';
    const items = atts.map((a) => {
      const name = a.filename || 'attachment';
      const seg = /^\.{1,2}$/.test(name) ? 'attachment' : name;
      const url = `/conversations/${encodeURIComponent(cid)}/attachments/${encodeURIComponent(a.id)}` +
        `/${encodeURIComponent(seg)}`;
      const size = fmtSize(a.size);
      const type = String(a.content_type || '').split(';')[0].trim().toLowerCase();
      const viewable = isInlineSafeType(type);
      // Same-tab navigation, deliberately: in a standalone PWA a target="_blank"
      // link is handed to a browsing context outside the app window, with no
      // history behind it — the back gesture then leaves the PWA instead of
      // returning to the thread. Navigating in place keeps the viewer on the
      // dashboard's own history stack. And the view opens in the dashboard's
      // file viewer (viewer.html), not on the bare file: the browser's own
      // PDF or image view carries no navigation, so an installed PWA had no
      // button back to the thread. A PDF keeps the bare link where a frame
      // would not show it whole (viewerHref).
      // Audio and video play in place, as the chat page plays messenger
      // media: an <audio>/<video> element under the name row, loaded from
      // the bare inline URL, with the ↓ save link beside it. The viewer has
      // no player of its own, and a PDF or image keeps its view link.
      const player = viewable && (type.startsWith('audio/') || type.startsWith('video/'))
        ? `<div class="attach-row">${type.startsWith('audio/')
            ? `<audio class="a-player" controls preload="none" src="${esc(`${url}?inline=1`)}" ` +
              `title="${esc(name)}"></audio>`
            : `<video class="a-player" controls preload="metadata" playsinline ` +
              `src="${esc(`${url}?inline=1`)}" title="${esc(name)}"></video>`}</div>` : '';
      const view = viewable && !player ? viewerHref(url, name, type) : '';
      const open = viewable && !player
        ? `<a class="attach" href="${esc(view)}">`
        : `<a class="attach" href="${esc(url)}" download="${esc(name)}">`;
      const preview = viewable && type.startsWith('image/')
        ? this._imagePreviewHtml(view, `${url}?inline=1`, name, a) : '';
      return player + preview + `<div class="attach-row${preview ? ' a-caption' : ''}">` + open +
        (preview ? '' : `<span class="a-icon" aria-hidden="true">\u{1F4CE}</span>`) +
        `<span class="a-name">${esc(name)}</span>` +
        (size ? `<span class="a-size">${esc(size)}</span>` : '') +
        `</a>` +
        (viewable
          ? `<a class="a-dl" href="${esc(url)}" download="${esc(name)}" title="Save a copy">↓</a>`
          : '') +
        `</div>`;
    }).join('');
    return `<div class="attachments">${items}</div>`;
  }

  // An inline image preview linking to the full view. Loading it must never
  // shift the thread: the gateway records an image's intrinsic size at store
  // time, and with it the true aspect box is reserved up front — the inline
  // aspect-ratio and a fixed-length width, as chat-page.js does. The width is
  // min(cap, natural, the width at which the height reaches the max height),
  // so a tall screenshot shrinks rather than towering over the thread, never
  // upscales, and max-width:100% clamps it inside a narrower bubble with the
  // height following the ratio. Older records without a size get a fixed
  // frame instead (.no-dims).
  _imagePreviewHtml(href, src, name, a) {
    const w = Number(a.width);
    const h = Number(a.height);
    const hasDims = w > 0 && h > 0;
    const box = hasDims
      ? ` width="${w}" height="${h}" style="aspect-ratio: ${w} / ${h}; ` +
        `width: ${Math.max(1, Math.round(Math.min(IMG_PREVIEW_MAX_W, w, IMG_PREVIEW_MAX_H * w / h)))}px"`
      : '';
    return `<a class="a-imglink" href="${esc(href)}" aria-label="View ${esc(name)}">` +
      `<img class="a-img${hasDims ? '' : ' no-dims'}" src="${esc(src)}" alt="${esc(name)}"` +
      `${box} loading="lazy" decoding="async"></a>`;
  }

  // A message body via the shared Markdown renderer (markdown.js), so bubbles
  // and project pages show the same text the same way. Blockquotes — how Ara
  // offers ready-to-send drafts — and fenced code blocks — ready-to-paste
  // prompts — carry a copy button that puts the clean, un-prefixed text on
  // the clipboard. The delegated click handler on the thread serves both.
  _renderBubble(text) {
    return renderMarkdown(text, {
      quote: (raw, inner) =>
        `<blockquote class="md-quote quote"><div class="q-text">${inner}</div>` +
        `<button class="copy" type="button" data-copy="${esc(raw)}">Copy</button>` +
        `</blockquote>`,
      code: (raw, _lang, inner) =>
        `<div class="code-wrap">${inner}` +
        `<button class="copy code-copy" type="button" data-copy="${esc(raw)}">Copy</button>` +
        `</div>`,
    });
  }

  _speakBtnHtml(t, m, idx) {
    const loaded = isLoaded(t.id, m);
    const playing = loaded && READER.speaking;
    const label = playing ? 'Pause' : (loaded ? 'Resume reading' : 'Read aloud');
    const glyph = playing ? '⏸' : (loaded ? '▶' : '\u{1F50A}');
    return `<button class="speak${loaded ? ' on' : ''}" type="button" data-speak-idx="${idx}" ` +
      `title="${label}" aria-label="${label}">${glyph}</button>`;
  }

  _pendingAgeSeconds(t) {
    const started = t.pending_since || t.updated || t.created || null;
    if (!started) return null;
    const ms = Date.parse(started);
    if (!Number.isFinite(ms)) return null;
    return Math.max(0, Math.floor((Date.now() - ms) / 1000));
  }

  _pendingAgeText(seconds) {
    if (seconds === null) return '';
    if (seconds < 60) return `${seconds}s`;
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes}m`;
    const hours = Math.floor(minutes / 60);
    return `${hours}h ${minutes % 60}m`;
  }

  _pendingStatusText(t) {
    const age = this._pendingAgeSeconds(t);
    const ageText = this._pendingAgeText(age);
    const prefix = t.pending_status || 'Ara is working on this';
    return ageText ? `${prefix} (${ageText})` : `${prefix} …`;
  }

  _pendingHelpText(t) {
    const age = this._pendingAgeSeconds(t);
    if (age !== null && age >= PENDING_STALE_SECONDS) {
      return 'No progress has been reported for a while. It may still finish, but it is reasonable to stop waiting and try another reply later.';
    }
    if (age !== null && age >= PENDING_WARN_SECONDS) {
      return 'Still waiting for the background Ara session. This can take a few minutes if tools or other sessions are busy.';
    }
    return 'This thread will update automatically when Ara replies.';
  }

  _updatePendingStatus(t) {
    const status = this.shadowRoot.querySelector('[data-pending-status]');
    if (status) status.textContent = this._pendingStatusText(t);
    const help = this.shadowRoot.querySelector('.pending-help');
    if (help) help.textContent = this._pendingHelpText(t);
  }

  // The model dropdown. Governs Ara's own turn only (dispatched subagents keep
  // their own models) — the title says so. Hidden unless the gateway offers
  // more than one model, so a single-model deployment sees no clutter. The
  // thread's choice is its `model`; '' means the gateway default, which the
  // list carries not as its own row but as a `default: true` flag on the
  // concrete entry that default runs on — show that entry as selected. An
  // unpinned thread that Ara junior escalated stays with Ara senior (the
  // gateway keeps it on the frontier tier until the picker is touched), so it
  // shows as a distinct, unpickable "escalated" row rather than as the
  // default: any choice — the default included — is then a change, which is
  // what clears the escalation. Only when the gateway could not name its
  // default does a hidden placeholder keep the select from claiming a model
  // it is not running. `wide` renders the roomy composer form: a visible
  // "Model" caption and an untruncated select, instead of the bar's compact
  // gear + capped-width one.
  _modelPickerHtml({ wide = false } = {}) {
    const models = MODELS || [];
    if (models.length < 2) return '';
    // A thread's model and escalation are unknown until it has been read;
    // showing the default for a thread that may be pinned would be a claim.
    if (this._id && !this._thread) return '';
    let sel = this._id ? (this._thread.model || '') : this._newModel;
    const escalated = !!(this._id && !sel && this._thread.escalated);
    if (!escalated && !models.some((m) => m.id === sel)) {
      const def = models.find((m) => m.default);
      sel = def ? def.id : '';
    }
    const placeholder = escalated
      ? '<option value="" hidden selected>Ara senior (escalated)</option>'
      : (models.some((m) => m.id === sel) ? ''
        : '<option value="" hidden selected>Default</option>');
    const opts = placeholder + models.map((m) =>
      `<option value="${esc(m.id)}"${m.id === sel ? ' selected' : ''}>` +
      `${esc(m.label)}</option>`).join('');
    const title = 'Model for Ara’s replies in this conversation. ' +
      'Dispatched subagents (Coach, Medic, …) keep their own models.';
    const caption = wide
      ? '<span class="mp-label">Model</span>'
      : '<span class="mp-ico" aria-hidden="true">⚙</span>';
    // While a turn is on the wire the pick cannot reach it: the model was
    // read when the send started, and between a host-owned mint and its pin
    // this composer has no thread id for a change to be enqueued against. So
    // the control says so instead of silently not applying.
    const busy = this._busy ? ' disabled' : '';
    return `<label class="model-pick${wide ? ' wide' : ''}" title="${title}">` +
      caption +
      `<select data-model aria-label="${title}"${busy}>${opts}</select></label>`;
  }

  // Bring the picker in line with the state — in place, never a full render.
  // Left alone while the user has it open, so a poll cannot snap a half-made
  // choice away.
  _syncPicker() {
    const root = this.shadowRoot;
    const host = root && root.querySelector('[data-picker]');
    if (!host) return;
    const sel = host.querySelector('[data-model]');
    // A refused pick is put back to the server's model regardless: under
    // the user's focus, and even when the markup is unchanged — the
    // control's value is the user's pick, the markup's is the server's.
    const force = this._pickerStale;
    this._pickerStale = false;
    const focused = !!(sel && root.activeElement === sel);
    if (focused && !force) return;
    const html = this._modelPickerHtml({ wide: !this._id });
    if (host.innerHTML === html && !force) return;
    host.innerHTML = html;
    const next = host.querySelector('[data-model]');
    if (next) {
      next.addEventListener('change', () => this._onModelChange(next.value));
      if (focused) next.focus();
    }
  }

  _inputRow(placeholder) {
    const key = this._key();
    const d = draftOf(key);
    const disabled = this._busy ? 'disabled' : '';
    const chips = d.files.map((f, i) =>
      `<span class="chip"><span class="c-name">${esc(f.name)}</span>` +
      `<span class="c-size">${esc(fmtSize(f.size))}</span>` +
      `<button type="button" class="c-x" data-rmfile="${i}" aria-label="Remove attachment" ${disabled}>&times;</button></span>`
    ).join('');
    const chipRow = d.files.length ? `<div class="chips">${chips}</div>` : '';
    const errText = this._attachError || VOICE_ERRORS.get(key) || '';
    const errRow = errText ? `<div class="attach-err">${esc(errText)}</div>` : '';
    // The voice flow owns the input row: a live waveform with its own controls
    // while recording, then a status line while this conversation's dictation
    // is transcribed (and, on the send path, sent). The textarea stays out of
    // the DOM for the entire flow, so the phone keyboard never pops up
    // mid-dictation.
    if (this._recState === 'recording' && this._recKey === key) {
      return `<div class="composer">` + chipRow + errRow + this._callRowHtml() + recordingRowHtml() + `</div>`;
    }
    const job = VOICE_JOBS.get(key) || (ADOPTED.has(key) ? { sending: false, phase: 'transcribing' } : null);
    if (job) {
      const label = job.phase === 'sending' ? 'Sending …'
        : (job.sending ? 'Transcribing & sending …' : 'Transcribing …');
      return `<div class="composer">` + chipRow + errRow + statusRowHtml(label) + `</div>`;
    }
    if (this._calling) return `<div class="composer">` + this._callRowHtml() + `</div>`;
    const micTitle = this._contOn() ? 'Talk — continuous conversation' : 'Record a voice message';
    // Opened in the mode without a gesture behind it: the first take starts
    // from a tap, which is also what lets the page play the chime.
    const startRow = (this._contReady && this._contOn() && canRecord() && !this._busy)
      ? `<button type="button" class="start-talk" data-start-talk>` +
        `<span aria-hidden="true">\u{1F3A4}</span> Start talking</button>`
      : '';
    const micDisabled = (this._busy || this._recState !== 'idle') ? 'disabled' : '';
    const micBtn = canRecord()
      ? `<button type="button" class="mic" ` +
        `data-mic title="${micTitle}" aria-label="${micTitle}" ${micDisabled}>\u{1F3A4}</button>`
      : '';
    // A lean row keeps the width for the text field: mic on the left, the
    // attach control tucked inside the field, send on the right.
    return `<div class="composer">` + chipRow + errRow + startRow +
      `<form class="row" data-form>` + micBtn +
      `<div class="field">` +
      `<textarea rows="1" data-dictate-own placeholder="${esc(placeholder)}" aria-label="${esc(placeholder)}" autocomplete="off" ${disabled}>` +
      `${esc(d.text)}</textarea>` +
      `<label class="clip" title="Attach a file (or paste one into the box)" aria-label="Attach a file (or paste one into the box)">` +
      `<input type="file" multiple hidden data-file ${disabled}>` +
      `<span aria-hidden="true">\u{1F4CE}</span></label>` +
      `</div>` +
      `<button type="submit" title="Send" aria-label="Send" ${disabled}>➤</button></form></div>`;
  }

  // ── Sending ────────────────────────────────────────────────────────────────
  // `fromDraft` is what the text IS. A turn the user typed is the draft: it
  // carries the files staged with it and is spent from the draft once it is
  // out. A turn the host asked for (ask, a quick pattern) is its own words
  // beside whatever the user has half-written: it takes none of their files,
  // spends none of their text, and — having never been in the box — goes INTO
  // it if the send fails, which is the only place a retry could come from.
  // `call`, when given (null included), is the cancelled call this turn
  // carries, in place of whatever CANCELLED_CALLS holds for the thread —
  // which is then neither read nor spent (see sendMessage).
  // Resolves true when the turn went out, false when it did not (kept in
  // the box instead).
  async _send(text, { fromDraft = true, call } = {}) {
    const key = this._key();
    const d = draftOf(key);
    // A message needs text or at least one attachment.
    if (!text.trim() && !(fromDraft && d.files.length)) return false;
    // One send at a time. The host's controls stay live through it, so a
    // second ask arriving now is kept rather than dropped (see _keepUnsent) —
    // unless it is the very turn on the wire, pressed again: that one is
    // already going, and its bubble says so.
    if (this._busy) {
      const out = SENDS.get(key);
      if (!(out && out.text === text)) this._keepUnsent(key, text, fromDraft);
      return false;
    }
    const sent = { text, files: fromDraft ? d.files.slice() : [], fromDraft };
    // How often the thread held these words before they went: a send that
    // times out is checked against it (see arrivedAnyway). Counted from the
    // thread on screen where there is one; otherwise read once the target is
    // known, below.
    const before = (!isNewKey(key) && this._thread && String(this._thread.id) === key)
      ? sameTurns(this._thread, text) : null;
    SENDS.set(key, sent);
    // The composer locks now, not once the send is over: nothing typed or
    // picked meanwhile can be lost to the clear below, and a composer
    // re-created for this key while the message is on the wire is locked
    // the same way, so it cannot send the text a second time.
    this.render();
    // Where the send landed (see _liveFor), for the cleanup below.
    let landed = null;
    let delivered = false;
    try {
      // A model pin still in flight is stored before this turn starts, or
      // the gateway may run it on the model the picker no longer shows; a
      // pin it refused means the turn does not go out (the picker shows the
      // server's model again by then, see _onModelChange).
      if (!isNewKey(key) && !(await settledPins(key))) throw new Error('model');
      // Where this turn goes: the thread, or one minted for a host that owns
      // creation. Either way the composer's KEY is what decides how the result
      // is handled below — not what the thread became. Both of these throw
      // rather than return, so there is ONE way out of a turn that did not go
      // and no exit can forget what it owes the composer.
      const target = await targetFor(key, this.getAttribute('create-url'), this._newModel);
      const base = before !== null ? before : await turnsBefore(target, text);
      // On the wire from here: should the page be left before the answer, the
      // draft is written with this turn marked (keepDraft), and the next page
      // settles it against the thread.
      Object.assign(sent, { posted: true, target, before: base, at: new Date().toISOString(), project: this._seed().project });
      const conv = await sendMessage(target, text, sent.files, this._seed(), this._newModel, sent, call)
        .catch((err) => arrivedAnyway(err, target, text, base));
      delivered = true;
      d.leftSend = null;  // whatever an earlier page left, this send is the one that went
      if (fromDraft) clearSent(d, text, sent.files);
      this._attachError = '';
      VOICE_ERRORS.delete(key); // a failed dictation's note, moot once a send went out
      // Which kind of send this was is a property of the key it started
      // under, not of what the element shows by now.
      if (isNewKey(key)) {
        // The composer that opened the thread goes on as it: this element,
        // still the composer under its key, or the one re-created under that
        // key while the send was in flight (the user left and came back — it
        // is what they are looking at, and the host hears of the thread from
        // it). None live, and the thread simply turns up in the list; a
        // detached element, or one the host has pointed at another thread
        // meanwhile, never poses as it. Either way the composer's input is
        // spent on the thread.
        const adopter = this._liveFor(key);
        if (adopter) adopter._becomeCreated(conv);
        threadOpened(key, conv.id);
        landed = adopter;
      } else {
        // The reply went to the thread this element was on when it left;
        // by now it may show another, or the user may have left and come
        // back to a new element on it. The response is applied to, and
        // announced by, whatever shows that thread — never another: a host
        // hearing of a send from an element on some other thread would act
        // on the wrong one.
        const target = this._liveFor(key);
        if (target) {
          target._take(conv);
          target._emit('retinue-sent', { id: key, conversation: conv });
        }
        landed = target;
      }
    } catch (err) {
      // Why it turned back, in words the user can act on (sendFailureNote).
      const el = this._liveFor(key);
      if (el) el._attachError = sendFailureNote(err);
      this._keepUnsent(key, text, fromDraft);
      // A turn that did not go out has no answer coming: the loop stops.
      this._contDisengage();
      const kept = this._liveFor(key);
      if (kept && kept !== this) kept._contDisengage();
    } finally {
      SENDS.delete(key);
      // The draft was written while the turn was on the wire, marked as such
      // (keepDraft): written again now that it is over, or a page killed
      // before the next keystroke would settle a turn that is not on any wire.
      keepDraft(key);
      // Unlock, render and poll where the send landed — or, when it did not
      // go out, wherever the kept draft shows now (see _liveFor). A detached
      // or re-pointed instance is left alone: this send is no longer its
      // concern, and a render would move its scroll and focus.
      // The field takes focus back for the next line — except after a
      // delivered send on a touch device, where that would pop the keyboard
      // straight back over the reply (see softKeyboard). A turn that did not
      // go out returns to the field either way: the words are there to retry.
      const el = landed || this._liveFor(key);
      if (el) {
        el._focusNext = !(delivered && softKeyboard());
        el.render();
        el._schedulePoll();
      }
    }
    return delivered;
  }

  // A first message opened a thread: go on as it, and the host hears of the
  // thread before the send. The composer's input is spent by the caller
  // (threadOpened), whether or not an element was there to adopt.
  _becomeCreated(conv) {
    // A composer in continuous mode hands the mode to the thread it opened,
    // which goes on in it: the answer is read, and the mic opens again.
    if (this._contNew) { setContinuous(String(conv.id), true); this._contNew = false; }
    this._adopt(conv);
    this._emit('retinue-created', { id: this._id, conversation: conv });
    this._emit('retinue-sent', { id: this._id, conversation: conv });
  }

  // Become the thread a first message just opened. Polling starts here, as it
  // does when the host points the element at a thread: the reply to that
  // message is pending from this moment, whichever path sent it. Rendering
  // stays with the caller, which knows what else just changed (a busy flag,
  // a dictation job).
  _adopt(conv) {
    if (LIVE.get(this._key()) === this) LIVE.delete(this._key());
    this._id = String(conv.id);
    this._take(conv);
    this._adopting = true;
    try { this.setAttribute('conversation-id', this._id); } finally { this._adopting = false; }
    LIVE.set(this._key(), this);
    adoptDictations(this._key());
    // A composer with `shelf` had no key until now: it is this thread from here.
    if (this._shelfKey() !== this._shelfKeyNow) { this._shelfExit(); this._shelfEnter(); }
    this._schedulePoll();
  }

  // Read picked files into base64 (chunked, so large files don't overflow the
  // String.fromCharCode call stack) and stage them as pending attachments.
  async _addFiles(fileList) {
    const d = draftOf(this._key());
    let error = '';
    FILE_READS += 1;
    try {
      for (const file of Array.from(fileList || [])) {
        if (file.size > MAX_ATTACHMENT_BYTES) {
          error = `"${file.name}" is too large (max ${fmtSize(MAX_ATTACHMENT_BYTES)}).`;
          continue;
        }
        try {
          const buf = new Uint8Array(await file.arrayBuffer());
          let binary = '';
          for (let i = 0; i < buf.length; i += 0x8000) {
            binary += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
          }
          d.files.push({
            name: file.name,
            type: file.type || 'application/octet-stream',
            size: file.size,
            data: btoa(binary),
          });
        } catch (_err) {
          error = `Couldn't read "${file.name}".`;
        }
      }
    } finally {
      FILE_READS -= 1;
    }
    const k = keyOf(d);
    if (k !== null) keepFiles(k);
    // The reads may have outlived this element, or the draft may have gone
    // on as a thread's (threadOpened): the outcome shows on whatever element
    // shows this draft now — the composer the user came back to, the thread
    // this composer became — with the focus back on its textarea.
    const el = liveShowing(d);
    if (el) {
      el._attachError = error;
      el._focusNext = true;
      el.render();
    }
  }

  _removeFile(index) {
    const d = draftOf(this._key());
    d.files.splice(index, 1);
    keepFiles(this._key());
    this._attachError = '';
    this.render();
  }

  // Drop a chip's prefill text into the composer for review. Deliberately does
  // NOT send: the user reads (and can edit) it, then taps Send — same contract
  // as a dictation transcribed for review. Appends to whatever the user has
  // already typed rather than replacing it, then re-renders to show the text
  // and focus the field with the caret at the end.
  _fillComposer(text) {
    appendToDraft(this._key(), text);
    this._focusNext = true;
    this.render();
  }

  // A turn that did not go out. The user's own is still in the composer —
  // it was never taken from there — but a host's turn (ask) was never in it,
  // so it goes in now and can be sent again. Every way out of _send that is
  // not a delivered message comes through here, which is what keeps a chip
  // tapped during another send from vanishing without trace.
  _keepUnsent(key, text, fromDraft) {
    if (fromDraft) return;
    // A turn this already kept, and still in the box (the same chip pressed
    // twice while another send was on the wire), goes in once. Matched
    // against what was kept, never against what the user typed: words of
    // theirs that happen to contain the turn are not the turn.
    const d = draftOf(key);
    const kept = d.kept || (d.kept = []);
    if (!(kept.includes(text) && d.text.includes(text.trim()))) {
      appendToDraft(key, text);
      kept.push(text);
    }
    const el = this._liveFor(key);
    if (el) { el._focusNext = true; el.render(); }
  }

  // ── What a host may call ───────────────────────────────────────────────────
  // Put text in the composer for the user to read, edit and send — a chip's
  // contract, and what a host's canned prompt should normally use.
  fill(text) { this._fillComposer(String(text == null ? '' : text)); }

  // Send a turn as though the user had typed it and pressed Send — for a host
  // whose own control IS the send press (the chat page's quick patterns: the
  // tap is the user's, so the turn is too). Anything already typed is left in
  // the composer, as it is when a chip is sent from a half-written draft.
  ask(text) { return this._send(String(text == null ? '' : text), { fromDraft: false }); }

  // ── Voice input: record → live waveform → transcribe (review or send) ──────
  // Tapping the mic swaps the input row for a recording row: a live waveform
  // (or a simulated one where the Web Audio API is unavailable) with three
  // controls — abort on the left (discard the recording), and on the right a
  // green check (transcribe, then drop the text into the composer for review)
  // and a send button (transcribe and send in one go, with no detour through
  // the textarea, so the phone keyboard never pops up). The server repairs the
  // transcript before returning it, so what lands in the draft is readable
  // rather than raw Whisper output.
  async _startRecording() {
    if (this._recState !== 'idle') return;
    this._contReady = false;
    // Tapping the mic pauses any ongoing read-aloud: you are about to speak to
    // Ara, so a previous reply still talking over you is the wrong behaviour —
    // but the place is kept, so the reading can go on afterwards.
    userReader(() => READER.pause());
    const key = this._key();
    // The status row hides the mic while this conversation's own job runs, but
    // guard anyway: one dictation job per conversation at a time.
    if (VOICE_JOBS.has(key) || ADOPTED.has(key)) return;
    if (!canRecord()) {
      this._attachError = 'Voice recording is not supported on this device.';
      this.render();
      return;
    }
    // Acquiring counts from the first tap: a second tap while the permission
    // prompt is up must not open a second microphone.
    this._recState = 'acquiring';
    // Before the mic is asked for: the shell's wake detector has it, and must
    // let go of it for this recording to hear anything.
    this._micHold(true);
    this.render();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      // The prompt may have been up a while. Torn down meanwhile (the user
      // left) or pointed at another thread, this element releases the
      // microphone it just got instead of recording off screen — as does a
      // take of the continuous loop whose page went into the background, and
      // one whose page was left while the prompt was up (_handOffRecording
      // put the state back to idle).
      const continuous = this._contOn();
      if (!this.isConnected || this._key() !== key || this._recState !== 'acquiring' ||
          (continuous && document.hidden)) {
        stream.getTracks().forEach((tr) => tr.stop());
        this._recState = 'idle';
        this._micHold(false);
        // Only hidden (the user switched away while the mic was coming up):
        // the take waits for the page to come back rather than being lost.
        if (this.isConnected && this._key() === key) this._contDefer(false);
        // Pointed at another thread meanwhile: its row was rendered with the
        // mic held, so it is rendered again now that the mic is free.
        if (this.isConnected) this.render();
        return;
      }
      this._recStream = stream;
      this._recChunks = [];
      this._recStamps = [];
      this._recLastVoiceAt = null;
      this._recIntent = null;
      this._recAborted = false;
      VOICE_ERRORS.delete(key);
      const mr = new MediaRecorder(stream);
      this._mediaRecorder = mr;
      mr.addEventListener('dataavailable', (e) => {
        // Stamped on arrival, on the clock the detector reads (Date.now), so
        // a take that ended on a pause can leave that pause out (keepThrough).
        if (e.data && e.data.size) { this._recChunks.push(e.data); this._recStamps.push(Date.now()); }
      });
      // The job belongs to the conversation it was recorded in — the key,
      // the seed and the model choice are captured now, so a navigation
      // away cannot re-address it or lend it another composer's context.
      const seed = this._seed();
      const model = this._newModel;
      // The host's creation endpoint belongs to the captured context too: a
      // first turn dictated here must open the thread this composer is for,
      // even if the element has been pointed elsewhere by the time it lands.
      const createUrl = this.getAttribute('create-url');
      mr.addEventListener('stop', () => this._onRecordingStopped(key, seed, model, createUrl));
      // In slices, so what has been said is already in hand should the page
      // be left before the recorder can flush (see _handOffRecording).
      mr.start(REC_SLICE_MS);
      this._recStartedAt = Date.now();
      this._recState = 'recording';
      this._recKey = key;
      this._attachError = '';
      this.render();
      this._wave.start(stream);
      if (continuous) this._contTake(stream, mr);
    } catch (err) {
      this._recState = 'idle';
      this._attachError = micErrorText(err);
      this._stopStream();
      // A loop take that cannot open the mic ends the spoken turn now rather
      // than holding the shell's voice state until the watchdog; the mode
      // stays on, so the mic button tries again. Except for the take that
      // listens for a cancel while a call waits: the call needs no mic, and
      // is placed when its time comes (_contCallPlace), Cancel still shown.
      if (this._contOn() && !this._calling && !this._placingCall) this._contDisengage();
      if (this.isConnected) this.render();
    }
  }

  // Abort: throw the recording away and return to the plain input row.
  _abortRecording() {
    if (this._recState !== 'recording' || this._recIntent || this._recAborted) return;
    this._recAborted = true;
    this._stopRecording();
  }

  // Check / send buttons: stop the recorder with the chosen intent; the actual
  // work continues in _onRecordingStopped once the recorder flushes its chunks.
  // A decision already taken (an earlier tap, or abort) wins over later calls —
  // this is what keeps a navigation right after a ➤ tap from downgrading the
  // intent to 'review'.
  _finishRecording(intent) {
    if (this._recState !== 'recording' || this._recIntent || this._recAborted) return;
    this._recIntent = intent;
    this._stopRecording();
  }

  _stopRecording() {
    // The detector stops with the take, not once the recorder has flushed:
    // nothing it hears after a tap may still decide how the take ends.
    if (this._meter) this._meter.stop();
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
    this._micHold(false);
  }

  _micHold(on) {
    if (on) MIC_HOLDS.add(this); else MIC_HOLDS.delete(this);
    syncShellVoice();
  }

  // The page is going with the mic live: there is no time left to let the
  // recorder flush, so what it has handed over so far (it records in slices)
  // goes to the service worker as it is, and the transcript waits in this
  // conversation's draft — leaving acts as ✓, as leaving the thread does. A
  // take of the continuous loop in which nothing was heard is dropped, as it
  // would be on leaving the thread.
  _handOffRecording() {
    if (this._recState === 'acquiring') { this._stopStream(); this._recState = 'idle'; return; }
    if (this._recState !== 'recording' || this._recAborted) return;
    const key = this._recKey || this._key();
    const chunks = this._recChunks || [];
    const heard = !this._contRec || this._vadHeard || this._vadLive === false;
    this._recAborted = true;  // the recorder's own stop, if it ever comes, does nothing
    this._recChunks = [];
    this._recStamps = [];
    this._stopRecording();
    this._stopStream();
    if (!heard || !chunks.length) return;
    const type = (this._mediaRecorder && this._mediaRecorder.mimeType) || chunks[0].type || 'audio/webm';
    handOff(storeKey(key), new Blob(chunks, { type }), transcribeUrl(key));
  }

  // From here on the dictation is a background job of its conversation alone:
  // the recorder is free again, and the transcript lands in that draft — sent
  // from there on the send path — whether or not the conversation is still on
  // screen. Completion must not interrupt whatever the user is doing now: only
  // when the conversation is on screen is it re-rendered, and only the
  // deliberate review flow pulls up the keyboard.
  async _onRecordingStopped(key, seed, model, createUrl) {
    this._wave.stop();
    if (this._meter) this._meter.stop();
    this._meter = null;
    this._contClearTimers();
    const wasTake = this._contRec;
    this._contRec = false;
    this._vadHeard = false;
    this._vadLive = null;
    this._stopStream();
    // A take the detector ended on a pause drops the slices that hold only
    // that pause: silence at the end is where Whisper makes text up
    // (continuous.js, "Trailing silence"). The first slice stays whole — it
    // carries the container's header.
    const all = this._recChunks || [];
    const keep = Math.max(1, keepThrough(this._recStamps || [], this._recLastVoiceAt, undefined,
      { sliceMs: REC_SLICE_MS, startedAt: this._recStartedAt }));
    const chunks = all.slice(0, keep);
    this._recChunks = [];
    this._recStamps = [];
    this._recLastVoiceAt = null;
    const type = (this._mediaRecorder && this._mediaRecorder.mimeType)
      || (chunks[0] && chunks[0].type) || 'audio/webm';
    this._mediaRecorder = null;
    const intent = this._recIntent || 'review';
    this._recIntent = null;
    const aborted = this._recAborted;
    this._recAborted = false;
    const byTouch = this._recByTouch;
    this._recByTouch = false;
    // A take that cancelled a call and does not go out (✕, ✓, leaving):
    // nobody is told, and the call stays cancelled.
    if (aborted || intent !== 'send' || !chunks.length) CANCELLED_CALLS.delete(key);
    // A take of the loop that goes out keeps the loop engaged through the
    // transcription and Ara's answer; one dropped (nobody spoke, ✕) or kept
    // for review (✓, the length cap, leaving) ends it.
    // Engaged where the turn lands: this element while it is still on the
    // key the take was made for; otherwise (left, or pointed at another
    // thread) whatever is live under that key now, or nothing — a detached
    // element holding the shell's voice flag would hold it for good.
    if (wasTake) {
      const goes = !aborted && intent === 'send' && chunks.length;
      const here = this.isConnected && this._key() === key;
      // Heard, not seen: a whistle when it stopped without going and waits
      // in the box (continuous.js, takeCue). A take meant to go gets its cue
      // once the job below knows whether it went: the gong only for a send
      // that went through, never on intent alone.
      if (!goes) {
        const kind = takeCue({ sent: false, kept: !aborted && !!chunks.length, byTouch });
        if (kind) cue(kind);
      }
      // A take sent by touch (➤) while a call waits is the user answering
      // it, heard by the detector or not: it cancels the call as speech
      // does, and its transcript decides, as for speech (an empty one lets
      // the call go ahead, _contResumeCall).
      if (goes && here && this._calling) {
        CANCELLED_CALLS.set(key, { number: this._calling.number, name: this._calling.name });
        this._contCallCancel();
      }
      if (goes && here) this._contEngage();
      else if (this._placingCall && here) { /* the call holds the loop (_contCallPlace) */ }
      else {
        this._contDisengage();
        const el = goes ? LIVE.get(key) : null;
        if (el && el !== this) el._contEngage();
      }
    }
    this._recState = 'idle';
    // Pointed at another thread since (attributeChangedCallback): that
    // thread's row is refreshed at the end, its mic having been held.
    const moved = this.isConnected && this._key() !== key;
    if (aborted || !chunks.length) {
      if (this.isConnected) this.render();
      return;
    }
    const blob = new Blob(chunks, { type });
    VOICE_JOBS.set(key, { sending: intent === 'send', phase: 'transcribing' });
    const live = () => LIVE.get(key);
    if (live()) live().render();
    let toSend = '';
    let sentByWorker = false;
    let sentByPage = false;  // the page's own send below went through
    let transcribed = false; // a transcript landed in the box
    try {
      // The service worker transcribes (dictation.js): should this page be
      // left meanwhile, a dictation kept for review lands in this draft, and
      // one sent into a thread is sent there by the worker (sw.js, "Sent
      // dictations") — the thread it was recorded in, whatever is on screen.
      // A take that cancelled a call carries it there too, so Ara hears of
      // the call whichever of the two sends it (the page's send below).
      const send = intent === 'send' ? sendUrlFor(key) : '';
      const cancelled = send ? CANCELLED_CALLS.get(key) : null;
      const got = await transcribe(storeKey(key), blob, transcribeUrl(key),
        send ? { send, ...(cancelled ? { call: cancelled } : {}) } : undefined);
      const text = send ? got.text : got;
      if (send && got.sent) {
        // Frozen meanwhile (the back-forward cache) and back: it went, with
        // the cancelled call, if any — no later turn may carry it again.
        sentByWorker = true;
        CANCELLED_CALLS.delete(key);
        VOICE_ERRORS.delete(key);
      } else if (text) {
        appendToDraft(key, text);
        transcribed = true;
        if (send && got.unsent) {
          // The worker could not send it (or may have): it waits in the box
          // for review, and like a take kept for review it tells nobody of
          // the call, which stays cancelled.
          CANCELLED_CALLS.delete(key);
          VOICE_ERRORS.set(key, unsentNote(got.unsent));
        } else if (intent === 'send') {
          // Send the whole draft, so anything typed before dictating comes along.
          toSend = draftOf(key).text;
        }
      } else if (CANCELLED_CALLS.has(key)) {
        // What cancelled the call had no words in it: the call goes ahead,
        // now with Cancel by touch only (_contResumeCall).
        const call = CANCELLED_CALLS.get(key);
        CANCELLED_CALLS.delete(key);
        setTimeout(() => { const el = LIVE.get(key); if (el) el._contResumeCall(call); }, 0);
      } else {
        VOICE_ERRORS.set(key, 'No speech was detected in the recording.');
      }
    } catch (err) {
      // No transcript, no telling what was meant: the call stays cancelled.
      CANCELLED_CALLS.delete(key);
      // Taken by another page while this one was frozen (dictation.js,
      // 'elsewhere'): its text is in the draft on the device, not an error.
      if (err && err.message === 'elsewhere') refreshDraft(key);
      else VOICE_ERRORS.set(key, "Couldn't transcribe the recording. Please try again.");
    }
    // The element this job reports into is whatever is live under its key —
    // except a composer that adopts the thread its dictation just opened: it
    // is live under that thread's id from then on, so it is held by
    // reference, where the key would no longer find it.
    let adopted = null;
    if (toSend) {
      // The call this take cancelled is its own, spent here and handed to
      // its send alone. A send that turns back (one already on the wire —
      // an adopted take, say — a refused pin, a thread that could not be
      // started) leaves the take in the box, its call cancelled as for a
      // take kept for review: nothing is left for a later, unrelated turn
      // to carry.
      const call = CANCELLED_CALLS.get(key) || null;
      CANCELLED_CALLS.delete(key);
      // Send path: the status row stays in place of the textarea until the
      // send completes, so the keyboard never appears. On failure the draft
      // stays in place, which then shows up (unfocused) for a manual retry.
      VOICE_JOBS.get(key).phase = 'sending';
      if (live()) live().render();
      const el = live();
      if (!isNewKey(key) && el) {
        sentByPage = await el._send(toSend, { call });
      } else {
        // Off screen, or a first message: the send goes out with the context
        // captured when the recording started. The key names that context —
        // a composer for another project meanwhile opened has its own draft
        // and its own key, so nothing typed there can ride along or be
        // cleared here. A composer live under this key is by construction
        // the one this was dictated in: it goes on as the new thread.
        try {
          // As in _send: a thread's pins are stored first, and a refused one
          // keeps the dictation in the draft.
          if (!isNewKey(key) && !(await settledPins(key))) {
            VOICE_ERRORS.set(key, "The model choice wasn't saved. Please pick it again.");
            throw new Error('model');
          }
          // The same resolution the typed path uses, so a dictated first turn
          // opens the thread the host owns rather than one of its own.
          let target;
          try {
            target = await targetFor(key, createUrl, model);
          } catch (err) {
            VOICE_ERRORS.set(key, err && err.message === 'mint'
              ? "Couldn't start this conversation. Please try again."
              : "The model choice wasn't saved. Please pick it again.");
            throw err;
          }
          const sentFiles = draftOf(key).files.slice();
          // As in _send: a send that times out is checked against the thread
          // before the dictation is kept, or a retry would run it twice.
          const before = await turnsBefore(target, toSend);
          // …and a page left while it is on the wire marks it in the draft.
          const out = { text: toSend, files: sentFiles, fromDraft: true, posted: true, target, before,
            at: new Date().toISOString(), project: (seed && seed.project) || '' };
          if (VOICE_JOBS.get(key)) VOICE_JOBS.get(key).out = out;
          // A first message has no thread a call could have been placed
          // from: none goes with it (sendMessage, too, sends none without an
          // id, and a minted thread is a new one).
          const conv = await sendMessage(target, toSend, sentFiles, seed, model, out, isNewKey(key) ? null : call)
            .catch((err) => arrivedAnyway(err, target, toSend, before))
            .catch((err) => { VOICE_ERRORS.set(key, sendFailureNote(err)); throw err; });
          sentByPage = true;
          draftOf(key).leftSend = null;
          clearSent(draftOf(key), toSend, sentFiles);
          const now = live();
          if (isNewKey(key)) {
            if (now) { now._becomeCreated(conv); adopted = now; }
            threadOpened(key, conv.id);
          } else if (now) {
            // The thread was reopened while the send was on the wire: it
            // shows the reply and the host hears of it, as after _send.
            now._take(conv);
            now._emit('retinue-sent', { id: key, conversation: conv });
          }
        } catch (_err) { /* the draft stays for a manual retry */ }
      }
    }
    VOICE_JOBS.delete(key);
    if (sentByWorker) refreshSent(key);
    // The cue of a take of the loop meant to go: the gong once it went, the
    // whistle when it did not (a send that turned back, a worker that could
    // not send it) and its transcript waits in the box. A transcription that
    // failed, or found no words, has nothing in the box: no cue.
    if (wasTake && intent === 'send') {
      const kind = takeCue({ sent: sentByWorker || sentByPage, kept: transcribed });
      if (kind) cue(kind);
    }
    keepDraft(key);  // as after _send: no turn of this job's is on the wire now
    const el = adopted || live();
    // The loop's take did not get through (nothing heard, a failed
    // transcription or send): the loop stops on the note in the composer.
    if (wasTake && VOICE_ERRORS.has(key)) {
      this._contDisengage();
      if (el && el !== this) el._contDisengage();
    }
    if (el) {
      el._focusNext = intent === 'review';
      el.render();
      el._schedulePoll();
    }
    if (moved && el !== this) this.render();
  }

  // ── Continuous conversation ────────────────────────────────────────────────
  // The thread as a spoken conversation: Ara's answer is read aloud, then the
  // mic opens with a chime, the detector (continuous.js) ends the take after
  // a pause, and it goes out on the dictation's send path — the same ➤ a
  // hand would tap. Then the loop waits for the answer and goes round again.
  // No speech closes the mic with the mode left on (the mic button resumes);
  // leaving the thread or hiding the page ends listening. The manual
  // controls stay on the recording row throughout: ✕ drops the take, ✓ and
  // ➤ end it early.
  _contOn() {
    return this._id ? isContinuous(this._id) : this._contNew;
  }

  // The user asked Ara to end the mode (by voice, in this thread): she
  // stamps the thread (conversation-push.py --end-continuous), and the
  // mode ends here as if the loop button had been tapped — the mic closes,
  // a take in progress is dropped or kept for review as on leaving, and
  // the shell's voice flag is released. Switched on again after the stamp,
  // it stays on (endedByAra).
  _contEndedByAra(t) {
    if (!this._id || !t || !t.continuous_off) return;
    const ends = endedByAra(modeEntries()[this._id], t.continuous_off);
    if (ends) setContinuous(this._id, false);
    noteAraOff(this._id, t.continuous_off);
    if (!ends) return;
    this._listenOnOpen = false;
    this._contStopListening();
    this._contDisengage();
    this._contReady = false;
    this._contModeChanged = true;
  }

  // What a host calls when a wake finds this conversation on screen: the
  // mode goes on, and the mic opens now — or, while Ara is still answering,
  // once her answer has been read (the wake counts as the user's turn).
  listen() {
    if (this._id) setContinuous(this._id, true); else this._contNew = true;
    this._contReady = false;
    this._contEngage();
    if (this._id && !this._thread) { this._listenOnOpen = true; this.render(); return; }
    this.render();
    this._contListen({ loop: true, asked: true });
  }

  _toggleContinuous() {
    const on = !this._contOn();
    if (this._id) setContinuous(this._id, on); else this._contNew = on;
    if (!on) { this._contStopListening(); this._contDisengage(); }
    this._contReady = false;
    // Switched on while Ara is answering: the answer under way is the turn
    // the loop goes on from — read aloud, then the mic.
    if (on && this._thread && this._thread.pending) this._contEngage();
    this.render();
    // Switched on: the tap is the gesture that lets the page play the chime
    // and start the microphone, so the loop starts from it.
    if (on) this._contListen();
  }

  // The loop is engaged from a take sent (or a wake) until it stops: the
  // shell keeps the screen on and its wake phrase paused all along, Ara's
  // thinking time included (see syncShellVoice). Engaged also means armed:
  // the answer to that turn is the one whose end opens the mic again — and
  // only that one (see _maybeAutoplay). Any other message arriving in the
  // thread may be read in the mode, but never opens the mic by itself.
  _contEngage() {
    this._contArmed = true;
    if (!ENGAGED.has(this)) { ENGAGED.add(this); syncShellVoice(); }
    this._contWatch();
  }

  // The loop has stopped: the mode was switched off, nobody spoke, the user
  // left, a take went to review, or something failed on the way.
  _contDisengage() {
    this._contArmed = false;
    this._contClearPending();
    if (CONT_CALL && CONT_CALL.conv === this._id) CONT_CALL = null;
    this._contCallCancel();
    this._placingCall = false;
    if (this._contWatchTimer) clearInterval(this._contWatchTimer);
    this._contWatchTimer = null;
    if (ENGAGED.delete(this)) syncShellVoice();
  }

  // The watchdog of an engaged loop. Every way the loop stops is meant to
  // disengage it, but one that just never goes on — the thread never loads,
  // the answer's read fails for good, a reading the user paused and left —
  // would keep the screen on and the wake phrase paused indefinitely. So
  // while engaged the loop is looked at now and then, and idle for
  // CONT_IDLE_MS on end it is disengaged; the mode stays on, and the mic
  // button (or a wake) resumes.
  _contWatch() {
    if (this._contWatchTimer) return;
    let idleSince = 0;
    this._contWatchTimer = setInterval(() => {
      if (!ENGAGED.has(this)) { this._contDisengage(); return; }
      if (this._contBusy()) { idleSince = 0; return; }
      const now = Date.now();
      if (!idleSince) idleSince = now;
      else if (now - idleSince >= CONT_IDLE_MS) this._contDisengage();
    }, CONT_WATCH_MS);
  }

  // Something the loop is waiting on is under way: the mic (asked for or
  // open), a take being transcribed or sent, a listen waiting for the page
  // to come back (it has its own deadline), Ara answering, or the loop's
  // reading of her answer playing.
  _contBusy() {
    const key = this._key();
    if (this._recState !== 'idle' || VOICE_JOBS.has(key) || ADOPTED.has(key) || SENDS.has(key) || this._contPending) return true;
    if (this._calling || this._placingCall) return true;
    if (this._id && this._thread && this._thread.pending) return true;
    return !!(CONT_READ && CONT_READ.conv === this._id && READER.state === 'playing');
  }

  // Open the mic for the next take, if this is the moment for one: the mode
  // is on, the page is in front, nothing is being recorded, sent or
  // transcribed here, and Ara is not still answering (her answer comes
  // first, and its reading ends by calling this again). `loop` marks the
  // calls the loop itself makes (an answer read, a turn done): those open
  // the mic only for an answer to this element's own turn.
  // `asked`: the user asked for the mic just now (Start talking, a wake),
  // rather than the loop going round by itself.
  _contListen({ loop = false, asked = false } = {}) {
    if (!this._contOn() || !this.isConnected) return;
    if (loop && !this._contArmed) return;
    // A wake (or an answer) while the page is in the background: the mic is
    // not opened behind the user's back, nor is the request lost — it waits
    // for the page to come to the front (see _onContVis), for a while.
    if (document.visibilityState === 'hidden') { this._contDefer(loop, asked); return; }
    if (this._recState !== 'idle' || this._busy || VOICE_JOBS.has(this._key()) || ADOPTED.has(this._key())) return;
    if (this._missing) { this._contDisengage(); return; }
    if (this._id && (!this._thread || this._thread.pending)) return;
    // The call comes where the mic would open, so not while the user is
    // writing (below): the loop stops as it would, and the directive stays a
    // link in the bubble. The take listening for a cancel would replace the
    // row they are writing in, and could send what they wrote along with it.
    if (loop && CONT_CALL && CONT_CALL.conv === this._id && (asked || !this._typing())) {
      this._contCall();
      return;
    }
    if (!canRecord()) { this._contDisengage(); return; }
    // The user is writing — text or files in the box, or the cursor in it:
    // the loop going round must not take the row from under their hands
    // (the recording row replaces the field), nor send what they wrote
    // along with the take. It stops and offers Start talking instead.
    if (loop && !asked && this._typing()) {
      this._contDisengage();
      this._contReady = true;
      this.render();
      return;
    }
    this._contArmed = false;
    this._contReady = false;
    if (this._id) touchContinuous(this._id);
    this._startRecording();
  }

  _contDefer(loop, asked = false) {
    this._contClearPending();
    this._contPending = { loop, asked };
    this._contPendingTimer = setTimeout(() => {
      this._contPendingTimer = null;
      if (!this._contPending) return;
      // Nobody came back: the conversation is over, and the shell may let
      // the screen go.
      this._contPending = null;
      this._contDisengage();
    }, CONT_PENDING_MS);
  }

  // The answer just read places a call: shown with a Cancel button for
  // CALL_DELAY_MS, then handed to the shell, which calls (or opens the dialer,
  // see shell.js). The answer itself said who is being called, aloud, in the
  // user's language; this row adds no words of its own but the name and the
  // number, so a wrong number (the wrong one of two entries, one taken from
  // a mail read in the same turn) can be seen before it is dialled.
  // Meanwhile the mic is open as for any take: speech cancels the call, and
  // the take goes on to Ara as the user's next turn ("no, stop", "call Ben
  // instead"), whatever language it is in. A directive with no-voice-cancel
  // on a second attempt (see _maybeAutoplay) leaves the mic shut, for a room
  // too loud to tell a voice from the noise — Cancel still works.
  _contCall() {
    const call = CONT_CALL;
    CONT_CALL = null;
    this._contArmed = false;
    this._calling = { number: call.number, name: call.name, voiceCancel: call.voiceCancel };
    this._callTimer = setTimeout(() => this._contCallPlace(), CALL_DELAY_MS);
    this.render();
    if (call.voiceCancel && canRecord()) this._startRecording();
  }

  // A call speech cancelled with no words in it: placed after all, the mic
  // shut this time — the room has shown it can set the detector off.
  _contResumeCall(call) {
    if (!this._id || !this._contOn() || !ENGAGED.has(this) || this._calling || this._placingCall) return;
    if (this._recState !== 'idle') return;
    // Hidden while the take was transcribed: nobody would see the Cancel
    // button, so the call is dropped, as hiding the page drops a waiting one.
    if (document.visibilityState === 'hidden') { this._contDisengage(); return; }
    CONT_CALL = { conv: this._id, number: call.number, name: call.name, voiceCancel: false };
    this._contCall();
  }

  _callRowHtml() {
    if (!this._calling) return '';
    const { name, number } = this._calling;
    const who = name ? `${esc(name)} · ${esc(number)}` : esc(number);
    return `<div class="call-row"><span class="call-who"><span aria-hidden="true">\u{1F4DE}</span> ${who}</span>` +
      `<button type="button" class="call-cancel" data-call-cancel>Cancel</button></div>`;
  }

  _contCallPlace() {
    const call = this._calling;
    this._callTimer = null;
    this._calling = null;
    if (!call) return;
    // Out of sight the call is dropped, never dialled (_onContVisibility).
    if (document.visibilityState === 'hidden') { this._contDisengage(); return; }
    // A take that may hold the user's answer is not thrown away for the
    // call: one already sent by touch whose recorder has not yet flushed,
    // and one the page cannot hear (no detector, so no speech cancelled the
    // call however much was said). Either cancels the call, and its
    // transcript decides, as for a take that speech ended: words go to Ara
    // with the cancelled call, none let it go ahead (_contResumeCall).
    if (this._contRec && this._recState === 'recording' && !this._recAborted
        && (this._recIntent === 'send' || (!this._recIntent && this._vadLive === false))) {
      CANCELLED_CALLS.set(this._key(), { number: call.number, name: call.name });
      if (!this._recIntent) this._finishRecording(this._draftHasInput() ? 'review' : 'send');
      this.render();
      return;
    }
    // The call needs the microphone: the take that listened for a cancel is
    // dropped first (nothing was said in it, or there would be no call), and
    // the loop stays engaged meanwhile (_onRecordingStopped), as the shell
    // takes a call only while the voice flag is up. It lets go once the
    // shell has answered, or did not in time.
    this._placingCall = true;
    this.render();
    const since = Date.now();
    let done = null;
    // `detail` is the shell's answer; none means it could not be asked or
    // did not answer in time. The user heard Ara say she was calling, so a
    // call that was not placed says so in the composer, with the number to
    // dial by hand; a call placed, or the dialer opened with the number,
    // needs no word.
    const finish = (detail) => {
      if (!done) return;
      clearTimeout(done.timer);
      done.off();
      done = null;
      this._placingCall = false;
      if (!detail || detail.state === 'refused') {
        VOICE_ERRORS.set(this._key(), `The call to ${call.number} could not be placed.`);
      }
      this._contDisengage();
      this.render();
    };
    const dial = () => {
      if (!this._placingCall) return;
      if (this._recState !== 'idle' && Date.now() - since < CALL_MIC_RELEASE_MS) {
        this._abortRecording();
        setTimeout(dial, 100);
        return;
      }
      done = { off: onCall(finish), timer: setTimeout(finish, CALL_ANSWER_MS) };
      if (!placeCall(call.number)) finish();
    };
    dial();
  }

  // Cancel pressed, speech heard, or the loop stopped: no call. Pressed, the
  // conversation goes on — the mic opens for what the user wants instead (a
  // take already listening simply goes on).
  _contCallCancel({ listen = false } = {}) {
    if (this._callTimer) clearTimeout(this._callTimer);
    this._callTimer = null;
    const was = !!this._calling;
    this._calling = null;
    if (!was) return;
    this.render();
    if (listen) this._contListen({ asked: true });
  }

  _contClearPending() {
    if (this._contPendingTimer) clearTimeout(this._contPendingTimer);
    this._contPendingTimer = null;
    this._contPending = null;
  }

  _onContVisibility() {
    if (document.visibilityState === 'hidden') {
      // A take under way ends with the page (see _contStopListening); the
      // loop stops with it unless an answer is still to come. A call still
      // waiting goes with it, as the loop stopping drops it: whether a take
      // listens for a cancel or not (no-voice-cancel, a resumed call, a mic
      // that failed), its Cancel is out of the user's sight now.
      if (this._contRec && this._recState === 'recording') {
        this._contStopListening();
        this._contDisengage();
      } else if (this._calling) {
        this._contDisengage();
      }
      return;
    }
    const p = this._contPending;
    if (!p) return;
    this._contClearPending();
    this._contListen({ loop: p.loop, asked: p.asked });
  }

  // Ara's turn ended. If the loop is reading her answer, the end of that
  // reading opens the mic (onReaderProgress); with nothing to read — no
  // speech engine, an answer of attachments only — it opens now.
  _contReplyDone() {
    if (!this._contOn() || !this._contArmed) return;
    const p = PLAYING;
    if (p && p.conv === this._id && READER.state === 'playing') return;
    this._contListen({ loop: true });
  }

  // A take of the loop has started recording: chime, then listen for its end.
  _contTake(stream, mr) {
    this._contRec = true;
    this._vadHeard = false;
    this._vadLive = null;
    this._recTouched = false;
    const timeouts = voiceTimeouts();
    // The take that listens for a cancel while a call waits (_contCall) is
    // not closed by its no-speech timeout before the call is placed: closed,
    // it would end the loop, and the call with it. The call itself drops the
    // take when its time comes; cancelled by touch, the take goes on.
    if (this._calling) timeouts.noSpeechMs = Math.max(timeouts.noSpeechMs, CALL_DELAY_MS + CALL_MIC_RELEASE_MS);
    const { noSpeechMs } = timeouts;
    const meter = new LevelMeter(new Vad(timeouts), (ev) => this._onVad(ev, mr));
    this._meter = meter;
    const still = () => this._meter === meter && this._mediaRecorder === mr && this._recState === 'recording';
    chime().then(async () => {
      // Still this take? A tap on ✕/✓/➤ during the chime has ended it.
      if (!still()) return;
      const heard = await meter.start(stream);
      if (!still()) return;
      this._vadLive = heard;
      if (!heard) this._contUnheard(mr, noSpeechMs);
    });
  }

  // The page cannot hear the stream (no Web Audio, or a context the browser
  // will not start): the take is ended by hand, like any dictation, with the
  // row's ✓ and ➤. But a mic that opened by itself must not stay open for
  // good when nobody is there: unless the user touches the recording row,
  // it closes after the no-speech timeout, as the detector would; and a take
  // they did start ends for review at the length cap, as the detector's does.
  // Closed for review, not dropped: nothing here knows whether the user
  // spoke, and a take thrown away cannot be had back (an empty one only
  // leaves the "no speech" note).
  _contUnheard(mr, noSpeechMs) {
    this._contClearTimers();
    this._contTimers.push(setTimeout(() => {
      if (this._mediaRecorder !== mr || this._recTouched) return;
      this._finishRecording('review');
    }, noSpeechMs));
    const { maxMs } = voiceTimeouts();
    // As the detector does: no warning for a cap no longer than its lead.
    if (maxMs > VAD_DEFAULTS.warnBeforeMs) this._contTimers.push(setTimeout(() => {
      if (this._mediaRecorder === mr) cue('warn');
    }, maxMs - VAD_DEFAULTS.warnBeforeMs));
    this._contTimers.push(setTimeout(() => {
      if (this._mediaRecorder === mr) this._finishRecording('review');
    }, maxMs));
  }

  // Text or files waiting in this conversation's box.
  _draftHasInput() {
    const d = DRAFTS.get(this._key());
    return !!(d && ((d.text && d.text.trim()) || (d.files && d.files.length)));
  }

  // …or the user is in the box, about to write.
  _typing() {
    if (this._draftHasInput()) return true;
    const root = this.shadowRoot;
    const ta = root && root.querySelector('[data-form] textarea');
    return !!(ta && root.activeElement === ta);
  }

  _contClearTimers() {
    this._contTimers.forEach((t) => clearTimeout(t));
    this._contTimers = [];
  }

  _onVad(ev, mr) {
    if (this._mediaRecorder !== mr) return;
    if (ev.type === 'speech') {
      this._vadHeard = true;
      // Speech while a call waits to be placed cancels it (_contCall), and
      // the take carries the news to Ara.
      if (this._calling) {
        CANCELLED_CALLS.set(this._key(), { number: this._calling.number, name: this._calling.name });
        this._contCallCancel();
      }
    }
    // What began as speech was the room getting louder (continuous.js).
    else if (ev.type === 'noise') this._vadHeard = false;
    // Half a minute to the length cap: tell the speaker by ear.
    else if (ev.type === 'warn') cue('warn');
    // A pause after speech ends the take and sends it. Any other end goes
    // to the draft for the user to read first — one that ran to the length
    // cap (Settings → Voice) is never sent unseen, voice or not: an open mic
    // that caught a phone call or a talk in the room must not become a long
    // turn for Ara to act on; and one that ended 'unsure' had
    // its speech taken back as the room, perhaps wrongly: nothing unheard
    // is sent on a guess, and nothing said is thrown away on one.
    // So does a take that would carry text or files the user put in the box
    // before it: the send takes the whole draft, which they have not seen
    // go together with what they said.
    // A take that cancelled a call goes out whatever ended it short of the
    // cap, as only its transcript can tell whether the user meant to stop
    // the call; but not at the cap, nor with text or files in the box,
    // which go to review as above (the call staying cancelled).
    else if (ev.type === 'end') {
      // Ended on a pause: the upload is cut a little after the last voice —
      // but only if this pause is what ends the take. A tick that was queued
      // when the user tapped ✓/➤ (or ✕) comes too late: that take was ended
      // by hand, and uploads whole.
      const ending = this._recState === 'recording' && !this._recIntent && !this._recAborted;
      if (ending && ev.reason === 'silence' && Number.isFinite(ev.lastVoiceAt)) this._recLastVoiceAt = ev.lastVoiceAt;
      const cancelled = CANCELLED_CALLS.has(this._key());
      const send = ev.reason === 'silence' || (cancelled && ev.reason !== 'max');
      this._finishRecording(send && !this._draftHasInput() ? 'send' : 'review');
    }
    // Nobody spoke: the mic closes, the mode stays on, and nothing is sent
    // (no "no speech detected" note either — silence was the answer).
    else if (ev.type === 'timeout') {
      if (CANCELLED_CALLS.has(this._key())) this._finishRecording(this._draftHasInput() ? 'review' : 'send');
      else this._abortRecording();
    }
  }

  // Listening ends without the user ending the take (they left, the page
  // went to the background, the mode was switched off): a take with speech
  // in it is kept for review in the draft, as any dictation is on leaving;
  // one with nothing said is dropped. Where the page could not hear the
  // stream, nobody knows whether anything was said: kept, to be safe.
  _contStopListening() {
    if (!this._contRec || this._recState !== 'recording') return;
    if (this._vadHeard || this._vadLive === false) this._finishRecording('review'); else this._abortRecording();
  }

  // ── Model, archive, autoplay ───────────────────────────────────────────────
  // Model dropdown changed. In a new-thread composer it just holds the choice
  // for the thread about to open. In an open thread it is persisted right
  // away (takes effect on the next turn) so a page reload keeps it.
  async _onModelChange(value) {
    const model = value || '';
    if (!this._id) {
      this._newModel = model;
      return;
    }
    const id = this._id;
    // Optimistic: reflect it locally, then persist — in order behind any
    // earlier pin, and ahead of the next send (pinModel). On failure the
    // read below puts the server's value back in the picker.
    if (this._thread) { this._thread.model = model; this._thread.escalated = false; }
    await pinModel(id, model);
    if (this._id !== id) return; // pointed elsewhere meanwhile
    await this._load();
    this._partialUpdate();
  }

  // Star or unstar the open thread (POST /conversations/<id>/flags). The list
  // around it hears of it (retinue-starred) and re-sorts.
  async _star() {
    if (!this._id || !this._thread) return;
    const key = this._key();
    const starred = !this._thread.starred;
    try {
      const res = await fetch(`/conversations/${encodeURIComponent(key)}/flags`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ starred }),
      });
      if (!res.ok) throw new Error(String(res.status));
      const out = await res.json();
      const target = this._liveFor(key);
      if (target) {
        target._loadSeq += 1; // a read in flight would put the old flag back
        if (target._thread) target._thread.starred = !!out.starred;
        target._emit('retinue-starred', { id: key, starred: !!out.starred });
        target.render();
      }
    } catch (_err) { /* the button keeps the last known state; a later read reconciles */ }
  }

  // A place button (Desk · Shelf · Bin, issue #505). Shelf is the bar's old
  // Archive (POST …/archive: `muted` untouched, so the thread comes back when
  // something new is filed into it; from the Bin POST …/flags {archived:
  // true, binned: false}, which takes it out of the Bin as well); Desk is the list's Restore (POST …/flags
  // {archived: false, muted: false, binned: false}: out of the Bin too); Bin
  // is POST …/flags {binned: true} — archived and unstarred, kept whole until
  // the Shredder (a chat's companion never: no buttons for one). The host
  // hears `retinue-archived` {id, archived, binned} and returns to its list.
  async _moveTo(place) {
    if (this._busy || !this._id) return;
    const t0 = this._thread;
    if (!t0 || t0.kind === 'companion' || placeOfFlags(t0) === place) return;
    // What the Bin's Undo puts back (the thread takes the answer's flags below).
    const before = { archived: !!t0.archived, muted: !!t0.muted, binned: false, starred: !!t0.starred };
    const title0 = t0.title || 'Conversation';
    const key = this._key();
    const id = encodeURIComponent(key);
    // Shelf from the Bin: …/archive would leave it binned, so the flags.
    const req = place === 'shelf' && t0.binned_at
      ? { url: `/conversations/${id}/flags`, body: { archived: true, binned: false } }
      : place === 'shelf' ? { url: `/conversations/${id}/archive`, body: null }
      : place === 'desk' ? { url: `/conversations/${id}/flags`, body: { archived: false, muted: false, binned: false } }
      : place === 'bin' ? { url: `/conversations/${id}/flags`, body: { binned: true } } : null;
    if (!req) return;
    ARCHIVES.add(key);
    try {
      const res = await fetch(req.url, req.body
        ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(req.body) }
        : { method: 'POST' });
      if (!res.ok) throw new Error(String(res.status));
      let out = null;
      try { out = await res.json(); } catch (_e) { /* an empty answer: the move as asked */ }
      const archived = out && 'archived' in out ? !!out.archived : place !== 'desk';
      const binnedAt = out && 'binned_at' in out ? (out.binned_at || null)
        : (place === 'bin' ? new Date().toISOString() : null);
      // Applied to, and announced by, whatever shows that thread by now (see
      // _liveFor) — never by a detached or re-pointed instance: a host
      // hearing "archived" from an element on another thread would leave
      // that one (the card returns to its list on the event).
      const target = this._liveFor(key);
      // Putting it away says "I am not waiting for this" — told to the shelf
      // before the host leaves the thread, which would otherwise count as
      // leaving while Ara works. The Bin takes it off the shelf.
      const shelfKey = target ? target._shelfKey() : (this._shelfKey() || '');
      if (shelfKey) {
        const t = (target && target._thread) || this._thread;
        if (place === 'bin') shelf.muted(shelfKey);
        else shelf.archived(shelfKey, archived, t && t.pending ? threadFacts(t).turn : '');
      }
      if (target) {
        target._loadSeq += 1; // a read in flight would put the old flags back
        if (target._thread) {
          target._thread.archived = archived;
          target._thread.binned_at = binnedAt;
          if (out && 'shred_at' in out) target._thread.shred_at = out.shred_at;
          if (out && 'muted' in out) target._thread.muted = !!out.muted;
          else if (place === 'desk') target._thread.muted = false;
          if (out && 'starred' in out) target._thread.starred = !!out.starred;
          else if (place === 'bin') target._thread.starred = false;
        }
      }
      // The Bin, like a swipe in the list, can be taken back for a while
      // (move-undo.js). Offered before the host hears of it: a host with
      // its list on another page (`list-href`), or a home the user hid, leaves
      // at once, and the page it lands on offers it (chats.js, or nav.js on
      // any other page); a host that stays (the home page) offers it here,
      // and refreshes when it is taken back.
      if (place === 'bin') {
        const host = this.getRootNode && this.getRootNode().host;
        const leaves = !!(host && typeof host._leavesOnClose === 'function' && host._leavesOnClose());
        offerMoveUndo({
          url: `/conversations/${id}/flags`, before, row: `ara:${key}`,
          text: `Moved to the Bin · ${title0}`, here: !leaves,
        }, (ok) => {
          if (ok && host && typeof host._changed === 'function') host._changed();
        });
      }
      if (target) target._emit('retinue-archived', { id: key, archived, binned: !!binnedAt });
    } catch (_err) {
      // keep the thread open; a later read reconciles state
    } finally {
      ARCHIVES.delete(key);
      const el = this._liveFor(key);
      if (el) el.render();
    }
  }

  // The old pair, kept for callers: archive is the Shelf, unarchive the Desk.
  _archive(archived) {
    return this._moveTo(archived ? 'shelf' : 'desk');
  }

  _toggleAutoplay() {
    autoplay = !autoplay;
    try { localStorage.setItem(AUTOPLAY_KEY, autoplay ? '1' : '0'); } catch (_e) { /* ignore */ }
    const btn = this.shadowRoot.querySelector('[data-autoplay]');
    if (btn) {
      btn.classList.toggle('on', autoplay);
      btn.setAttribute('aria-pressed', String(autoplay));
      btn.textContent = autoplay ? '\u{1F50A}' : '\u{1F507}';
    }
  }

  // ── Read-aloud over this thread ────────────────────────────────────────────
  // The message's own button: play it, or pause/resume it when it is the one
  // in the player (a resume goes on from where it was, never from the top).
  _onSpeakButton(btn) {
    const idx = Number(btn.dataset.speakIdx);
    const t = this._thread;
    const m = (t && t.messages) ? t.messages[idx] : null;
    if (!m) return;
    if (isLoaded(t.id, m)) { userReader(() => READER.toggle()); return; }
    playMessage(t, m, 0);
  }

  // Bring the message buttons in line with the reader, in place.
  _applyReading() {
    const root = this.shadowRoot;
    const t = this._thread;
    if (!root || !t) return;
    root.querySelectorAll('.speak[data-speak-idx]').forEach((btn) => {
      const m = (t.messages || [])[Number(btn.dataset.speakIdx)];
      if (!m) return;
      const loaded = isLoaded(t.id, m);
      const playing = loaded && READER.speaking;
      const label = playing ? 'Pause' : (loaded ? 'Resume reading' : 'Read aloud');
      const glyph = playing ? '⏸' : (loaded ? '▶' : '\u{1F50A}');
      if (btn.textContent !== glyph) btn.textContent = glyph;
      btn.title = label;
      btn.setAttribute('aria-label', label);
      btn.classList.toggle('on', loaded);
      const msg = btn.closest('.msg');
      if (msg) msg.classList.toggle('reading', loaded);
    });
  }

  // A reading interrupted by leaving the page is offered again when its thread
  // opens: the message goes into the player, paused, at the passage it was in.
  // Only when the player is free — a reading in progress is never displaced.
  _restorePosition(t) {
    if (!t || READER.loaded || !speechAvailable()) return;
    const saved = savedPosition();
    if (!saved || saved.conv !== t.id) return;
    const m = (t.messages || []).find((x) => x.role !== 'user' && x.ts === saved.ts);
    if (!m) return;
    const clean = plainForSpeech(m.text);
    if (!clean) return;
    PLAYING = playingInfo(t, m);
    READER.load([{ id: m.ts, lang: m.lang, text: clean }], { fraction: saved.fraction });
  }

  // When autoplay is on, speak assistant messages that arrive after the thread
  // was opened. The first look at a thread only records its existing messages
  // as "seen" so historical replies are never blurted out on open.
  _maybeAutoplay(t) {
    if (!t || !speechAvailable()) return;
    const cid = t.id;
    if (!SPOKEN.has(cid)) SPOKEN.set(cid, new Set());
    const seen = SPOKEN.get(cid);
    const replies = (t.messages || []).filter((m) => m.role !== 'user' && (m.text || '').trim());
    if (!AUTO_READY.get(cid)) {
      replies.forEach((m) => seen.add(m.ts));
      AUTO_READY.set(cid, true);
      return;
    }
    const fresh = replies.filter((m) => !seen.has(m.ts));
    fresh.forEach((m) => seen.add(m.ts));
    // Continuous mode reads its thread's answers whatever the page-wide
    // toggle says — they are the other half of a spoken conversation — but
    // only on the element the user is looking at.
    const cont = this._contOn() && LIVE.get(cid) === this && this.isConnected;
    if (!fresh.length || (!autoplay && !cont)) return;
    // Only an answer to this element's own turn (it is armed, _contEngage)
    // is the loop's reading, whose end opens the mic. Anything else pushed
    // into the thread is read in the mode, never opening the mic — and never
    // over the loop's own reading. Ara's reply to a chat message that arrived
    // in a companion thread meanwhile (`arrival`, set by the gateway) answers
    // the correspondent, not the user, so it is never the loop's answer, even
    // when it lands while the loop waits or in the same poll as the answer:
    // the correspondent's text may have steered it, call directive and all.
    const own = cont && this._contArmed ? fresh.filter((r) => !r.arrival) : [];
    const loop = own.length > 0;
    const m = loop ? own[own.length - 1] : fresh[fresh.length - 1];
    if (!loop && CONT_READ && CONT_READ.conv === cid) return;
    // An answer to a spoken turn that places a call, in a shell that can: the
    // call comes where the mic would open. Only the loop's own answer — a
    // directive anywhere else (an older reply, a message pushed into the
    // thread, an agent's message arriving while the answer is awaited, a
    // reply to a chat arrival) stays a link to tap.
    if (loop) {
      const call = canPlaceCall() && m.role === 'assistant' && !m.arrival ? callOf(m.text) : null;
      // A call speech cannot cancel only on a second attempt at the number.
      if (call && !call.voiceCancel &&
          !calledBefore(t.messages, (t.messages || []).indexOf(m), call.number)) call.voiceCancel = true;
      CONT_CALL = call ? { conv: cid, ts: m.ts, ...call } : null;
    }
    // Named before the reading starts: an engine that refuses at once
    // reports it from inside playMessage, and that refusal must open the mic.
    if (loop) CONT_READ = { conv: cid, ts: m.ts };
    const read = playMessage(t, m, 0);
    if (loop && !read) {
      // Nothing speakable in it (a link, a table): no reading will end, so
      // the mic opens once the turn is over — now, if it already is.
      if (CONT_READ && CONT_READ.ts === m.ts) CONT_READ = null;
      if (!t.pending) setTimeout(() => this._contListen({ loop: true }), 0);
    }
  }

  // ── Wiring ─────────────────────────────────────────────────────────────────
  _wire() {
    const root = this.shadowRoot;
    const back = root.querySelector('[data-back]');
    if (back) back.addEventListener('click', () => this._emit('retinue-back', { id: this._id }));
    const att = root.querySelector('[data-attention]');
    if (att) att.addEventListener('click', () => openAttentionSheet(`thread:${this._id}`, { here: true }));
    const star = root.querySelector('[data-star]');
    if (star) star.addEventListener('click', () => this._star());
    const places = root.querySelector('.thread-bar [data-place-group]');
    if (places) bindPlaceButtons(places.parentNode, (p) => this._moveTo(p));
    const about = root.querySelector('[data-about]');
    if (about) {
      about.addEventListener('click', () => {
        const open = !this.hasAttribute('about-open');
        this.toggleAttribute('about-open', open);
        about.classList.toggle('on', open);
        about.setAttribute('aria-pressed', String(open));
        this._emit('retinue-about', { id: this._id, open });
      });
    }
    const min = root.querySelector('[data-minimize]');
    if (min) min.addEventListener('click', () => this._minimize());
    // Copy buttons, chips and speak buttons: delegated on the thread container,
    // which survives the in-place message swaps of a poll, so one listener
    // covers every bubble ever rendered here.
    const threadEl = root.querySelector('.thread');
    if (threadEl) {
      threadEl.addEventListener('click', (e) => {
        const btn = e.target.closest('.copy');
        if (btn && btn.hasAttribute('data-copy-msg')) {
          const m = ((this._thread && this._thread.messages) || [])[Number(btn.getAttribute('data-copy-msg'))];
          copyToClipboard(btn, root, copyableMarkdown(m ? m.text : ''));
          return;
        }
        if (btn) { copyToClipboard(btn, root); return; }
        const chip = e.target.closest('.md-chip');
        if (chip) { this._fillComposer(chip.getAttribute('data-fill') || ''); return; }
        const perm = e.target.closest('[data-permission]');
        if (perm) { this._answerPermission(perm.getAttribute('data-permission')); return; }
        const kb = e.target.closest('[data-kbd-run]');
        if (kb) { this._runShellAction(kb.getAttribute('data-kbd-run')); return; }
        if (e.target.closest('[data-kbd-open]')) { keyboardOpen(); return; }
        if (e.target.closest('[data-kbd-settings]')) { openShellSettings(); return; }
        if (e.target.closest('[data-kbd-stop]')) { kbd.cancel(); this._settleStaleKbd(); return; }
        const sbtn = e.target.closest('.speak');
        if (sbtn) { this._onSpeakButton(sbtn); return; }
        const link = e.target.closest('a[href]');
        if (link) this._noteSendsReturn(link);
      });
      // Where the reader is, kept as they scroll: the place a shelf item
      // restores to must be known after the element has left the page, when
      // there is no layout left to measure.
      if (this._shelfKey()) {
        let raf = 0;
        threadEl.addEventListener('scroll', () => {
          if (raf) return;
          raf = requestAnimationFrame(() => { raf = 0; this._lastLoc = this.shelfLocation(); });
        }, { passive: true });
      }
    }
    const mic = root.querySelector('[data-mic]');
    if (mic) mic.addEventListener('click', () => { if (this._contOn()) primeAudio(); this._startRecording(); });
    const callCancel = root.querySelector('[data-call-cancel]');
    if (callCancel) callCancel.addEventListener('click', () => { primeAudio(); this._contCallCancel({ listen: true }); });
    const startTalk = root.querySelector('[data-start-talk]');
    if (startTalk) startTalk.addEventListener('click', () => { primeAudio(); this.listen(); });
    // Touching the recording row at all means someone is there and will end
    // the take by hand: a meter-less take's no-speech timer stands down.
    const recRow = root.querySelector('.rec-row');
    if (recRow) recRow.addEventListener('pointerdown', () => { this._recTouched = true; });
    const recAbort = root.querySelector('[data-rec-abort]');
    if (recAbort) recAbort.addEventListener('click', () => this._abortRecording());
    const recCheck = root.querySelector('[data-rec-check]');
    if (recCheck) recCheck.addEventListener('click', () => { if (this._recState === 'recording' && !this._recIntent) this._recByTouch = true; this._finishRecording('review'); });
    const recSend = root.querySelector('[data-rec-send]');
    if (recSend) recSend.addEventListener('click', () => this._finishRecording('send'));
    const modelSel = root.querySelector('[data-model]');
    if (modelSel) modelSel.addEventListener('change', () => this._onModelChange(modelSel.value));
    const ap = root.querySelector('[data-autoplay]');
    if (ap) ap.addEventListener('click', () => this._toggleAutoplay());
    const cont = root.querySelector('[data-continuous]');
    if (cont) cont.addEventListener('click', () => { primeAudio(); this._toggleContinuous(); });
    const fileInput = root.querySelector('[data-file]');
    if (fileInput) {
      fileInput.addEventListener('change', () => {
        // Snapshot the picked files into an array *before* resetting the input.
        // `fileInput.files` is a live FileList; setting `value = ''` (done so the
        // same file can be re-picked after removal) empties that very list, so
        // reading it afterwards yields zero files and no attachment ever appears.
        const picked = Array.from(fileInput.files || []);
        fileInput.value = '';  // allow re-picking the same file after removal
        this._addFiles(picked);
      });
    }
    root.querySelectorAll('[data-rmfile]').forEach((el) =>
      el.addEventListener('click', () => this._removeFile(Number(el.getAttribute('data-rmfile')))));
    this._grow = null;
    const form = root.querySelector('[data-form]');
    if (form) {
      const input = form.querySelector('textarea');
      const grow = () => {
        input.style.height = 'auto';
        input.style.height = `${Math.min(input.scrollHeight, Math.round(visibleHeight() * TEXTAREA_MAX_HEIGHT_RATIO))}px`;
      };
      this._grow = grow;  // re-run when the visible height changes (_fitFrame)
      // The draft follows the keystrokes, so a re-render never wipes it (the
      // input's value is rebuilt from the draft on each render) and a return
      // to the thread finds it.
      input.addEventListener('input', () => {
        draftOf(this._key()).text = input.value;
        keepDraft(this._key());
        grow();
      });
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          form.requestSubmit();
        }
      });
      // A pasted image (a screenshot, a picture copied off a page) or file is
      // staged exactly as a picked one. The browser's own paste still runs
      // when the clipboard also carries words; a bare image is swallowed, or
      // an empty paste would land in the box. Staging waits a tick so that
      // text paste — and the input event that copies it into the draft — has
      // happened before an outcome re-renders the field from the draft.
      form.addEventListener('paste', (e) => {
        const files = pastedFiles(e.clipboardData);
        if (!files.length) return;
        if (!pastedText(e.clipboardData)) e.preventDefault();
        setTimeout(() => this._addFiles(files), 0);
      });
      grow();
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        const text = input.value;
        if (!text.trim() && !draftOf(this._key()).files.length) return;
        // Put the phone keyboard away now rather than when the send settles.
        if (softKeyboard()) input.blur();
        this._send(text);
      });
      // Restore focus and caret after a re-render so typing isn't interrupted,
      // but only when the field already had focus or the view was just opened —
      // a background re-render must not steal focus or pop the keyboard.
      const wantFocus = (this._hadFocus || this._focusNext) && !this._busy;
      this._focusNext = false;
      if (wantFocus) {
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

// One message onto the wire: a reply into thread `id`, or — with no id — the
// first message that opens a thread, linked to the project in `seed` and
// pinned to `model` when one was picked. Returns the thread as the gateway
// answers it.
// Where a turn under `key` is to be posted: the thread's own id, or — for a
// composer whose host owns creation — the id minted at `createUrl`, with a
// model picked before the thread existed stored on it first. Shared by the
// typed send path and the dictated one, which must open the same thread: a
// first turn spoken into a companion cannot be allowed to open a thread of
// its own instead of the chat's. Throws if the mint or that pin fails, and
// the caller keeps the draft for a retry.
async function targetFor(key, createUrl, heldModel) {
  if (!isNewKey(key)) return key;
  if (!createUrl) return '';
  // Which step failed decides what the user is told: a thread that could not
  // be started is not a model that would not store, and the retry differs.
  let id;
  try { id = await mintThread(createUrl); } catch (_e) { throw new Error('mint'); }
  if (heldModel) {
    pinModel(id, heldModel);
    if (!(await settledPins(id))) throw new Error('model');
  }
  return id;
}

// Mint a thread at the host's own endpoint (POST, no body) and return its id.
// For a thread that belongs to something else and is created by that thing's
// endpoint — a messenger chat's companion, POST /chats/<id>/companion — which
// is idempotent and carries no message, so the first turn is never spent on a
// failed create: it is still in the draft, and the retry mints nothing new.
async function mintThread(url) {
  const data = await within(REQUEST_TIMEOUT_MS, async (signal) => {
    const res = await fetch(url, { method: 'POST', signal });
    if (!res.ok) throw new Error(String(res.status));
    return res.json();
  });
  const id = data && data.id;
  if (!id) throw new Error('no id');
  return String(id);
}

// Run `run(signal)` — a fetch and the read of its body — against a deadline:
// past `ms` the request is aborted and the call throws Error('timeout').
async function within(ms, run) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  try {
    return await run(ctl.signal);
  } catch (err) {
    if (ctl.signal.aborted) throw new Error('timeout');
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

// How many of the user's turns in thread document `t` carry exactly `text`
// (as the gateway stores it: trimmed).
function sameTurns(t, text) {
  const want = String(text || '').trim();
  return ((t && t.messages) || [])
    .filter((m) => m.role === 'user' && String(m.text || '').trim() === want).length;
}

// A send that timed out may have been stored all the same: an answer can be
// lost on its way back as well as the request on its way there, and sending
// the words again would then run the turn twice. So the thread is read once:
// holding the words more often than it did before the send (`before`, from
// sameTurns), it is the send's answer after all. Anything else — the read
// failing too, a thread the send had no count for (-1), any other error —
// is rethrown as it came.
async function arrivedAnyway(err, id, text, before) {
  if (!err || err.message !== 'timeout' || !id || before < 0) throw err;
  const t = await readThread(id);
  if (t && sameTurns(t, text) > before) return t;
  throw err;
}

// Thread `id` as the server holds it now, or null: refused, or no answer
// within the deadline.
async function readThread(id) {
  try {
    return await within(REQUEST_TIMEOUT_MS, async (signal) => {
      const res = await fetch(`/conversations/${encodeURIComponent(id)}`, { cache: 'no-store', signal });
      return res.ok ? res.json() : null;
    });
  } catch (_e) {
    return null;
  }
}

// sameTurns for a thread not on screen — a first turn into a thread the host
// minted (a chat's companion may hold turns already), or a dictation sent
// off screen — read from the server; -1 when there is no thread to read (a
// first message posted to the list) or the read fails, which arrivedAnyway
// takes as "not known".
async function turnsBefore(id, text) {
  if (!id) return -1;
  const t = await readThread(id);
  return t ? sameTurns(t, text) : -1;
}

// Why a turn turned back, in words the user can act on: a thread that could
// not be started asks for a retry, a model that would not store asks for the
// pick again, a send that got no answer says it may still turn up, and one
// the server refused or could not be reached for says so. Words back in the
// box with nothing said read as a send button that does nothing: with the
// dashboard unreachable, every press looked dead.
function sendFailureNote(err) {
  const why = String((err && err.message) || '');
  return why === 'mint' ? "Couldn't start this conversation. Please try again."
    : why === 'model' ? "The model choice wasn't saved. Please pick it again."
    : why === 'timeout' ? "No answer from the server. The message is back in the box — "
      + "if it doesn't show up above, send it again."
    : /^\d{3}$/.test(why) ? `The server refused the message (${why}). It is still in the box.`
    : "Couldn't reach the server. The message is still in the box — "
      + 'send it again once the dashboard is reachable.';
}

// `track`, optional: told whether the request went out as a keepalive one
// (track.keepalive), which the browser finishes even if the page is left.
// `call`, optional: the cancelled call this turn carries ({number, name}, or
// null for none). Left out, it is the thread's CANCELLED_CALLS entry, spent.
async function sendMessage(id, text, files, seed, model, track, call) {
  const body = { message: text };
  if (!id) {
    if (seed && seed.project) {
      body.project = seed.project;
      if (seed.project_title) body.project_title = seed.project_title;
    }
    if (model) body.model = model;
  }
  if (files && files.length) {
    body.attachments = files.map((f) => ({ filename: f.name, content_type: f.type, data: f.data }));
  }
  // The take that cancelled a call by being spoken (CANCELLED_CALLS): Ara
  // hears which call, and places it again if the words show no wish to stop.
  // A call handed in by the caller (an adopted take's own) takes its place,
  // and the thread's entry stays for the take it belongs to.
  const own = call !== undefined;
  const cancelled = !id ? null : own ? call : CANCELLED_CALLS.get(String(id));
  if (cancelled) body.cancelled_call = { number: cancelled.number, name: cancelled.name };
  if (id && !own) CANCELLED_CALLS.delete(String(id));
  // Inside the Android shell, the phone syncs its health data at once, in
  // parallel with the turn (RetinueShell/8): the message names the sync, so
  // a turn that needs the data can wait for that one (health-sync-wait.py).
  // Asked as the message leaves, never waited for.
  const sync = requestMessageHealthSync();
  if (sync) body.shell_health_sync = { id: sync };
  const url = id ? `/conversations/${encodeURIComponent(id)}/messages` : LIST_URL;
  const payload = JSON.stringify(body);
  const ms = REQUEST_TIMEOUT_MS + Math.ceil(payload.length / UPLOAD_BYTES_PER_SECOND) * 1000;
  // Measured in bytes, which is what the platform counts; text of three-byte
  // characters is three times its length.
  const keepalive = payload.length * 3 <= KEEPALIVE_BYTES;
  if (track) track.keepalive = keepalive;
  return within(ms, async (signal) => {
    const res = await fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: payload, signal, keepalive,
    });
    if (!res.ok) throw new Error(String(res.status));
    return res.json();
  });
}

const BAR_CSS = `
  :host { display: block; flex: none; }
  * { box-sizing: border-box; }
  button { font: inherit; }
  button:focus-visible { outline: 2px solid var(--accent, #6ea8fe); outline-offset: 1px; }
  .player { display: flex; align-items: center; gap: 4px; margin-top: 4px; padding: 8px 0 4px;
            border-top: 1px solid var(--line, rgba(231, 235, 242, .08)); }
  .p-btn { flex: none; width: 36px; height: 36px; border-radius: 50%; border: 0;
           background: var(--card-2, #1c2230); color: var(--fg, #e7ebf2); cursor: pointer;
           font-size: .95rem; line-height: 1; display: inline-flex; align-items: center;
           justify-content: center; padding: 0; -webkit-tap-highlight-color: transparent; }
  .p-btn:hover { background: rgba(110, 168, 254, .2); }
  .p-btn:active { filter: brightness(1.12); }
  .p-main { background: var(--accent, #6ea8fe); color: #0b0d12; font-size: 1.05rem; }
  .p-main:hover { background: var(--accent, #6ea8fe); filter: brightness(1.08); }
  .p-close { background: transparent; color: var(--muted, #8b93a3); }
  .p-track { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 0; padding: 0 4px; }
  /* The slider is the position bar: the played part in accent, the rest in a
     faint line (--p is set from script), with a thumb big enough to grab. */
  .p-seek { -webkit-appearance: none; appearance: none; width: 100%; height: 28px; margin: 0;
            background: transparent; cursor: pointer; touch-action: pan-y; }
  .p-seek::-webkit-slider-runnable-track { height: 4px; border-radius: 2px;
    background: linear-gradient(to right, var(--accent, #6ea8fe) var(--p, 0%),
                                rgba(231, 235, 242, .18) var(--p, 0%)); }
  .p-seek::-webkit-slider-thumb { -webkit-appearance: none; appearance: none; width: 16px; height: 16px;
    border-radius: 50%; background: var(--accent, #6ea8fe); border: 0; margin-top: -6px; }
  .p-seek::-moz-range-track { height: 4px; border-radius: 2px; background: rgba(231, 235, 242, .18); }
  .p-seek::-moz-range-progress { height: 4px; border-radius: 2px; background: var(--accent, #6ea8fe); }
  .p-seek::-moz-range-thumb { width: 16px; height: 16px; border-radius: 50%;
    background: var(--accent, #6ea8fe); border: 0; }
  .p-info { display: flex; align-items: baseline; justify-content: space-between; gap: 8px;
            font-size: .72rem; color: var(--muted, #8b93a3); margin-top: -4px; }
  .p-who { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .p-link { background: transparent; border: 0; padding: 0; color: var(--accent, #6ea8fe);
            font: inherit; cursor: pointer; text-align: left; }
  .p-link:hover { text-decoration: underline; }
  .p-pos { flex: none; font-variant-numeric: tabular-nums; white-space: nowrap; }
`;

const CSS = `
  :host { display: flex; flex-direction: column; flex: 1 1 auto; min-height: 0; }
  * { box-sizing: border-box; }
  button { font: inherit; }
  button:focus-visible, a:focus-visible, textarea:focus-visible {
    outline: 2px solid var(--accent, #6ea8fe); outline-offset: 1px; }
  .conv { flex: 1; min-height: 0; display: flex; flex-direction: column; }
  .muted { color: var(--muted, #8b93a3); }

  /* ── Bar ───────────────────────────────────────────────────────────────── */
  .thread-bar { flex: none; display: flex; align-items: center; gap: 10px; padding: 2px 0 10px;
                border-bottom: 1px solid var(--line, rgba(231, 235, 242, .08)); }
  .back { flex: none; width: 34px; height: 34px; border-radius: 50%; border: 0;
          background: var(--card-2, #1c2230); color: var(--fg, #e7ebf2); cursor: pointer;
          font-size: 1.35rem; line-height: 1; display: inline-flex; align-items: center;
          justify-content: center; padding: 0 2px 2px 0; -webkit-tap-highlight-color: transparent; }
  .bar-title { flex: 1; min-width: 0; font-weight: 650; overflow: hidden;
               text-overflow: ellipsis; white-space: nowrap; }
  .bar-actions, .bar-thread { flex: none; display: inline-flex; align-items: center; gap: 6px; }
  /* A wide bar reads title · settings · thread actions, like window chrome. */
  .bar-thread { order: 1; }
  /* bar="actions": no title to push the cluster across, so the row does it,
     and it sits tighter — the host's own header is directly above it. */
  .thread-bar.bar-slim { justify-content: flex-end; padding: 0 0 8px; }
  /* The host's lead (slot "bar-start") takes the left end; the cluster stays right. */
  .thread-bar.bar-slim ::slotted([slot="bar-start"]) { margin-right: auto; min-width: 0; }
  /* A phone's thread bar cannot hold the picker, the attention ⓘ, the
     speaker toggle, Archive and Minimize beside the title. So on a phone the
     title row keeps the thread's own actions (Archive, Minimize — never
     pushed off the edge) and the back button when the host asks for one, the
     title takes two lines before it cuts, as in the list, and the settings go
     to a row under it. That row wraps rather than clips, so a long model name
     or an enlarged system font moves a control down instead of hiding it;
     under a back button it is indented to start beneath the title. */
  @media (max-width: 480px) {
    .thread-bar:not(.bar-slim) { flex-wrap: wrap; row-gap: 8px; }
    .thread-bar:not(.bar-slim) .bar-title { white-space: normal; overflow-wrap: anywhere;
                 display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
                 line-height: 1.3; }
    .thread-bar:not(.bar-slim) .bar-thread { order: 0; }
    /* The Bin is the group's last button: keep the thread's other actions
       (About, Minimize) a little further off it. */
    .bar-thread [data-place-group] { margin-right: 4px; }
    .thread-bar:not(.bar-slim) .bar-actions { order: 1; flex: 1 0 100%; flex-wrap: wrap;
                 row-gap: 6px; }
    :host([back]) .thread-bar:not(.bar-slim) .bar-actions { padding-left: 44px; }
    .thread-bar:not(.bar-slim) .bar-actions [data-picker] { min-width: 0; max-width: 100%; }
    .bar-actions:empty, .bar-thread:empty { display: none; }
    /* The picker's host stays in the DOM for _syncPicker, so with no picker
       and no other setting the row is not :empty — hide it all the same. */
    .bar-actions:has(> [data-picker]:empty:only-child) { display: none; }
  }
  /* Very narrow (or zoomed) frames: the settings row uses the full width. */
  @media (max-width: 360px) {
    :host([back]) .thread-bar:not(.bar-slim) .bar-actions { padding-left: 0; }
  }
  .iconbtn { width: 34px; height: 34px; border-radius: 50%; background: transparent;
             border: 1px solid var(--line, rgba(231, 235, 242, .08)); color: var(--muted, #8b93a3);
             cursor: pointer; font-size: .95rem; display: inline-flex; align-items: center;
             justify-content: center; padding: 0; }
  .iconbtn:hover { border-color: var(--accent, #6ea8fe); color: var(--accent, #6ea8fe); }
  /* On is filled, not outlined: an outline in the accent is what hover
     already shows, so a tap would change nothing until the pointer left. */
  .iconbtn.on { background: var(--accent, #6ea8fe); border-color: var(--accent, #6ea8fe);
                color: #0b0d12; }
  .iconbtn.on:hover { filter: brightness(1.08); }
  /* The star before the title: hollow, or full and gold once starred. The
     negative margin takes back most of the bar's gap towards the title. */
  .star-btn { flex: none; border: 0; background: transparent; color: var(--muted, #8b93a3);
              font: inherit; font-size: 1.05rem; line-height: 1; padding: 4px; margin: 0 -6px 0 -4px;
              border-radius: 50%; cursor: pointer; -webkit-tap-highlight-color: transparent; }
  .star-btn:hover { background: var(--card-2, #1c2230); }
  .star-btn.on { color: #e3b341; }
  .pill { background: transparent; border: 1px solid var(--line, rgba(231, 235, 242, .08));
          border-radius: 999px; color: var(--muted, #8b93a3); cursor: pointer;
          padding: 6px 12px; font-size: .78rem; white-space: nowrap; }
  .pill:hover { border-color: var(--accent, #6ea8fe); color: var(--accent, #6ea8fe); }
  .model-pick { flex: none; display: inline-flex; align-items: center; gap: 3px;
                color: var(--muted, #8b93a3); }
  .model-pick .mp-ico { font-size: .9rem; line-height: 1; }
  .model-pick select { background: var(--card-2, #1c2230); color: var(--fg, #e7ebf2);
                       border: 1px solid var(--line, rgba(231, 235, 242, .08));
                       border-radius: 999px; padding: 5px 8px; font-size: .74rem;
                       max-width: 9.5rem; cursor: pointer; -webkit-appearance: none;
                       appearance: none; }
  .model-pick select:hover { border-color: var(--accent, #6ea8fe); }
  /* The composer's roomy form: a captioned, untruncated picker centered under
     the "Ask Ara anything" hint, so the model choice is plainly offered before
     the conversation starts. */
  .model-pick.wide { gap: 8px; margin-top: 14px; }
  .model-pick.wide .mp-label { font-size: .8rem; }
  .model-pick.wide select { max-width: none; font-size: .85rem; padding: 7px 12px; }

  /* ── New-thread composer body ──────────────────────────────────────────── */
  .about-chip { flex: none; align-self: flex-start; margin-top: 10px; padding: 5px 12px;
                border-radius: 999px; background: var(--card-2, #1c2230);
                border: 1px solid var(--accent, #6ea8fe); color: var(--fg, #e7ebf2);
                font-size: .78rem; font-weight: 600; max-width: 100%;
                overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .about-link { margin: 8px 0 2px; text-decoration: none; }
  .about-link:hover { background: var(--accent, #6ea8fe); color: var(--bg, #0e1117); }
  /* The empty state takes what the composer leaves and never more: when the
     on-screen keyboard halves the frame it shrinks (and scrolls) rather than
     holding its content height and pushing the composer below the visible
     edge. Centred with auto margins, not justify-content, so a squeezed body
     clips at the bottom and scrolls, instead of losing its top unreachably. */
  .empty { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior-y: contain;
           display: flex; flex-direction: column; align-items: center;
           gap: 6px; color: var(--muted, #8b93a3); text-align: center; padding: 24px 12px; }
  .empty > :first-child { margin-top: auto; }
  .empty > :last-child { margin-bottom: auto; }
  /* A short frame (the keyboard is up, or a landscape phone) drops the
     decoration so the hint and the model picker still fit. Twice over: the
     media query sees a layout viewport the keyboard shrank; where only the
     visual viewport shrinks (iOS) the element sets its short attribute (SHORT_FRAME). */
  @media (max-height: 520px) {
    .empty { padding: 8px 12px; }
    .empty .e-ico { display: none; }
    .model-pick.wide { margin-top: 6px; }
  }
  :host([short]) .empty { padding: 8px 12px; }
  :host([short]) .empty .e-ico { display: none; }
  :host([short]) .model-pick.wide { margin-top: 6px; }
  .empty .e-ico { font-size: 2rem; opacity: .55; }
  .empty p { margin: 0; max-width: 32ch; }

  /* ── Thread ────────────────────────────────────────────────────────────── */
  /* Vertical overscroll only: where this element is a pane of a swipe strip
     (the chat page's companion), a sideways swipe over the messages must
     chain on to the strip — \`contain\` on both axes would swallow it. */
  .thread { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior-y: contain;
            display: flex; flex-direction: column; gap: 12px; padding: 12px 2px; }
  /* An open thread takes the whole frame, which on a wide display is far wider
     than a comfortable line. Centre the messages and the composer in a reading
     column; the bar keeps its full-width divider. */
  @media (min-width: 1000px) {
    .thread, .composer, retinue-read-aloud {
      width: 100%; max-width: 900px; margin-left: auto; margin-right: auto; }
  }
  .msg { display: flex; flex-direction: column; gap: 3px; max-width: 86%; }
  .msg.me { align-self: flex-end; align-items: flex-end; }
  .who { color: var(--muted, #8b93a3); font-size: .7rem; }
  /* The quiet header meta after the sender name: model · ~$cost · time. All one
     muted, small line so it never competes with the message body. */
  .msg-meta { color: var(--muted, #8b93a3); font-size: .7rem;
              display: inline-flex; align-items: baseline; gap: 5px; flex-wrap: wrap; }
  .msg-meta .m-sep { opacity: .5; }
  .msg-meta .m-cost { font-variant-numeric: tabular-nums; }
  .msg-meta .m-model { font-weight: 600; }
  /* Message text is rendered by the shared Markdown renderer (its .md styles
     are appended after this sheet), so the bubble needs no pre-wrap: block
     structure comes from the renderer. */
  .bubble { background: var(--card-2, #1c2230); border-radius: 16px; padding: 9px 13px;
            line-height: 1.4; }
  .msg.ara .bubble, .msg.agent .bubble { border-bottom-left-radius: 6px; }
  .msg.me .bubble { background: var(--accent, #6ea8fe); color: #0b0d12; border-bottom-right-radius: 6px; }
  .msg.agent .bubble { border: 1px solid var(--accent, #6ea8fe); }
  .bubble a { color: var(--accent, #6ea8fe); text-decoration: underline; overflow-wrap: anywhere; }
  .msg.me .bubble .md a, .msg.me .bubble a { color: #0b0d12; }
  .msg.me .bubble .md code, .msg.me .bubble code { background: rgba(11, 13, 18, .15); }
  .attachments { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
  /* An audio or video attachment's in-place player, above its name row (the
     chat page's .att-audio sizing, in this sheet's style). */
  .a-player { display: block; width: 250px; max-width: 100%; height: 40px; }
  video.a-player { height: auto; max-height: 280px; }
  /* A files-only message (e.g. a reply that is just a chart): no text above. */
  .md:empty + .attachments { margin-top: 0; }
  .attach-row { display: flex; align-items: stretch; gap: 6px; }
  /* An image attachment previews above its name row. Sized inline by
     _imagePreviewHtml (fixed-length width + aspect-ratio); height:auto
     follows the ratio and max-width:100% clamps inside a narrower bubble. */
  .a-imglink { display: block; width: fit-content; max-width: 100%; border-radius: 10px;
               cursor: zoom-in; -webkit-tap-highlight-color: transparent; }
  .a-imglink:focus-visible { outline: 2px solid var(--accent, #6ea8fe); outline-offset: 1px; }
  .a-img { display: block; max-width: 100%; height: auto; border-radius: 10px; }
  /* No recorded size (stored before sizes were): a fixed frame keeps the box
     stable through the lazy load — object-fit crops rather than reflows. */
  .a-img.no-dims { width: 220px; height: 160px; object-fit: cover;
                   background: rgba(0, 0, 0, .2); }
  .attach-row.a-caption { margin-top: -2px; }
  .attach-row .attach { flex: 1 1 auto; }
  .a-dl { flex: none; display: flex; align-items: center; padding: 0 11px; border-radius: 8px;
          border: 1px solid var(--accent, #6ea8fe); background: rgba(110, 168, 254, .1);
          color: inherit; text-decoration: none; font-size: .9rem; }
  .a-dl:hover { background: rgba(110, 168, 254, .2); }
  .msg.me .a-dl { border-color: rgba(11, 13, 18, .4); background: rgba(11, 13, 18, .12); }
  .attach { display: flex; align-items: center; gap: 8px; padding: 7px 10px; border-radius: 8px;
            border: 1px solid var(--accent, #6ea8fe); background: rgba(110, 168, 254, .1);
            color: inherit; text-decoration: none; font-size: .82rem; white-space: normal; }
  .attach:hover { background: rgba(110, 168, 254, .2); }
  .attach .a-icon { flex: none; }
  .attach .a-name { flex: 1 1 auto; overflow-wrap: anywhere; }
  .attach .a-size { flex: none; color: var(--muted, #8b93a3); font-size: .72rem; }
  .msg.me .attach { border-color: rgba(11, 13, 18, .4); background: rgba(11, 13, 18, .12); }
  .msg.me .attach .a-size { color: rgba(11, 13, 18, .7); }
  .kbd-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin-top: 8px; }
  .md:empty + .kbd-row { margin-top: 0; }
  .kbd-btn { display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border-radius: 8px;
             border: 1px solid var(--accent, #6ea8fe); background: rgba(110, 168, 254, .1);
             color: inherit; font: inherit; font-size: .82rem; cursor: pointer; }
  .kbd-btn:hover { background: rgba(110, 168, 254, .2); }
  .kbd-btn:disabled { opacity: .55; cursor: default; }
  .kbd-text { margin: 8px 0 0; padding: 6px 8px; border-radius: 6px; max-height: 12em; overflow: auto;
              white-space: pre-wrap; word-break: break-word; font: .8rem/1.35 ui-monospace, monospace;
              background: rgba(110, 168, 254, .08); border: 1px solid rgba(110, 168, 254, .25); }
  .kbd-btn.kbd-secret { font-weight: 600; }
  .kbd-note { color: var(--muted, #8b93a3); font-size: .74rem; }
  .kbd-link { background: none; border: 0; padding: 0; color: var(--accent, #6ea8fe); font: inherit;
              font-size: .74rem; text-decoration: underline; cursor: pointer; }
  .quote { margin: 6px 0; padding: 8px 10px; border-left: 3px solid var(--accent, #6ea8fe);
           background: rgba(110, 168, 254, .1); border-radius: 8px;
           display: flex; flex-direction: column; gap: 6px; }
  .quote:first-child { margin-top: 0; }
  .quote:last-child { margin-bottom: 0; }
  .q-text { white-space: pre-wrap; line-height: 1.4; }
  .copy { align-self: flex-end; background: var(--accent, #6ea8fe); color: #0b0d12; border: 0;
          border-radius: 8px; padding: 3px 10px; font: inherit; font-size: .74rem; font-weight: 600;
          cursor: pointer; }
  .copy.done { background: var(--ok, #57c785); }
  .code-wrap { position: relative; }
  .code-wrap .md-pre { margin: 6px 0; }
  .code-copy { position: absolute; top: 6px; right: 6px; padding: 2px 8px; font-size: .7rem;
               opacity: .85; }
  .code-wrap:hover .code-copy, .code-copy:focus { opacity: 1; }
  /* The answer's own copy: a small link in the header, not a filled button. */
  .msg-copy { align-self: center; margin-left: auto; background: none; padding: 0;
              color: var(--accent, #6ea8fe); font-weight: 500; font-size: .72rem;
              text-decoration: underline; text-underline-offset: 2px; opacity: .8; }
  .msg-copy:hover, .msg-copy:focus { opacity: 1; }
  .msg-copy.done { background: none; color: var(--ok, #57c785); text-decoration: none; }
  .bubble.pending { color: var(--muted, #8b93a3); font-style: italic; }
  .perm { margin-top: 8px; font-style: normal; color: var(--text, #e6e9ef); }
  .perm-reason { margin-top: 2px; font-size: .8rem; color: var(--muted, #8b93a3); }
  .perm-detail { margin: 6px 0; padding: 8px; max-height: 14rem; overflow: auto; white-space: pre-wrap;
    overflow-wrap: anywhere; font-size: .78rem; border-radius: 8px; background: rgba(127, 127, 127, .15); }
  .perm-actions { display: flex; flex-wrap: wrap; gap: 8px; }
  .perm-btn { padding: 8px 12px; border-radius: 999px; border: 1px solid var(--border, #2a3140);
    background: transparent; color: inherit; font: inherit; cursor: pointer; }
  .perm-btn.yes { border-color: var(--accent, #6ea8fe); }
  .perm-btn.no { border-color: var(--high, #ff6b6b); }
  .perm-btn:disabled { opacity: .5; cursor: default; }
  .pending-help { display: block; margin-top: 4px; font-size: .72rem; line-height: 1.35; color: var(--muted, #8b93a3); }
  .msg-head { display: flex; align-items: center; gap: 6px; }
  .msg.me .msg-head { flex-direction: row-reverse; }
  .msg.sending .bubble { opacity: .6; }
  /* A finger-sized target that still sits in a one-line header: the negative
     margin lets the 30px hit area overhang the small text around it. */
  .speak { background: transparent; border: 0; cursor: pointer; padding: 0; margin: -7px 0;
           width: 30px; height: 30px; border-radius: 50%; display: inline-flex; align-items: center;
           justify-content: center; font-size: .85rem; line-height: 1; opacity: .65;
           color: inherit; -webkit-tap-highlight-color: transparent; }
  .speak:hover { opacity: 1; }
  .speak.on { opacity: 1; color: var(--accent, #6ea8fe); background: rgba(110, 168, 254, .12); }
  .msg.reading .bubble { outline: 1px solid var(--accent, #6ea8fe); }

  /* ── Composer ──────────────────────────────────────────────────────────── */
  .composer { flex: none; margin-top: 4px; padding-top: 10px;
              border-top: 1px solid var(--line, rgba(231, 235, 242, .08)); }
  /* One surface, one gesture: a sideways swipe over the field or a button
     does not pan a swipe strip this element sits in (the chat page's panes);
     the thread above is the surface that swipes. On the controls too, since
     the scrolling textarea would otherwise re-enable panning for itself. */
  .composer, .composer :is(textarea, button, input, label, select) { touch-action: pan-y pinch-zoom; }
  .row { display: flex; gap: 6px; align-items: flex-end; }
  .field { flex: 1; min-width: 0; position: relative; display: flex; }
  .row textarea { flex: 1; min-width: 0; min-height: 40px; max-height: 35vh; background: var(--card-2, #1c2230);
                 border: 0; border-radius: 20px; padding: 9px 42px 9px 14px; color: var(--fg, #e7ebf2);
                 font: inherit; line-height: 1.35; resize: none; overflow-y: auto; }
  .row textarea::placeholder { color: var(--muted, #8b93a3); }
  .row textarea:focus-visible { outline: 1px solid rgba(110, 168, 254, .45); outline-offset: 0; }
  .row button[type="submit"] { flex: none; display: inline-flex; align-items: center; justify-content: center;
                width: 40px; height: 40px; border-radius: 50%; background: var(--accent, #6ea8fe);
                color: #0b0d12; border: 0; font-size: 1.05rem; cursor: pointer; padding: 0 0 0 2px;
                -webkit-tap-highlight-color: transparent; }
  /* The attach control sits inside the text field's bottom-right corner, so it
     costs the row no width of its own. */
  .clip { position: absolute; right: 3px; bottom: 3px; display: inline-flex; align-items: center;
          justify-content: center; height: 34px; width: 34px; border-radius: 50%;
          background: transparent; color: var(--muted, #8b93a3); cursor: pointer;
          font-size: 1rem; user-select: none; -webkit-tap-highlight-color: transparent; }
  .clip:hover { background: rgba(110, 168, 254, .2); }
  /* Mic button, recording row and status row styles come from the shared
     VOICE_CSS (voice.js), appended to this sheet in render(). */
  .row button[disabled], .row textarea[disabled], .clip:has(input[disabled]) { opacity: .6; cursor: default; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
  .chip { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; padding: 4px 6px 4px 10px;
          border-radius: 999px; background: var(--card-2, #1c2230); border: 1px solid var(--accent, #6ea8fe);
          font-size: .78rem; }
  .chip .c-name { overflow-wrap: anywhere; }
  .chip .c-size { color: var(--muted, #8b93a3); font-size: .7rem; }
  .chip .c-x { background: none; border: 0; color: var(--muted, #8b93a3); cursor: pointer;
               font-size: 1rem; line-height: 1; padding: 0 2px; }
  .chip .c-x:hover { color: var(--high, #ff6b6b); }
  .attach-err { color: var(--high, #ff6b6b); font-size: .76rem; margin-bottom: 8px; }
  .start-talk { display: flex; align-items: center; justify-content: center; gap: 8px;
                width: 100%; margin-bottom: 8px; padding: 12px; cursor: pointer;
                font: inherit; font-weight: 600; color: #0b0d12;
                background: var(--accent, #6ea8fe); border: 0; border-radius: 12px; }
  .start-talk:hover { filter: brightness(1.08); }
  .call-row { display: flex; align-items: center; gap: 12px; margin-bottom: 8px; padding: 12px;
              border-radius: 12px; background: rgba(110, 168, 254, .12); }
  .call-who { flex: 1; font-weight: 600; animation: call-pulse 1s ease-in-out infinite alternate; }
  @keyframes call-pulse { from { opacity: .55; } to { opacity: 1; } }
  .call-cancel { font: inherit; font-weight: 600; padding: 10px 18px; cursor: pointer; border: 0;
                 border-radius: 10px; color: #0b0d12; background: var(--high, #ff6b6b); }
`;

customElements.define('retinue-read-aloud', RetinueReadAloud);
customElements.define('retinue-conversation', RetinueConversation);
