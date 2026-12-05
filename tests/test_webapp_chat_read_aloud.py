#!/usr/bin/env python3
"""Copy and read aloud on a chat's messages (webapp/components/chat-page.js).

A thread's answers have always offered both; a messenger chat's bubbles offer
them too, through the same player (conversation.js, readAloud) so that a chat
message and an answer of Ara's can never talk over each other. Under Node with
a scripted DOM and a scripted speechSynthesis, this pins:

  * a message with words carries Copy and the loudspeaker beside its time; a
    message without words (a picture alone) and a tombstone carry neither;
    where the browser cannot speak, only Copy is offered;
  * Copy puts the message's text on the clipboard exactly as it stands;
  * the loudspeaker reads the message in the page's one player, a second tap
    pauses it and a third resumes it; the button and the bubble follow the
    player in place (onReadingChange), and another message's reading takes
    the player over;
  * a chat reading keeps no position across page loads (the thread's saved
    place is not touched, not even by the bar's close), and no bar offers it
    as a thread to open;
  * the chat pane's bar (`only`, here=chat:<id>) shows the chat's readings
    and no thread's; a thread's bar on the same page leaves a chat reading to
    it, and names it, unlinked, where there is no such bar.

Standalone like the rest of the suite. Needs `node` on PATH; without it the
test reports a skip and passes.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
COMPONENTS = os.path.join(HERE, "..", "webapp", "components")

HARNESS = r"""
import assert from 'node:assert/strict';

// ── A scripted DOM: enough for the element modules to load ──────────────────
const registry = new Map();
class Host {
  constructor() { this.innerHTML = ''; }
  addEventListener() {}
  querySelector() { return null; }
}
class FakeElement {
  constructor() { this._attrs = new Map(); this.shadowRoot = null; this.isConnected = true; this.style = {}; this.dataset = {}; }
  attachShadow() {
    const host = new Host();
    this.shadowRoot = {
      _host: host,
      set innerHTML(_v) {},
      querySelector: (s) => (s === '.host' ? host : null),
      querySelectorAll() { return []; },
    };
    return this.shadowRoot;
  }
  addEventListener() {}
  removeEventListener() {}
  dispatchEvent() { return true; }
  getAttribute(n) { return this._attrs.has(n) ? this._attrs.get(n) : null; }
  setAttribute(n, v) { this._attrs.set(n, String(v)); }
  hasAttribute(n) { return this._attrs.has(n); }
  removeAttribute(n) { this._attrs.delete(n); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
globalThis.HTMLElement = FakeElement;
globalThis.customElements = { define: (n, c) => registry.set(n, c), get: (n) => registry.get(n) };
globalThis.document = {
  addEventListener() {}, removeEventListener() {}, createElement: () => new FakeElement(),
  querySelector() { return null; }, getElementById() { return null; },
  hidden: false, visibilityState: 'visible', body: { appendChild() {} },
  documentElement: { dataset: {} }, title: 'Retinue — Chat',
};
globalThis.window = globalThis;
globalThis.innerHeight = 800;
globalThis.location = { hash: '', pathname: '/chat.html', search: '?id=s1', href: 'http://dash/chat.html?id=s1' };
globalThis.addEventListener = () => {};
globalThis.removeEventListener = () => {};
globalThis.history = { length: 1, pushState() {}, replaceState() {}, back() {} };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
const stored = new Map();
globalThis.localStorage = {
  getItem: (k) => (stored.has(k) ? stored.get(k) : null),
  setItem: (k, v) => stored.set(k, String(v)),
  removeItem: (k) => stored.delete(k),
};
globalThis.sessionStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
let clip = null;
Object.defineProperty(globalThis, 'navigator', { value: {
  userAgent: 'node', mediaDevices: null,
  clipboard: { writeText: async (t) => { clip = t; } },
}, configurable: true });
globalThis.CustomEvent = class { constructor(t, i = {}) { this.type = t; this.detail = i.detail; } };
globalThis.fetch = () => new Promise(() => {});

// ── A scripted speechSynthesis ──────────────────────────────────────────────
let canSpeak = true;
const synth = {
  speaking: false, pending: false, paused: false, spoken: [],
  getVoices() { return []; },
  speak(u) { this.spoken.push(u.text); this.pending = true; },
  cancel() { this.speaking = false; this.pending = false; },
  resume() {}, pause() {},
};
Object.defineProperty(globalThis, 'speechSynthesis', {
  get: () => (canSpeak ? synth : undefined), configurable: true });
globalThis.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; } };
// speechAvailable() asks `'speechSynthesis' in window`: the property is
// taken away, and put back, to say whether the browser can speak.
const noSpeech = (fn) => {
  const d = Object.getOwnPropertyDescriptor(globalThis, 'speechSynthesis');
  delete globalThis.speechSynthesis;
  try { return fn(); } finally { Object.defineProperty(globalThis, 'speechSynthesis', d); }
};

const conv = await import('./conversation.js');
await import('./chat-page.js');
const Page = registry.get('retinue-chat-page');
const Bar = registry.get('retinue-read-aloud');
assert.ok(Page && Bar, 'the elements registered themselves');

const el = new Page();
el._id = 's1';
el._chat = { id: 's1', name: 'Mara', channel: 'signal', group: false };
const MSGS = [
  { id: 'a', direction: 'in', text: 'Kommst du *morgen*? https://example.org/x', ts: '2026-11-20T08:00:00Z' },
  { id: 'b', direction: 'out', author: 'user', text: 'Ja, gern.', ts: '2026-11-20T08:01:00Z' },
  { id: 'c', direction: 'in', text: '', ts: '2026-11-20T08:02:00Z',
    attachments: [{ url: '/chats/media/signal-gateway/' + 'ab'.repeat(16), type: 'image/jpeg' }] },
  { id: 'd', direction: 'in', removed: true, text: '', ts: '2026-11-20T08:03:00Z' },
];
el._messages = MSGS.map((m) => ({ ...m }));

// The thread the in-place updates walk: one node per bubble, its speak
// button a plain object.
class Btn {
  constructor(html) {
    this.textContent = (/data-msg-speak[^>]*>([^<]*)</.exec(html) || [])[1];
    this.title = ''; this.attrs = {}; this.cls = new Set((/class="([^"]*)"/.exec(html.slice(html.indexOf('data-msg-speak') - 80)) || [])[1]?.split(' ') || []);
    this.classList = { toggle: (c, on) => (on ? this.cls.add(c) : this.cls.delete(c)) };
  }
  setAttribute(n, v) { this.attrs[n] = v; }
}
class Bubble {
  constructor(id) {
    this.id = id;
    this.html = el._chatMsgHtml(el._messages.find((m) => m.id === id));
    this.cls = new Set((/^<div class="([^"]*)"/.exec(this.html) || [])[1].split(' '));
    this.classList = { toggle: (c, on) => (on ? this.cls.add(c) : this.cls.delete(c)) };
    this.btn = this.html.includes('data-msg-speak') ? new Btn(this.html) : null;
  }
  getAttribute(n) { return n === 'data-mid' ? this.id : null; }
  querySelector(s) { return s === '[data-msg-speak]' ? this.btn : null; }
}
let nodes = [];
el.shadowRoot = {
  querySelector: (s) => (s === '[data-chat-thread]'
    ? { querySelectorAll: (q) => (q === '[data-mid]' ? nodes : []) } : null),
  querySelectorAll: () => [],
};
el._unwatchReading = conv.onReadingChange(() => el._applyReading());
const mount = () => { nodes = ['a', 'b', 'c'].map((id) => new Bubble(id)); };

let passed = 0;
async function ok(name, fn) { await fn(); passed++; console.log('  ok  ' + name); }
const html = (id) => el._chatMsgHtml(el._messages.find((m) => m.id === id));
const node = (id) => nodes.find((n) => n.id === id);
const tick = () => new Promise((r) => setTimeout(r, 120));

await ok('a message with words carries Copy and the loudspeaker; one without, neither', () => {
  for (const id of ['a', 'b']) {
    const h = html(id);
    assert.ok(h.includes('<span class="msg-acts">'), h);
    assert.ok(h.includes('data-msg-copy') && h.includes('>Copy</button>'), h);
    assert.ok(h.includes('data-msg-speak') && h.includes('aria-label="Read aloud"'), h);
    assert.ok(/<span class="foot"><span class="msg-acts">.*<\/span><span class="stamp">[^<]*<\/span><\/span>/.test(h), 'beside the time');
  }
  for (const id of ['c', 'd']) {
    const h = html(id);
    assert.ok(!h.includes('data-msg-copy') && !h.includes('data-msg-speak') && !h.includes('class="foot"'), h);
  }
  noSpeech(() => {
    const h = html('a');
    assert.ok(h.includes('data-msg-copy') && !h.includes('data-msg-speak'), h);
  });
});

await ok('Copy puts the message text on the clipboard as it stands', async () => {
  const btn = { textContent: 'Copy', isConnected: true, classList: { toggle() {}, remove() {} } };
  await el._copyMsg('a', btn);
  assert.equal(clip, MSGS[0].text);
  assert.equal(btn.textContent, 'Copied ✓');
  clip = null;
  await el._copyMsg('c', btn);
  assert.equal(clip, null, 'nothing to copy from a picture alone');
});

await ok('the loudspeaker reads in the one player; taps pause and resume; buttons follow', async () => {
  mount();
  stored.set('retinue-voice-position', JSON.stringify({ conv: 't9', ts: 'x', fraction: 0.5, at: Date.now() }));
  el._speakMsg('a');
  await tick();
  assert.ok(conv.readingOf('chat:s1', 'a').playing, 'playing');
  assert.ok(synth.spoken.length >= 1, 'handed to the engine');
  const said = synth.spoken.join(' ');
  assert.ok(said.includes('Kommst du') && said.includes('morgen') && !said.includes('*') && !said.includes('https'), said);
  assert.equal(node('a').btn.textContent, '⏸');
  assert.equal(node('a').btn.attrs['aria-label'], 'Pause');
  assert.ok(node('a').cls.has('reading') && !node('b').cls.has('reading'));
  assert.ok(html('a').includes(' reading"') && html('a').includes('m-speak on'), 'a re-render keeps it');
  el._speakMsg('a');
  assert.ok(conv.readingOf('chat:s1', 'a').loaded && !conv.readingOf('chat:s1', 'a').playing, 'paused');
  assert.equal(node('a').btn.textContent, '▶');
  assert.equal(node('a').btn.attrs['aria-label'], 'Resume reading');
  el._speakMsg('a');
  assert.ok(conv.readingOf('chat:s1', 'a').playing, 'resumed');
  el._speakMsg('b');
  await tick();
  assert.ok(conv.readingOf('chat:s1', 'b').playing && !conv.readingOf('chat:s1', 'a').loaded, 'taken over');
  assert.equal(node('a').btn.textContent, '\u{1F50A}');
  assert.ok(!node('a').cls.has('reading') && node('b').cls.has('reading'));
  const kept = JSON.parse(stored.get('retinue-voice-position'));
  assert.equal(kept.conv, 't9', "the thread's saved place is untouched");
});

await ok("the chat pane's bar shows the chat's reading; a thread's bar leaves it to that one", () => {
  const mk = (attrs) => {
    const b = new Bar();
    for (const [k, v] of Object.entries(attrs)) b.setAttribute(k, v);
    b.connectedCallback();
    return b;
  };
  const thread = mk({ here: 't1' });
  assert.ok(thread.shadowRoot._host.innerHTML.includes('class="player"'), 'alone, the thread bar shows it');
  assert.ok(!thread.shadowRoot._host.innerHTML.includes('data-p-open'), 'named, not offered as a thread');
  assert.ok(thread.shadowRoot._host.innerHTML.includes('You · Mara'), thread.shadowRoot._host.innerHTML);
  const chat = mk({ here: 'chat:s1', only: '' });
  assert.ok(chat.shadowRoot._host.innerHTML.includes('class="player"'), 'the chat bar shows it');
  assert.equal(thread.shadowRoot._host.innerHTML, '', 'and the thread bar gives it up');
  chat.disconnectedCallback();
  chat.isConnected = false;
  assert.ok(thread.shadowRoot._host.innerHTML.includes('class="player"'), 'back once the chat bar is gone');
  thread.disconnectedCallback();
});

await ok("the bar's close stops a chat reading and keeps the thread's saved place", () => {
  const bar = new Bar();
  bar.setAttribute('here', 'chat:s1');
  bar.setAttribute('only', '');
  let onClick = null;
  bar.shadowRoot = null;
  bar.attachShadow();
  bar.shadowRoot._host.addEventListener = (type, fn) => { if (type === 'click') onClick = fn; };
  bar.connectedCallback();
  assert.ok(conv.readingOf('chat:s1', 'b').loaded, 'a chat reading is in the player');
  assert.ok(onClick, 'the bar listens for its buttons');
  onClick({ target: { closest: (s) => (s === '[data-p-close]' ? {} : null) } });
  assert.ok(!conv.readingOf('chat:s1', 'b').loaded, 'stopped');
  assert.equal(node('b').btn.textContent, '\u{1F50A}');
  assert.ok(stored.has('retinue-voice-position'), "the close keeps the thread's saved place");
  const kept = JSON.parse(stored.get('retinue-voice-position'));
  assert.equal(kept.conv, 't9', "the thread's saved place survives the close");
  bar.disconnectedCallback();
});

console.log(`${passed} checks passed`);
process.exit(0);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the chat read-aloud test needs it")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        # The components are ESM and import each other by relative path; Node
        # treats a bare .js as CommonJS unless the directory says otherwise.
        for name in os.listdir(COMPONENTS):
            if name.endswith(".js"):
                shutil.copy(os.path.join(COMPONENTS, name), os.path.join(tmp, name))
        with open(os.path.join(tmp, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"type":"module"}')
        with open(os.path.join(tmp, "harness.mjs"), "w", encoding="utf-8") as fh:
            fh.write(HARNESS)
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True,
                              text=True, timeout=120)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: chat read-aloud test")
            return 1
    print("PASS: chat read-aloud test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
