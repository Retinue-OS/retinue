#!/usr/bin/env python3
"""Behavioural tests for the sorting on the Conversations page
(webapp/components/chats.js; docs/chat-triage.md, docs/dashboard.md
"Conversations"), on the scripted DOM and fetch of
tests/test_webapp_chat_list.py. There is no separate triage view any more
(issue #505): the Desk is always shown sorted. Pins:

  * opening the page asks for the stored sorting (GET /chats/triage) and
    presses nothing; the Triage button presses (POST /chats/triage {}) and
    Sort again posts {again: true}; a refused press says why;
  * the Desk's sections from the stored entries: Needs you (`action`; the
    row opens the chat on Ara's pane where her note is), Proposed for the
    Shelf (`archive`), Proposed for the Bin (`delete`) and New arrivals —
    a chat with no word, one whose sorting failed, one spoken in since, or
    one the user wrote in since; an archived chat is not on the Desk; a
    Bin proposal for a person's chat is shown as a Shelf proposal;
  * the sorting's note and Ara's — on its way, written, or not come;
  * the Sorting disclosure: the run's status (or the sweep's, where the
    gateway states one), Sort again and the feedback on the sorting;
  * the poll runs while work is open, and the list is fetched again once
    the sorting is done;
  * Shelve all / Bin all act on the rows on screen, one request each, with
    ONE Undo; nothing is erased;
  * a section closes on its heading — count kept, rows and its button gone
    — and stays closed on this device;
  * multi-select across the sections: Select all per section, the bar acts
    on what is selected, a closed section's rows are in no selection;
  * a #triage link lands on the Desk, its hash dropped in place.

Standalone like the rest of the suite. Needs `node` on PATH; without it the
test reports a skip and passes.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
COMPONENTS = os.path.join(HERE, "..", "webapp", "components")
FIXTURE = os.path.join(HERE, "..", "webapp", "data", "chats.json")


def _list_harness() -> str:
    """The chat list test's scripted DOM, fetch and helpers — everything up
    to its own checks."""
    spec = importlib.util.spec_from_file_location(
        "test_webapp_chat_list", os.path.join(HERE, "test_webapp_chat_list.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    harness = mod.HARNESS
    cut = harness.index("const LIST = [")
    return harness[:cut]


CHECKS = r"""
const takeTri = (method, what) => take((w) => w.method === method && w.url === '/chats/triage', what);

const LIST = [
  chat('u1', { unread: 1, list_group: 'unread', inbound_seq: 7, last: { ts: '2026-11-21T09:00:00Z', direction: 'in', text: 'invoice' } }),
  chat('u2', { unread: 2, list_group: 'unread', inbound_seq: 3, last: { ts: '2026-11-20T09:00:00Z', direction: 'in', text: 'receipt' } }),
  chat('u3', { unread: 1, list_group: 'unread', inbound_seq: 4, last: { ts: '2026-11-19T09:00:00Z', direction: 'in', text: 'promo' } }),
  chat('u4', { unread: 1, list_group: 'unread', inbound_seq: 2, last: { ts: '2026-11-18T09:00:00Z', direction: 'in', text: 'new' } }),
  chat('r1', { unread: 0, list_group: 'read', inbound_seq: 9 }),
  chat('a1', { unread: 0, list_group: 'archived', archived: true }),
];
const RUNNING = {
  enabled: true, running: true,
  run: { state: 'running', total: 4, sorted: 1, failed: 0 },
  entries: { u1: { bucket: 'action', note: 'Pay the plumber by Friday.', reply: true, seq: 7, run: 'r', followup: { state: 'working' } } },
};
const DONE = {
  enabled: true, running: false,
  run: { state: 'done', total: 4, sorted: 3, failed: 1, finished: '2026-11-21T09:30:00Z' },
  entries: {
    u1: { bucket: 'action', note: 'Pay the plumber by Friday.', reply: true, seq: 7, run: 'r',
          followup: { state: 'done', text: 'The invoice is CHF 320, due Friday. <b>I staged</b> a reply.' } },
    u2: { bucket: 'archive', note: 'Receipt for the train ticket.', seq: 3, run: 'r' },
    u3: { bucket: 'delete', note: 'Advertising.', seq: 4, run: 'r' },
    u4: { bucket: null, error: 'the sorting did not complete', seq: 2, run: 'r' },
    r1: { bucket: 'archive', note: 'Old.', seq: 8, run: 'r' },
    a1: { bucket: 'delete', note: 'x', seq: 5, run: 'r' },
  },
};
const sectionOf = (h, sec) => sectionHtml(h, sec);
const ids = (h) => allRowIds(h);
const clone = (x) => JSON.parse(JSON.stringify(x));

await ok('opening the page asks for the stored sorting and presses nothing; Triage is beside the places', async () => {
  const el = await mount(payload(LIST), clone(DONE));
  assert.ok(!wire.some((w) => w.method === 'POST'), 'no press');
  const h = html(el);
  assert.ok(/<div class="list-head">.*data-triage="run"[^>]*>Triage<\/button>/s.test(h), h);
  assert.ok(!h.includes('role="tablist"') && !h.includes('data-triage="open"'), 'no separate view');
});

await ok('the Desk in sections: Needs you, Proposed for the Shelf, for the Bin, New arrivals', async () => {
  const el = await mount(payload(LIST), clone(DONE));
  const h = html(el);
  const order = [...h.matchAll(/<section class="tri-sec ([a-z]+)/g)].map((m) => m[1]);
  assert.deepEqual(order, ['action', 'archive', 'delete', 'fresh'], h);
  const action = sectionOf(h, 'action');
  assert.deepEqual(ids(action), ['u1']);
  assert.ok(action.includes('Needs you — see Ara'), action);
  assert.ok(action.includes('href="/chat.html?id=u1&pane=ara"'), 'an action chat with Ara\'s note opens on her pane');
  assert.ok(action.includes('<b>Ara:</b> The invoice is CHF 320, due Friday. &lt;b&gt;I staged&lt;/b&gt; a reply.'));
  const shelfP = sectionOf(h, 'archive');
  assert.ok(shelfP.includes('Proposed for the Shelf'));
  assert.deepEqual(ids(shelfP), ['u2']);
  assert.ok(shelfP.includes('Receipt for the train ticket.'), 'the sorting\'s note under the row');
  assert.ok(shelfP.includes('data-tri-all="archive">Shelve all</button>'), shelfP);
  const binP = sectionOf(h, 'delete');
  assert.ok(binP.includes('Proposed for the Bin'));
  assert.deepEqual(ids(binP), ['u3']);
  assert.ok(binP.includes('data-tri-all="delete">Bin all</button>'), binP);
  const fresh = sectionOf(h, 'fresh');
  assert.ok(fresh.includes('New arrivals'));
  // r1's word is stale (a message since): it is a new arrival again.
  assert.deepEqual(ids(fresh), ['u4', 'r1'], 'unread first, then read');
  assert.ok(fresh.includes('Not sorted: the sorting did not complete.'));
  assert.ok(fresh.includes('A new message came in since it was sorted.'));
  assert.ok(!ids(h).includes('a1'), 'an archived chat is not on the Desk');
  // The list's own row: its swipes and tray, by the group it is in.
  assert.deepEqual(rowAttrs(h, 'u1'), { quick: 'read', left: '' });
  assert.deepEqual(trayOf(h, 'u1'), ['star', 'read', 'archive', 'mute', 'bin']);
});

await ok('a delete word on a protected chat is shown as a Shelf proposal (issue #505)', async () => {
  const list = LIST.map((c) => (c.id === 'u3' ? { ...c, protected: true } : c));
  const el = await mount(payload(list), clone(DONE));
  const h = html(el);
  assert.deepEqual(ids(sectionOf(h, 'archive')), ['u2', 'u3'], h);
  assert.ok(!h.includes('tri-sec delete'), 'no Bin section for a person');
});

await ok('the press: POST {}, the status while it sorts, the poll, the list fetched again once done', async () => {
  const el = await mount(payload(LIST), { enabled: true, entries: {} });
  el._startTriage(false);
  const post = takeTri('POST', 'the press');
  assert.deepEqual(post.body, {});
  post.answer(clone(RUNNING), 202);
  await settle();
  assert.ok(el._triTimer, 'it polls while the run works');
  clearTimeout(el._triTimer); el._triTimer = null;
  let h = html(el);
  assert.ok(h.includes('<details class="sorting" data-sorting open>'), 'the disclosure opens on a press');
  assert.ok(h.includes('Sorting 1 of 4 chats… Ara is still writing her note on 1 chat.'), h);
  assert.ok(h.includes('data-triage="again" disabled'), 'no second press while it sorts');
  el._pollTriage();
  takeTri('GET', 'the poll').answer(clone(DONE));
  await settle();
  takeList().answer(payload(LIST));  // the sorting finished: the list too
  await settle();
  h = html(el);
  assert.ok(/Sorted \S+ \S+ ago\. 1 could not be sorted\./.test(h), h);
  assert.ok(!h.includes('ago ago'), h);
  assert.equal(el._triTimer, null, 'nothing open: no further poll');
});

await ok('the sweep\'s word, where the gateway gives one, is the Sorting line', async () => {
  const { sweepText } = await import('./chats.js');
  assert.equal(sweepText(null), '');
  assert.equal(sweepText({ entries: {} }), '', 'a gateway before the sweep says nothing');
  assert.equal(sweepText({ sweep: { running: true } }), 'Sorting now…');
  const last = new Date(Date.now() - 2 * 3600000).toISOString();
  const next = new Date(Date.now() + 3600000).toISOString();
  const t = sweepText({ sweep: { running: false, last_at: last, next_at: next } });
  assert.ok(/^Sorted 2 h ago · next \S+/.test(t), t);
  assert.equal(sweepText({ sweep: { running: false, last_at: null, next_at: 'bogus' } }), '');
  const capped = sweepText({ sweep: { running: false, last_at: last, next_at: null, unsorted: 37 } });
  assert.ok(/^Sorted 2 h ago · 37 more not sorted yet$/.test(capped), capped);
  const el = await mount(payload(LIST), { ...clone(DONE), sweep: { running: true, last_at: null, next_at: null } });
  // A running sweep is busy (triageBusy): the line says so, and it polls.
  assert.ok(html(el).includes('<span class="sorting-line busy">Sorting now…</span>'), html(el));
  clearTimeout(el._triTimer); el._triTimer = null;
});

await ok('a running sweep keeps the page polling, and its end reloads the list', async () => {
  const { triageBusy } = await import('./chats.js');
  assert.equal(triageBusy({ entries: {}, sweep: { running: true } }), true, 'the sweep alone is busy');
  assert.equal(triageBusy({ entries: {}, sweep: { running: false } }), false);
  assert.equal(triageBusy({ entries: {}, sweep: 'odd' }), false, 'read defensively');
  const el = await mount(payload(LIST), { ...clone(DONE), sweep: { running: true, last_at: null, next_at: null } });
  assert.ok(el._triTimer, 'a poll is scheduled while the sweep runs');
  clearTimeout(el._triTimer); el._triTimer = null;
  el._pollTriage();
  takeTri('GET', 'the poll').answer({ ...clone(DONE), sweep: { running: false, last_at: null, next_at: null } });
  await settle();
  takeList().answer(payload(LIST));  // the sweep finished: the list too
  await settle();
  assert.equal(el._triTimer, null, 'nothing open: no further poll');
});

await ok('Sort again presses with again; a refused press says why', async () => {
  const el = await mount(payload(LIST), clone(DONE));
  el._startTriage(true);
  const post = takeTri('POST', 'the second press');
  assert.deepEqual(post.body, { again: true });
  post.answer({ error: 'chat triage is switched off (CHAT_TRIAGE)' }, 409);
  await settle();
  await settle();
  assert.ok(html(el).includes('Triage could not start: chat triage is switched off (CHAT_TRIAGE).'), html(el));
});

await ok('no second press while Ara still writes a note, though the sorting is done', async () => {
  const writing = clone(DONE);
  writing.entries.u1.followup = { state: 'working' };
  writing.busy = true;
  const el = await mount(payload(LIST), writing);
  assert.ok(html(el).includes('data-triage="again" disabled'), html(el));
  clearTimeout(el._triTimer); el._triTimer = null;
  const idle = clone(DONE);
  idle.busy = false;
  el._tri = idle;
  el._rerender();
  assert.ok(!html(el).includes('data-triage="again" disabled'));
});

await ok('Shelve all: one request per row on screen, one Undo for all', async () => {
  const el = await mount(payload(LIST), clone(DONE));
  const run = el._sectionAll('archive');
  await settle();
  const post = take((w) => w.method === 'POST' && w.url === '/chats/u2/flags', 'the shelve');
  assert.deepEqual(post.body, { archived: true });
  post.answer({ id: 'u2', archived: true, muted: false, starred: false });
  await run;
  await settle();
  assert.ok(!ids(html(el)).includes('u2'), 'the shelved row leaves the Desk at once');
  assert.ok(toast && toast.undo && /Shelved 1/.test(toast.text), JSON.stringify(toast));
  toast.undo();
  await settle();
  const back = take((w) => w.method === 'POST' && w.url === '/chats/u2/flags', 'the undo');
  assert.deepEqual(back.body, { archived: false, muted: false, starred: false });
  back.answer({ id: 'u2', archived: false, muted: false, starred: false });
  await settle();
  await settle();
  assert.deepEqual(ids(sectionOf(html(el), 'archive')), ['u2'], 'Undo puts it back');
  dismissUndo();
});

await ok('Bin all: progress counts up per answer, from the tap on until the last (#495)', async () => {
  const two = clone(DONE);
  two.entries.u4 = { bucket: 'delete', note: 'More advertising.', seq: 2, run: 'r' };
  const el = await mount(payload(LIST), two);
  const run = el._sectionAll('delete');
  assert.ok(sectionOf(html(el), 'delete').includes('aria-busy="true">Binning… 0 of 2</button>'), sectionOf(html(el), 'delete'));
  await settle();
  const first = take((w) => w.method === 'POST' && w.url === '/chats/u3/flags', 'the first bin');
  first.answer({ id: 'u3', archived: true, muted: false, starred: false, binned_at: '2026-12-14T10:00:00Z' });
  await settle();
  assert.ok(html(el).includes('aria-busy="true">Binning… 1 of 2</button>'), html(el));
  const second = take((w) => w.method === 'POST' && w.url === '/chats/u4/flags', 'the second bin');
  second.answer({ id: 'u4', archived: true, muted: false, starred: false, binned_at: '2026-12-14T10:00:00Z' });
  await run;
  await settle();
  assert.ok(!html(el).includes('Binning…'), 'gone once all answered');
  dismissUndo();
});

await ok('Bin all: one request per row, one Undo for all, nothing erased (issue #505)', async () => {
  const el = await mount(payload(LIST), clone(DONE));
  const run = el._sectionAll('delete');
  // The progress shows from the tap on, in place of the button (#495).
  const under = sectionOf(html(el), 'delete');
  assert.ok(under.includes('aria-busy="true">Binning… 0 of 1</button>'), under);
  assert.ok(!under.includes('data-tri-all='), 'no second Bin all while one runs');
  await settle();
  const post = take((w) => w.method === 'POST' && w.url === '/chats/u3/flags', 'the bin');
  assert.deepEqual(post.body, { binned: true });
  post.answer({ id: 'u3', archived: true, muted: false, starred: false, binned_at: '2026-12-14T10:00:00Z' });
  await run;
  await settle();
  assert.ok(!html(el).includes('Binning…'), 'the progress is gone once all answered');
  assert.ok(!wire.some((w) => w.url.endsWith('/delete')), 'nothing erased');
  assert.ok(!ids(html(el)).includes('u3'), 'the binned row leaves the Desk');
  assert.ok(toast && toast.undo && /Moved to the Bin 1/.test(toast.text), JSON.stringify(toast));
  toast.undo();
  await settle();
  const back = take((w) => w.method === 'POST' && w.url === '/chats/u3/flags', 'the undo');
  assert.deepEqual(back.body, { archived: false, muted: false, starred: false, binned: false });
  back.answer({ id: 'u3', archived: false, muted: false, starred: false, binned_at: null });
  await settle();
  await settle();
  assert.deepEqual(ids(sectionOf(html(el), 'delete')), ['u3'], 'Undo puts it back');
  dismissUndo();
});

await ok('without a follow-up an action row opens on its messages, and the heading names no Ara', async () => {
  const plain = clone(DONE);
  delete plain.entries.u1.followup;
  const el = await mount(payload(LIST), plain);
  const action = sectionOf(html(el), 'action');
  assert.ok(action.includes('href="/chat.html?id=u1"'), action);
  assert.ok(!action.includes('pane=ara'));
  assert.ok(/<h3 id="tri-action"><button [^>]*data-tri-toggle="action"[^>]*>.*?<\/span>Needs you <span/.test(action), action);
  assert.ok(!action.includes('Ara is looking') && !action.includes('<b>Ara:</b>'));
  for (const state of ['skipped', 'failed', 'interrupted']) {
    const gone = clone(DONE);
    gone.entries.u1.followup = { state };
    const e2 = await mount(payload(LIST), gone);
    const a2 = sectionOf(html(e2), 'action');
    assert.ok(a2.includes('href="/chat.html?id=u1"') && !a2.includes('pane=ara'), `${state}: ${a2}`);
    assert.ok(!a2.includes('see Ara'), state);
  }
});

await ok('the Bin\'s own Shred says what happens to a mix of mails and messenger chats', async () => {
  const { deleteManyText } = await import('./chats.js');
  assert.equal(deleteManyText([{ channel: 'email' }, { channel: 'email' }]), 'Shred 2 chats? Mails move to the Trash');
  assert.equal(deleteManyText([{ channel: 'signal' }]), 'Shred 1 chat? For good');
});

await ok('feedback: the saved notes, a send that saves one and sorts again, a ✕ that takes one back', async () => {
  const withNotes = clone(DONE);
  withNotes.notes = [{ id: 'n1', text: 'Bank mails <never> delete', at: '2026-11-25T10:00:00Z' }];
  const el = await mount(payload(LIST), withNotes);
  let h = html(el);
  assert.ok(h.includes('Feedback on the sorting <span class="tri-n">1</span>'), h);
  assert.ok(h.includes('Bank mails &lt;never&gt; delete'));
  assert.ok(h.includes('data-tri-note-rm="n1"'));
  assert.ok(/data-triage="feedback" disabled/.test(h), 'nothing typed: nothing to send');
  el._triFb = '  Invoices are always action.  ';
  el._rerender();
  assert.ok(!/data-triage="feedback" disabled/.test(html(el)));
  el._sendTriageFeedback();
  const post = takeTri('POST', 'the feedback');
  assert.deepEqual(post.body, { feedback: 'Invoices are always action.' });
  const after = clone(RUNNING);
  after.started = true;
  after.notes = [...withNotes.notes, { id: 'n2', text: 'Invoices are always action.', at: 'x' }];
  post.answer(after, 202);
  await settle();
  clearTimeout(el._triTimer); el._triTimer = null;
  h = html(el);
  assert.equal(el._triFb, '', 'the field is emptied once the server has it');
  assert.ok(h.includes('Invoices are always action.') && h.includes('<span class="tri-n">2</span>'));
  el._triFb = 'Receipts are archive.';
  el._rerender();
  assert.ok(/data-triage="feedback">Save for the next sort</.test(html(el)), html(el));
  el._triFb = 'x'.repeat(5);
  el._sendTriageFeedback();
  takeTri('POST', 'the second feedback').answer({ error: 'the feedback is empty' }, 400);
  await settle(); await settle();
  assert.equal(el._triFb, 'xxxxx');
  assert.ok(html(el).includes('Feedback not saved: the feedback is empty.'));
  el._removeTriageNote('n1');
  const rm = take((w) => w.method === 'POST' && w.url === '/chats/triage/notes', 'the removal');
  assert.deepEqual(rm.body, { remove: 'n1' });
  rm.answer({ ...after, notes: after.notes.slice(1) });
  await settle(); await settle();
  assert.ok(!html(el).includes('data-tri-note-rm="n1"'));
});

await ok('the list refresh does not rebuild under typing in the feedback field', async () => {
  const el = await mount(payload(LIST), clone(DONE));
  const before = html(el);
  const u9 = chat('u9', { unread: 1, list_group: 'unread', last: { ts: '2026-11-22T09:00:00Z', direction: 'in', text: 'new' } });
  el.shadowRoot.activeElement = { matches: (sel) => sel.includes('[data-tri-fb]') };
  el.load();
  takeTri('GET', 'the sorting').answer(clone(DONE));
  takeList().answer(payload([...LIST, u9]));
  await settle();
  assert.equal(html(el), before, 'not rebuilt while typing');
  el.shadowRoot.activeElement = null;
  el.load();
  takeTri('GET', 'the sorting').answer(clone(DONE));
  takeList().answer(payload([...LIST, u9]));
  await settle();
  assert.ok(html(el).includes('1 new · show'), 'the next refresh holds it behind the pill');
});

await ok('a chat the user wrote in after the sorting is a new arrival again, saying why', async () => {
  const list = [
    chat('d1', { unread: 1, list_group: 'unread', inbound_seq: 6,
      last: { ts: '2026-11-21T10:00:00Z', direction: 'out', author: 'device', text: 'ok' } }),
    chat('d3', { unread: 0, list_group: 'read', inbound_seq: 7,
      last: { ts: '2026-11-21T08:00:00Z', direction: 'in', text: 'ok' } }),
    chat('d5', { unread: 1, list_group: 'unread', inbound_seq: 9,
      last: { ts: '2026-11-21T10:00:00Z', direction: 'out', author: 'agent', text: 'Noted.' } }),
  ];
  const at = '2026-11-21T09:00:00Z';
  const doc = { enabled: true, running: false, run: { state: 'done', total: 3, sorted: 3, failed: 0 }, notes: [],
    entries: { d1: { bucket: 'action', note: 'Answer.', seq: 6, at, run: 'r' },
               d3: { bucket: 'action', note: 'Answer.', seq: 7, at, run: 'r' },
               d5: { bucket: 'action', note: 'Answer.', seq: 9, at, run: 'r' } } };
  const el = await mount(payload(list), doc);
  const h = html(el);
  assert.deepEqual(ids(sectionOf(h, 'action')).sort(), ['d3', 'd5'], 'Ara\'s own message is no answer of the user\'s');
  const fresh = sectionOf(h, 'fresh');
  assert.deepEqual(ids(fresh), ['d1'], fresh);
  assert.ok(fresh.includes('You wrote in it since it was sorted.'), fresh);
});

await ok('a #triage link lands on the Desk; the hash leaves the address in place', async () => {
  history.stack = [{ chatsTriage: true }];
  location.hash = '#triage';
  const replaced = [];
  const rep = history.replaceState;
  history.replaceState = function (st, _t, url) { replaced.push([st, url]); this.stack[this.stack.length - 1] = st; };
  try {
    const el = await mount(payload(LIST), clone(DONE));
    assert.equal(replaced.length, 1);
    assert.equal(replaced[0][1], '/chats.html');
    assert.ok(!replaced[0][0].chatsTriage);
    assert.ok(sectionOf(html(el), 'action'), 'the Desk, sorted');
    assert.ok(!wire.some((w) => w.method === 'POST'), 'nothing pressed');
  } finally {
    history.replaceState = rep;
    location.hash = '';
    history.stack = [null];
  }
});

const barOf = (h) => {
  const m = /<div class="select-bar"[\s\S]*?data-bulk="cancel"/.exec(h);
  return m ? m[0] : '';
};
const closedHead = (h, sec) => {
  const start = h.indexOf(`<section class="tri-sec ${sec} closed"`);
  return start < 0 ? '' : h.slice(start, h.indexOf('</section>', start));
};
const LIST2 = [...LIST, chat('u5', { unread: 1, list_group: 'unread', inbound_seq: 1,
  last: { ts: '2026-11-17T09:00:00Z', direction: 'in', text: 'old receipt' } })];
const DONE2 = { ...DONE, entries: { ...DONE.entries, u5: { bucket: 'archive', note: 'Old receipt.', seq: 1, run: 'r' } } };

await ok('a section closes on its heading: count kept, rows and its button gone, remembered', async () => {
  stored.delete('retinue.chats.triage.closed');
  const el = await mount(payload(LIST2), clone(DONE2));
  let h = html(el);
  assert.ok(sectionOf(h, 'archive').includes('aria-expanded="true"'), sectionOf(h, 'archive'));
  el._toggleTriageSection('action');
  el._toggleTriageSection('archive');
  h = html(el);
  const closed = closedHead(h, 'archive');
  assert.ok(closed.includes('aria-expanded="false"') && closed.includes('<span class="tri-n">2</span>'), closed);
  assert.ok(!closed.includes('data-tri-all') && !closed.includes('<ul'), closed);
  assert.deepEqual(ids(h), ['u3', 'u4', 'r1'], 'only the open sections show rows');
  assert.ok(sectionOf(h, 'delete').includes('data-tri-all="delete"'));
  assert.deepEqual(JSON.parse(stored.get('retinue.chats.triage.closed')).sort(), ['action', 'archive']);
  const two = await mount(payload(LIST2), clone(DONE2));
  assert.deepEqual(ids(html(two)), ['u3', 'u4', 'r1']);
  two._toggleTriageSection('archive');
  assert.deepEqual(ids(html(two)), ['u2', 'u5', 'u3', 'u4', 'r1']);
  stored.delete('retinue.chats.triage.closed');
});

await ok('multi-select over the sections: the bar acts on what is selected, sections offer Select all', async () => {
  history.stack = [null];
  stored.delete('retinue.chats.triage.closed');
  const el = await mount(payload(LIST2), clone(DONE2));
  assert.ok(html(el).includes('data-bulk="start"'), 'a Select button');
  el._swipe._onLongPress('u2');
  assert.equal(el._selecting, true);
  let h = html(el);
  assert.ok(barOf(h).includes('1 selected'), barOf(h));
  assert.ok(!h.includes('data-tri-all='), 'no Shelve all / Bin all while selecting');
  assert.ok(sectionOf(h, 'archive').includes('data-tri-pick="archive"'));
  el._pickTriageSection('archive');
  assert.deepEqual([...el._selected].sort(), ['u2', 'u5']);
  h = html(el);
  assert.ok(sectionOf(h, 'archive').includes('Select none'));
  assert.deepEqual([...barOf(h).matchAll(/data-bulk="([a-z]+)"/g)].map((m) => m[1]),
    ['read', 'archive', 'mute', 'star', 'bin', 'cancel'], 'what the tray offers');
  el._swipe._onSelect('u3', null, {});
  el._toggleTriageSection('delete');
  html(el);
  assert.deepEqual([...el._selected].sort(), ['u2', 'u5'], 'a closed section\'s rows leave the selection');
  el._pickTriageSection('delete');
  assert.deepEqual([...el._selected].sort(), ['u2', 'u5']);
  const done = el._bulk('bin');
  await settle();
  const sent = wire.filter((w) => w.method !== 'GET');
  assert.deepEqual(sent.map((w) => w.url).sort(), ['/chats/u2/flags', '/chats/u5/flags']);
  assert.ok(sent.every((w) => w.body && w.body.binned === true));
  for (const w of sent) { wire.splice(wire.indexOf(w), 1); w.answer({ archived: true, binned_at: '2026-12-14T10:00:00Z' }); }
  await done;
  dismissUndo();
  assert.equal(el._selecting, false);
  stored.delete('retinue.chats.triage.closed');
});

console.log(`${passed} checks passed`);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the chat triage test needs it")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        for name in os.listdir(COMPONENTS):
            if name.endswith(".js"):
                shutil.copy(os.path.join(COMPONENTS, name), os.path.join(tmp, name))
        with open(os.path.join(tmp, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"type":"module"}')
        with open(os.path.join(tmp, "harness.mjs"), "w", encoding="utf-8") as fh:
            fh.write(_list_harness() + CHECKS)
        env = dict(os.environ, CHATS_FIXTURE=os.path.abspath(FIXTURE))
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True,
                              text=True, timeout=120, env=env)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: chat triage test")
            return 1
    print("PASS: chat triage test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
