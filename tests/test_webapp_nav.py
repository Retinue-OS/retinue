#!/usr/bin/env python3
"""Behavioural tests for the navigation row (webapp/components/nav.js) and its
back button on the drill-downs.

The row heads every page, and on a drill-down — a chat, a project, an open
thread — it starts with a back button. The row never decides where back goes:
it dispatches `retinue-back`, and the page listening on the row does the
going (a chat opened cold goes home, a thread on the home closes in place).
These checks pin that contract under Node with a scripted DOM:

- `back` renders the button, and taking it away removes it again (the
  conversations card toggles it as a thread opens and closes);
- a plain press dispatches `retinue-back` and navigates nowhere; a modified
  press (new tab) is left to the link;
- a drill-down's path underlines its list (Conversations on a chat and
  on a thread's page);
- one tab, Conversations, where Chats and Threads were (issue #505): at
  Chats' place, to chats.html; the old `current` names still mark it;
- conversations.html without a thread goes to the Conversations page in
  place; closing a thread there goes back to the page of the app it was
  opened from, and one opened cold goes home (the first visible tab);
- with Zen hidden, a thread opened cold on the home page closes to the first
  tab too, never onto Zen; one opened from Zen by hand still closes in place;
- the tabs come in the instance's order (scripts/nav_layout.py), Contacts
  before News and Apps by default; hidden ones are left out, never all, and
  with another tab first that one is the default page and Zen (the home)
  links to `/zen`; while Zen is first it links to `/`, so links to a thread
  stay a hash change; a bare `/` goes to the first tab, a link to a thread
  at `/` to conversations.html and any other deep link to `/zen`, intact (root.js, checked in tests/test_nav_layout.py);
- a tab press is a plain link and always goes — on a page holding unsent
  input too: that input is kept on the device and waits in its field, so
  nothing is held and no note pops up at the bottom of the screen; the
  Android shell's Home press and wake navigate the same way;
- the conversations card shows the button only while a thread or the
  composer is open, and a press on the row unwinds exactly one entry — the
  element's own `retinue-back` (its minimize) still reaches the host once,
  not twice.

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

PRELUDE = r"""
import assert from 'node:assert/strict';

// ── A scripted DOM ───────────────────────────────────────────────────────────
// The shadow root hands out one stub per selector, so the test can press
// what the row wired up; whether a selector exists is read off innerHTML.
const registry = new Map();
class Stub {
  constructor() { this._l = new Map(); }
  addEventListener(t, f) { if (!this._l.has(t)) this._l.set(t, []); this._l.get(t).push(f); }
  fire(t, ev) { for (const f of this._l.get(t) || []) f(ev); }
}
class FakeShadow {
  constructor() { this.innerHTML = ''; this._stubs = new Map(); }
  querySelector(sel) {
    const present = sel === 'nav' ? this.innerHTML.includes('<nav')
      : sel === '[data-back]' ? this.innerHTML.includes('data-back')
      : sel === 'a[href="/settings.html"]' ? this.innerHTML.includes('href="/settings.html"') : false;
    if (!present) return null;
    if (!this._stubs.has(sel)) this._stubs.set(sel, new Stub());
    return this._stubs.get(sel);
  }
  querySelectorAll() { return []; }
}
class FakeElement {
  constructor() { this._attrs = new Map(); this._l = new Map(); this.shadowRoot = null; this.isConnected = true; this.style = {}; this.id = ''; }
  attachShadow() { this.shadowRoot = new FakeShadow(); return this.shadowRoot; }
  addEventListener(t, f) { if (!this._l.has(t)) this._l.set(t, []); this._l.get(t).push(f); }
  removeEventListener(t, f) { this._l.set(t, (this._l.get(t) || []).filter((g) => g !== f)); }
  dispatchEvent(ev) { for (const f of this._l.get(ev.type) || []) f(ev); return true; }
  getAttribute(n) { return this._attrs.has(n) ? this._attrs.get(n) : null; }
  setAttribute(n, v) {
    const before = this.getAttribute(n);
    this._attrs.set(n, String(v));
    if (this.attributeChangedCallback) this.attributeChangedCallback(n, before, String(v));
  }
  hasAttribute(n) { return this._attrs.has(n); }
  removeAttribute(n) {
    const before = this.getAttribute(n);
    this._attrs.delete(n);
    if (this.attributeChangedCallback) this.attributeChangedCallback(n, before, null);
  }
  toggleAttribute(n, on) {
    const want = on === undefined ? !this.hasAttribute(n) : !!on;
    if (want && !this.hasAttribute(n)) this.setAttribute(n, '');
    else if (!want && this.hasAttribute(n)) this.removeAttribute(n);
    return want;
  }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
const winListeners = new Map();
let navOnPage = null;
let note = null;
globalThis.HTMLElement = FakeElement;
globalThis.customElements = { define: (n, c) => registry.set(n, c), get: (n) => registry.get(n) };
globalThis.document = {
  addEventListener() {}, removeEventListener() {}, createElement: () => new FakeElement(),
  querySelector(sel) { return sel === 'retinue-nav' ? navOnPage : null; },
  getElementById() { return note; }, referrer: '',
  hidden: false, visibilityState: 'visible',
  body: { appendChild(el) { note = el; } },
};
globalThis.window = globalThis;
const assigned = [];
const replacedTo = [];
globalThis.location = { hash: '', pathname: '/', search: '', href: 'http://dash/', assign: (u) => { assigned.push(u); },
  replace: (u) => { replacedTo.push(u); } };
globalThis.addEventListener = (t, f) => { if (!winListeners.has(t)) winListeners.set(t, []); winListeners.get(t).push(f); };
globalThis.removeEventListener = () => {};
const fire = (type, detail) => { for (const f of winListeners.get(type) || []) f({ type, detail }); };
let backs = 0;
// The address moves as a browser's does: no URL (null or '', as the card's
// state-only stamps pass) keeps it, a fragment replaces the hash, and a path
// replaces the address and drops the hash. A stub that cleared the hash on a
// state-only stamp would close a deep link before any press could.
const moveTo = (url) => {
  if (url === null || url === undefined || url === '') return;
  const s = String(url);
  if (s.startsWith('#')) { location.hash = s; return; }
  const u = new URL(s, 'http://dash' + location.pathname);
  location.pathname = u.pathname;
  location.search = u.search;
  location.hash = u.hash;
};
globalThis.history = {
  length: 2,
  pushState(_s, _t, url) { moveTo(url); },
  replaceState(_s, _t, url) { moveTo(url); },
  back() { backs++; location.hash = ''; fire('popstate'); },
};
globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
globalThis.localStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
const session = new Map();
globalThis.sessionStorage = { getItem: (k) => (session.has(k) ? session.get(k) : null),
  setItem: (k, v) => { session.set(k, String(v)); }, removeItem: (k) => { session.delete(k); } };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node', mediaDevices: null }, configurable: true });
globalThis.CustomEvent = class { constructor(t, i = {}) { this.type = t; this.detail = i.detail; this.bubbles = !!i.bubbles; this.composed = !!i.composed; } };
globalThis.fetch = () => new Promise(() => {});   // the card's poll never answers here
globalThis.setInterval = () => 0;
globalThis.clearInterval = () => {};

const shell = await import('./shell.js');
const navMod = await import('./nav.js');
await import('./conversations.js');
const Nav = registry.get('retinue-nav');
const Card = registry.get('retinue-conversations');
assert.ok(Nav && Card, 'both elements registered themselves');

const press = (extra = {}) => {
  const ev = { button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false,
    prevented: false, preventDefault() { this.prevented = true; }, ...extra };
  return ev;
};
const mountNav = (attrs = {}) => {
  const nav = new Nav();
  for (const [k, v] of Object.entries(attrs)) nav._attrs.set(k, v);
  nav.connectedCallback();
  return nav;
};
const html = (nav) => nav.shadowRoot.innerHTML;

let passed = 0;
async function ok(name, fn) { await fn(); passed++; console.log('  ok  ' + name); }
"""

HARNESS = PRELUDE + r"""

await ok('a top-level page has no back button', () => {
  const nav = mountNav({ current: 'conversations' });
  assert.ok(!html(nav).includes('data-back'));
  assert.match(html(nav), /href="\/chats\.html" aria-current="page"/);
});

await ok('one Conversations tab where Chats and Threads were', () => {
  const nav = mountNav({ current: 'home' });
  const tabs = [...html(nav).matchAll(/<a class="tab" href="([^"]+)"[^>]*>([^<]+)<\/a>/g)].map((m) => [m[1], m[2]]);
  assert.deepEqual(tabs, [['/', 'Zen'], ['/chats.html', 'Conversations'], ['/projects.html', 'Projects'],
    ['/contacts.html', 'Contacts'], ['/news.html', 'News'], ['/apps.html', 'Apps']]);
  assert.ok(!/>Chats<|>Threads</.test(html(nav)));
  for (const old of ['chats', 'threads']) {
    assert.match(html(mountNav({ current: old })), /href="\/chats\.html" aria-current="page">Conversations</, old);
  }
});

await ok('the instance layout orders and hides the tabs; the first shown is the default page', () => {
  const ids = (lay) => navMod.arrangeTabs(lay).map((p) => p.id);
  assert.deepEqual(ids(null), ['home', 'conversations', 'projects', 'contacts', 'news', 'apps'], 'default');
  assert.deepEqual(ids({ order: ['news', 'home'], hidden: ['apps'] }),
    ['news', 'home', 'conversations', 'projects', 'contacts'], 'unnamed tabs keep their default place');
  assert.deepEqual(ids({ order: ['bogus', 'projects', 'projects'], hidden: [] }),
    ['home', 'conversations', 'projects', 'contacts', 'news', 'apps'], 'unknown ids and repeats dropped');
  const all = ['home', 'conversations', 'projects', 'contacts', 'news', 'apps'];
  assert.deepEqual(ids({ order: all, hidden: all }), ['home'], 'never no tab at all');
  // With another tab first, it is the default page and Zen is /zen; while Zen
  // is first it links to /, so thread links (/#conversation-…) stay in place.
  const lay = { order: ['conversations', 'home'], hidden: [] };
  assert.equal(navMod.defaultPage(lay).id, 'conversations');
  assert.equal(navMod.arrangeTabs(lay).find((p) => p.id === 'home').href, '/zen');
  assert.equal(navMod.arrangeTabs(null).find((p) => p.id === 'home').href, '/');
});

await ok('/ is the first tab: a bare / goes there, a deep link to /zen with it', () => {
  const at = (pathname, search = '', hash = '') => ({ pathname, search, hash });
  const conv = { order: ['conversations', 'home'], hidden: [] };
  // Zen first (the default): / is the home itself, nothing moves.
  assert.equal(navMod.rootTarget(at('/'), null), null);
  assert.equal(navMod.rootTarget(at('/', '', '#conversation-x'), null), null);
  // Another tab first: a bare / (start_url, the Home press, a back link) goes there.
  assert.equal(navMod.rootTarget(at('/'), conv), '/chats.html');
  assert.equal(navMod.rootTarget(at('/index.html'), conv), '/chats.html');
  // A link to a thread or the composer: to the thread's own page, which
  // closes back to where the user was or to the first tab — never to Zen.
  const T = 'a'.repeat(32);
  assert.equal(navMod.rootTarget(at('/', '', '#conversation-' + T), conv), '/conversations.html#conversation-' + T);
  assert.equal(navMod.rootTarget(at('/', '', '#new'), conv), '/conversations.html#new');
  assert.equal(navMod.rootTarget(at('/', '', '#new?project=p1'), conv), '/conversations.html#new?project=p1');
  // Any other deep link at / is the attention list's: to /zen, intact.
  assert.equal(navMod.rootTarget(at('/', '', '#conversation-abc'), conv), '/zen#conversation-abc');
  assert.equal(navMod.rootTarget(at('/', '?wake=1', '#conversation-' + T), conv), '/zen?wake=1#conversation-' + T);
  assert.equal(navMod.rootTarget(at('/', '?item=t1'), conv), '/zen?item=t1');
  assert.equal(navMod.rootTarget(at('/', '?wake=1'), conv), '/zen?wake=1');
  // Zen hidden: a deep link still reaches the home's page.
  assert.equal(navMod.rootTarget(at('/', '?digest=x'), { order: ['news'], hidden: ['home'] }), '/zen?digest=x');
  // /zen and every other page stay where they are.
  assert.equal(navMod.rootTarget(at('/zen'), conv), null);
  assert.equal(navMod.rootTarget(at('/projects.html'), conv), null);
});

await ok('/zen underlines the Zen tab', () => {
  const before = location.pathname;
  location.pathname = '/zen';
  assert.match(html(mountNav({})), /href="\/" aria-current="page">Zen</);
  location.pathname = before;
});

await ok('`back` renders the button first in the row, and it comes and goes', () => {
  const nav = mountNav({ current: 'home' });
  assert.ok(!html(nav).includes('data-back'));
  nav.toggleAttribute('back', true);
  assert.ok(html(nav).includes('data-back'), 'shown once set after upgrade');
  assert.ok(html(nav).indexOf('data-back') < html(nav).indexOf('class="tabs"'), 'before the tabs');
  nav.toggleAttribute('back', false);
  assert.ok(!html(nav).includes('data-back'), 'gone once taken away');
});

await ok('a plain press dispatches retinue-back and navigates nowhere', () => {
  const nav = mountNav({ back: '', current: 'chats' });
  let got = null;
  nav.addEventListener('retinue-back', (e) => { got = e; });
  const before = location.href;
  const ev = press();
  nav.shadowRoot.querySelector('[data-back]').fire('click', ev);
  assert.ok(got, 'the page hears it');
  assert.ok(got.bubbles && got.composed, 'bubbling and composed');
  assert.ok(ev.prevented, 'the link does not follow');
  assert.equal(location.href, before);
});

await ok('a modified press is left to the link', () => {
  const nav = mountNav({ back: '' });
  let got = 0;
  nav.addEventListener('retinue-back', () => { got++; });
  for (const mod of [{ metaKey: true }, { ctrlKey: true }, { button: 1 }]) {
    const ev = press(mod);
    nav.shadowRoot.querySelector('[data-back]').fire('click', ev);
    assert.ok(!ev.prevented);
  }
  assert.equal(got, 0);
});

await ok("a drill-down's path underlines its list", () => {
  location.pathname = '/chat.html';
  assert.match(html(mountNav({ back: '' })), /href="\/chats\.html" aria-current="page"/);
  location.pathname = '/conversations.html';
  assert.match(html(mountNav({ back: '' })), /href="\/chats\.html" aria-current="page"/);
  location.pathname = '/project.html';
  assert.match(html(mountNav({ back: '' })), /href="\/projects\.html" aria-current="page"/);
  location.pathname = '/';
});

await ok('a tab press is a plain link: nothing holds it, nothing pops up', () => {
  const nav = mountNav({ back: '', current: 'chats' });
  assert.ok(!('registerUnsavedCheck' in shell) && !('shellEventHeld' in shell),
    'there is no guard left to register with');
  const row = nav.shadowRoot.querySelector('nav');
  const tab = { closest: () => ({ hasAttribute: () => false }) };
  const ev = press({ target: tab });
  row.fire('click', ev);
  assert.ok(!ev.prevented, 'the link follows');
  assert.ok(!(row._l.get('click') || []).length, "the row wires no click handler of its own: the links are the browser's");
  assert.ok(!/press again/.test(html(nav)), 'and says nothing about pressing again');
  assert.equal(note, null, 'no note was ever put on the page');
});

await ok("the shell's Home press and wake navigate, whatever the page holds", () => {
  // The home claims the events for itself; every other page goes there.
  assigned.length = 0;
  fire('retinue-shell', { type: 'home' });
  fire('retinue-shell', { type: 'wake' });
  fire('retinue-shell', { type: 'other' });
  assert.deepEqual(assigned, ['/', '/?wake=1']);
  assert.equal(note, null, 'no note');
});

await ok('the conversations card shows back only while a thread or the composer is open', () => {
  navOnPage = new FakeElement();
  location.hash = '';
  const card = new Card();
  card.render = function () { this._reflectView(this._active ? 'thread' : (this._composing ? 'composer' : 'list')); };
  card.connectedCallback();
  assert.ok(!navOnPage.hasAttribute('back'), 'the list: no back');
  card._showThread('a'.repeat(32));
  assert.ok(navOnPage.hasAttribute('back'), 'a thread: back');
  card._showList();
  assert.ok(!navOnPage.hasAttribute('back'), 'the list again: no back');
  card._showComposer();
  assert.ok(navOnPage.hasAttribute('back'), 'the composer: back');
  card.disconnectedCallback();
  navOnPage = null;
});

await ok("a press on the row unwinds one entry; the element's own back still reaches the host once", () => {
  navOnPage = new FakeElement();
  location.hash = '';
  const card = new Card();
  card.render = function () { this._reflectView(this._active ? 'thread' : (this._composing ? 'composer' : 'list')); };
  card.connectedCallback();
  card._openThread('a'.repeat(32));
  assert.ok(card._pushDepth > 0, 'opening pushed an entry');
  backs = 0;
  navOnPage.dispatchEvent(new CustomEvent('retinue-back', { bubbles: true, composed: true }));
  assert.equal(backs, 1, 'the row: one step back');
  card._openThread('b'.repeat(32));
  backs = 0;
  card.dispatchEvent(new CustomEvent('retinue-back', { bubbles: true, composed: true }));
  assert.equal(backs, 1, "the element's minimize: one step back, not two");
  card.disconnectedCallback();
  navOnPage = null;
});

await ok('a deep-linked thread closes in place, without leaving the page', () => {
  navOnPage = new FakeElement();
  location.hash = '#conversation-' + 'c'.repeat(32);
  const card = new Card();
  card.render = function () { this._reflectView(this._active ? 'thread' : (this._composing ? 'composer' : 'list')); };
  card.connectedCallback();
  assert.ok(navOnPage.hasAttribute('back'), 'opened on the thread: back');
  assert.equal(location.hash, '#conversation-' + 'c'.repeat(32), 'the deep link stays until the press');
  backs = 0;
  navOnPage.dispatchEvent(new CustomEvent('retinue-back', {}));
  assert.equal(backs, 0, 'no history step out of the app');
  assert.equal(location.hash, '', 'the hash is dropped in place');
  assert.ok(!navOnPage.hasAttribute('back'), 'the list: no back');
  card.disconnectedCallback();
  navOnPage = null;
});

await ok('conversations.html: a thread stays, no thread goes to the Conversations page in place', () => {
  const mk = () => {
    const card = new Card();
    card._attrs.set('full', '');
    card._attrs.set('list-href', '/chats.html');
    card.render = function () { this._reflectView(this._active ? 'thread' : (this._composing ? 'composer' : 'list')); };
    return card;
  };
  navOnPage = new FakeElement();
  location.pathname = '/conversations.html';
  // No thread in the address: off to the list, the address replaced.
  location.hash = '';
  replacedTo.length = 0;
  let card = mk();
  card.connectedCallback();
  assert.deepEqual(replacedTo, ['/chats.html']);
  // A thread (an old link, a push): it opens, with back.
  location.hash = '#conversation-' + 'd'.repeat(32);
  replacedTo.length = 0;
  card = mk();
  card.connectedCallback();
  assert.equal(card._active, 'd'.repeat(32));
  assert.deepEqual(replacedTo, [], 'the thread stays');
  assert.ok(navOnPage.hasAttribute('back'));
  // Back from a deep link (nothing of the app behind it): home, the first
  // tab — here Zen, the default layout — in place.
  backs = 0;
  navOnPage.dispatchEvent(new CustomEvent('retinue-back', {}));
  assert.equal(backs, 0);
  assert.deepEqual(replacedTo, ['/']);
  card.disconnectedCallback();
  // Opened from the Conversations page: back is a step back to it.
  navOnPage = new FakeElement();
  location.hash = '#conversation-' + 'e'.repeat(32);
  document.referrer = 'http://dash/chats.html';
  replacedTo.length = 0;
  card = mk();
  card.connectedCallback();
  backs = 0;
  navOnPage.dispatchEvent(new CustomEvent('retinue-back', {}));
  assert.equal(backs, 1, 'one step back, to the list as it was left');
  assert.deepEqual(replacedTo, []);
  card.disconnectedCallback();
  // Opened from any other page of the app (a project): back there too.
  navOnPage = new FakeElement();
  location.hash = '#conversation-' + 'e'.repeat(32);
  document.referrer = 'http://dash/project.html?id=p1';
  card = mk();
  card.connectedCallback();
  backs = 0;
  navOnPage.dispatchEvent(new CustomEvent('retinue-back', {}));
  assert.equal(backs, 1, 'one step back, to the project');
  assert.deepEqual(replacedTo, []);
  // The kinds the Conversations page leaves out are listed here, by address.
  location.hash = '';
  location.search = '?list=cowork';
  replacedTo.length = 0;
  card = mk();
  card.connectedCallback();
  assert.deepEqual(replacedTo, [], 'stays, listing them');
  assert.equal(card._scope, 'cowork');
  assert.ok(card._filterHtml().includes('data-scope="edits"') && !card._filterHtml().includes('data-scope="active"'));
  card.disconnectedCallback();
  location.search = '';
  // The composer (#new) opens too.
  location.hash = '#new';
  replacedTo.length = 0;
  card = mk();
  card.connectedCallback();
  assert.equal(card._composing, true);
  assert.deepEqual(replacedTo, []);
  card.disconnectedCallback();
  document.referrer = '';
  location.hash = '';
  location.pathname = '/';
  navOnPage = null;
});

await ok('Zen first: a referrer of / is the home, a page of the app', () => {
  navMod.newPageForTests();
  assert.equal(navMod.openedFromApp({ pathname: '/conversations.html', href: 'http://dash/conversations.html' }, 'http://dash/'), true);
  navMod.newPageForTests();
});

await ok("the gear opens the app's own settings page inside the app, and is a plain link elsewhere", () => {
  const gearOf = (nav) => nav.shadowRoot.querySelector('a[href="/settings.html"]');
  // A browser, or an app without a page of its own: the link follows.
  let opened = [];
  delete window.RetinueShell;
  let ev = press();
  gearOf(mountNav({ current: 'home' })).fire('click', ev);
  assert.ok(!ev.prevented, 'a browser follows the link');
  window.RetinueShell = { platform: 'android', openSettings: (s) => { opened.push(s); } };
  ev = press();
  gearOf(mountNav({ current: 'home' })).fire('click', ev);
  assert.ok(!ev.prevented, 'RetinueShell/3: the dashboard page still');
  assert.deepEqual(opened, []);
  // RetinueShell/4: the app's page opens and the link does not follow.
  window.RetinueShell.settingsPage = true;
  ev = press();
  gearOf(mountNav({ current: 'home' })).fire('click', ev);
  assert.ok(ev.prevented, 'the app opens its page');
  assert.deepEqual(opened, [undefined]);
  // A modified press is the link's, as anywhere.
  ev = press({ ctrlKey: true });
  gearOf(mountNav({ current: 'home' })).fire('click', ev);
  assert.ok(!ev.prevented);
  assert.equal(opened.length, 1);
  delete window.RetinueShell;
});

console.log(`${passed} checks passed`);
process.exit(0);
"""


# The same card with Zen hidden (the layout the gateway writes into nav.js):
# a thread opened on the home page must never close onto it.
HIDDEN_LAYOUT = '{"order":["home","conversations","projects","contacts","news","apps"],"hidden":["home"]}'
HARNESS_HIDDEN = PRELUDE + r"""
const T = 'f'.repeat(32);
const mkHome = () => {
  const card = new Card();
  card._attrs.set('viewer', '');
  card.render = function () { this._reflectView(this._active ? 'thread' : (this._composing ? 'composer' : 'list')); };
  return card;
};
assert.equal(navMod.defaultPage().id, 'conversations', 'the layout is in force');

await ok('Zen hidden: a thread opened cold on the home closes to the first tab, not to Zen', () => {
  navOnPage = new FakeElement();
  location.pathname = '/zen';
  location.hash = '#conversation-' + T;
  document.referrer = '';
  replacedTo.length = 0;
  const card = mkHome();
  card.connectedCallback();
  assert.equal(card._active, T);
  assert.ok(card._leavesOnClose(), "a Bin's Undo waits for the page the user lands on");
  backs = 0;
  navOnPage.dispatchEvent(new CustomEvent('retinue-back', {}));
  assert.equal(backs, 0, 'no step out of the app');
  assert.deepEqual(replacedTo, ['/chats.html'], 'home: the first visible tab');
  card.disconnectedCallback();
});

await ok('Zen hidden: a thread reached from another page of the app goes back there', () => {
  navOnPage = new FakeElement();
  location.pathname = '/zen';
  location.hash = '#conversation-' + T;
  document.referrer = 'http://dash/projects.html';
  replacedTo.length = 0;
  const card = mkHome();
  card.connectedCallback();
  backs = 0;
  navOnPage.dispatchEvent(new CustomEvent('retinue-back', {}));
  assert.equal(backs, 1, 'one step back, to the projects');
  assert.deepEqual(replacedTo, []);
  card.disconnectedCallback();
  document.referrer = '';
});

await ok('Zen hidden: a thread the user opened on Zen itself (visited by hand) closes in place', () => {
  navOnPage = new FakeElement();
  location.pathname = '/zen';
  location.hash = '';
  replacedTo.length = 0;
  const card = mkHome();
  card.connectedCallback();
  card._openThread(T);
  assert.ok(!card._leavesOnClose());
  backs = 0;
  navOnPage.dispatchEvent(new CustomEvent('retinue-back', {}));
  assert.equal(backs, 1, 'one step back, onto the list shown before');
  assert.deepEqual(replacedTo, []);
  card.disconnectedCallback();
});

await ok("Zen hidden: the thread's own page closes a cold link to the first tab", () => {
  navOnPage = new FakeElement();
  location.pathname = '/conversations.html';
  location.hash = '#conversation-' + T;
  replacedTo.length = 0;
  const card = new Card();
  card._attrs.set('full', '');
  card._attrs.set('list-href', '/chats.html');
  card.render = function () { this._reflectView(this._active ? 'thread' : (this._composing ? 'composer' : 'list')); };
  card.connectedCallback();
  navOnPage.dispatchEvent(new CustomEvent('retinue-back', {}));
  assert.deepEqual(replacedTo, ['/chats.html']);
  card.disconnectedCallback();
});


await ok("Zen hidden: a link root.js forwarded from / counts as cold unless / was reached from the app", () => {
  const here = (path, hash = '') => ({ pathname: path, href: 'http://dash' + path + hash });
  const hop = (ref) => session.set('retinue-root-hop', JSON.stringify({ to: '/conversations.html', ref, at: Date.now() }));
  // From outside (webmail in the same tab): / had no app referrer.
  navMod.newPageForTests(); hop('https://mail.example/');
  assert.equal(navMod.openedFromApp(here('/conversations.html'), 'http://dash/'), false, 'outside: cold');
  navMod.newPageForTests(); hop('');
  assert.equal(navMod.openedFromApp(here('/conversations.html'), 'http://dash/'), false, 'no referrer: cold');
  navMod.newPageForTests(); session.delete('retinue-root-hop');
  assert.equal(navMod.openedFromApp(here('/conversations.html'), 'http://dash/'), false, 'no record: cold');
  // A link in a project's page: / was reached from the app.
  navMod.newPageForTests(); hop('http://dash/project.html?id=p1');
  assert.equal(navMod.openedFromApp(here('/conversations.html'), 'http://dash/'), true, 'from the app: back');
  // A link in another thread (the same page, another document): back to it.
  navMod.newPageForTests(); hop('http://dash/conversations.html#conversation-' + 'a'.repeat(32));
  assert.equal(navMod.openedFromApp(here('/conversations.html'), 'http://dash/'), true, 'from a thread: back');
  // A stale record, or one for another page, counts for nothing.
  navMod.newPageForTests();
  session.set('retinue-root-hop', JSON.stringify({ to: '/conversations.html', ref: 'http://dash/projects.html', at: Date.now() - 60000 }));
  assert.equal(navMod.openedFromApp(here('/conversations.html'), 'http://dash/'), false, 'stale');
  navMod.newPageForTests();
  session.set('retinue-root-hop', JSON.stringify({ to: '/zen', ref: 'http://dash/projects.html', at: Date.now() }));
  assert.equal(navMod.openedFromApp(here('/conversations.html'), 'http://dash/'), false, 'another page');
  // A plain in-app referrer needs no record.
  navMod.newPageForTests();
  assert.equal(navMod.openedFromApp(here('/conversations.html'), 'http://dash/chats.html'), true);
  assert.equal(navMod.openedFromApp(here('/conversations.html'), 'http://dash/conversations.html'), false, 'the same page: cold');
  navMod.newPageForTests();
});

await ok('Zen hidden: the thread page forwarded from / by an outside link closes to the first tab', () => {
  navOnPage = new FakeElement();
  location.pathname = '/conversations.html';
  location.href = 'http://dash/conversations.html#conversation-' + T;
  location.hash = '#conversation-' + T;
  document.referrer = 'http://dash/';
  navMod.newPageForTests();
  session.set('retinue-root-hop', JSON.stringify({ to: '/conversations.html', ref: '', at: Date.now() }));
  replacedTo.length = 0;
  const card = new Card();
  card._attrs.set('full', '');
  card._attrs.set('list-href', '/chats.html');
  card.render = function () { this._reflectView(this._active ? 'thread' : (this._composing ? 'composer' : 'list')); };
  card.connectedCallback();
  assert.equal(session.has('retinue-root-hop'), false, 'the record is used up at once');
  backs = 0;
  navOnPage.dispatchEvent(new CustomEvent('retinue-back', {}));
  assert.equal(backs, 0, 'no step back out of the dashboard');
  assert.deepEqual(replacedTo, ['/chats.html']);
  card.disconnectedCallback();
  document.referrer = '';
  location.href = 'http://dash/';
});

await ok('Zen hidden: the home card wires its back-forward-cache guard', () => {
  navOnPage = new FakeElement();
  location.pathname = '/zen';
  location.hash = '#conversation-' + T;
  const card = mkHome();
  card.connectedCallback();
  assert.equal(typeof card._onShow, 'function', 'pageshow resets the leaving flag');
  card._leaving = true;
  card._onShow({ persisted: true });
  assert.equal(card._leaving, false);
  card.disconnectedCallback();
});

await ok("a Bin's Undo left by a thread page is offered on whatever page the user lands on", () => {
  const doc = JSON.stringify({ url: '/conversations/x/flags', before: { binned: false }, text: 'Moved to the Bin · X', at: Date.now() });
  // The Conversations list adopts it itself (chats.js): the row leaves it.
  location.pathname = '/chats.html';
  navMod.newPageForTests(); session.set('retinue-move-undo', doc);
  mountNav({ current: 'conversations' });
  assert.equal(session.get('retinue-move-undo'), doc, "left for chats.js");
  // Any other page: the row takes it up.
  for (const path of ['/projects.html', '/project.html', '/zen', '/news.html']) {
    location.pathname = path;
    navMod.newPageForTests(); session.set('retinue-move-undo', doc);
    mountNav({});
    assert.equal(session.has('retinue-move-undo'), false, path + ' takes it up');
  }
  session.delete('retinue-move-undo');
  location.pathname = '/';
});

console.log(`${passed} checks passed (Zen hidden)`);
process.exit(0);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the nav.js behaviour test needs it")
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
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True, text=True)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: nav.js behaviour test")
            return 1
        # Again with Zen hidden, nav.js served as the gateway serves it then.
        nav_path = os.path.join(tmp, "nav.js")
        with open(nav_path, encoding="utf-8") as fh:
            nav_src = fh.read()
        assert "/*__NAV_LAYOUT__*/null" in nav_src
        with open(nav_path, "w", encoding="utf-8") as fh:
            fh.write(nav_src.replace("/*__NAV_LAYOUT__*/null", HIDDEN_LAYOUT))
        with open(os.path.join(tmp, "harness-hidden.mjs"), "w", encoding="utf-8") as fh:
            fh.write(HARNESS_HIDDEN)
        proc = subprocess.run([node, "harness-hidden.mjs"], cwd=tmp, capture_output=True, text=True)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: nav.js behaviour test (Zen hidden)")
            return 1
    print("PASS: nav.js behaviour test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
