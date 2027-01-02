#!/usr/bin/env python3
"""The Conversations page (webapp/components/chats.js on chats.html; issue
#505, docs/dashboard.md "Conversations"), on the scripted DOM and fetch of
tests/test_webapp_chat_list.py. Pins:

  * the Desk's placement (deskPlacement): Starred outside the sorting —
    something new first, also a starred chat waiting on the Shelf — then
    Needs you, Proposed for the Shelf, Proposed for the Bin, New arrivals
    and With Ara; a passed answer-by (`no_answer`) under Needs you; an
    unread conversation with Ara under Needs you, a read one under With
    Ara, never in a proposal; the Shelf's rows only with the checkbox, and
    then New arrivals, With Ara and the Shelf as one section, newest first,
    under the action-oriented sections;
  * the list holds still (holdStill, mergeLayout): a new arrival and a row
    the sorting moved wait behind the pill ("N new · show"), a row taken
    away elsewhere greys out with its reason and leaves on the next merge;
    the pill merges and marks what it brought in as new; the user's own act
    on a row moves that row alone; a return to the page merges;
  * section actions act on the snapshot: Shelve all / Bin all send the ids
    on screen, and while held-back rows touch the section the button says
    "Bin 1 shown — 1 new not included";
  * the Shelf checkbox mixes shelved rows in — one newest-first section
    with the rest of the Desk — subdued, remembered per device; the Bin is a view of its own with Restore / Shred and when each
    is shredded;
  * Starred collapses on its heading, remembered, keeping a count and a dot
    while something in it is new;
  * search covers the Desk and the Shelf whatever the checkbox, the Bin
    only with "Search the Bin"; the search field takes dictation;
  * the search looks at Titles (the row alone) or at the Full text — the
    server's GET /chats/search, per word the chats that hold it — chosen
    per device, with the list saying while it searches and when the
    server could not answer;
  * Rules mounts <retinue-chat-rules> from a dynamic import, and says
    "Rules are not available" when the import fails.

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
    spec = importlib.util.spec_from_file_location(
        "test_webapp_chat_list", os.path.join(HERE, "test_webapp_chat_list.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    harness = mod.HARNESS
    return harness[:harness.index("const LIST = [")]


CHECKS = r"""
const C = await import('./chats.js');
const { deskPlacement, holdStill, mergeLayout, pillText, sectionActionText, matchesQuery, mountRules,
  goneReason, sortingOf, DESK_SECTIONS, SHELF_KEY, NEW_ARA_HREF } = C;
const clone = (x) => JSON.parse(JSON.stringify(x));
const T = (h) => new Date(Date.parse('2026-11-20T10:00:00Z') + h * 3600000).toISOString();
const at = (h, extra = {}) => ({ last: { ts: T(h), direction: 'in', text: 'x' }, ...extra });
const ARA = 'a'.repeat(32);

// ── Pure: the placement ─────────────────────────────────────────────────────
await ok('the sections, top to bottom, as the contract names them', async () => {
  assert.deepEqual(DESK_SECTIONS.map((s) => s.title),
    ['Starred', 'Needs you', 'Proposed for the Shelf', 'Proposed for the Bin', 'New arrivals', 'With Ara',
      'Desk and Shelf, newest first']);
});

await ok('deskPlacement: buckets, starred, answer-by, Ara, Shelf behind the checkbox, Bin never', async () => {
  const past = new Date(Date.now() - 3600000).toISOString();
  const chats = [
    chat('act', at(9, { unread: 1, list_group: 'unread', inbound_seq: 4 })),
    chat('shp', at(8, { unread: 1, list_group: 'unread', inbound_seq: 3 })),
    chat('bnp', at(7, { unread: 1, list_group: 'unread', inbound_seq: 2 })),
    chat('new', at(6, { unread: 1, list_group: 'unread', inbound_seq: 1 })),
    chat('old', at(5, { unread: 0, list_group: 'read', inbound_seq: 1 })),
    chat('st1', at(4, { unread: 0, list_group: 'read', starred: true })),
    chat('st2', at(3, { unread: 2, list_group: 'unread', starred: true })),
    // Starred, waiting on the other side: still on the Desk, under Starred.
    chat('st3', { list_group: 'read', starred: true, waiting: true,
      last: { ts: T(2), direction: 'out', text: 'sent' } }),
    chat('nan', { list_group: 'read', waiting: false, no_answer: true, expect_by: past,
      last: { ts: T(1), direction: 'out', text: 'any news?' } }),
    chat('ara:' + ARA, at(0, { channel: 'ara', unread: 1, list_group: 'unread' })),
    chat('ara:' + 'b'.repeat(32), at(-1, { channel: 'ara', unread: 0, list_group: 'read' })),
    chat('shf', at(-2, { list_group: 'archived', archived: true })),
    chat('wai', { list_group: 'read', waiting: true, last: { ts: T(-3), direction: 'out', text: 'ok' } }),
    chat('bin', at(-4, { list_group: 'bin', archived: true, binned_at: T(-4) })),
  ];
  const entries = {
    act: { bucket: 'action', seq: 4 }, shp: { bucket: 'archive', seq: 3 }, bnp: { bucket: 'delete', seq: 2 },
    // Words on rows that are never sorted: ignored.
    st1: { bucket: 'delete', seq: 5 }, ['ara:' + 'b'.repeat(32)]: { bucket: 'delete', seq: 0 },
  };
  let p = deskPlacement(clone(chats), entries);
  assert.deepEqual(p.ids.starred, ['st2', 'st1', 'st3'], 'something new first, then by activity');
  assert.deepEqual(p.ids.action, ['act', 'nan', 'ara:' + ARA], 'the unread and the passed answer-by, by activity');
  assert.deepEqual(p.ids.archive, ['shp']);
  assert.deepEqual(p.ids.delete, ['bnp']);
  assert.deepEqual(p.ids.fresh, ['new', 'old']);
  assert.deepEqual(p.ids.ara, ['ara:' + 'b'.repeat(32)], 'a read conversation with Ara: quiet, never proposed');
  assert.deepEqual(p.ids.recent, [], 'the Shelf only with the checkbox');
  assert.ok(!p.order.includes('recent'), 'no mixed section without it');
  assert.ok(!Object.values(p.ids).flat().includes('bin'));
  p = deskPlacement(clone(chats), entries, { shelf: true });
  // The Shelf mixes in: the action-oriented sections stay as they are; New
  // arrivals, With Ara and the Shelf are one section, newest first.
  assert.deepEqual(p.order, ['starred', 'action', 'archive', 'delete', 'recent']);
  assert.deepEqual(p.ids.starred, ['st2', 'st1', 'st3']);
  assert.deepEqual(p.ids.action, ['act', 'nan', 'ara:' + ARA]);
  assert.deepEqual(p.ids.archive, ['shp']);
  assert.deepEqual(p.ids.delete, ['bnp']);
  assert.deepEqual(p.ids.recent, ['new', 'old', 'ara:' + 'b'.repeat(32), 'shf', 'wai'],
    'Desk rows and shelved ones together, by activity alone');
  assert.deepEqual([p.ids.fresh, p.ids.ara], [[], []]);
  assert.ok(p.meta.shf.shelved && p.meta.wai.shelved && !p.meta.new.shelved, 'the shelved rows are marked');
  // An unread Desk row is not hoisted over a newer shelved one: one time line.
  const mix = [chat('shN', at(9, { list_group: 'archived', archived: true })),
    chat('unO', at(1, { unread: 1, list_group: 'unread', inbound_seq: 1 })),
    chat('rdM', at(5, { unread: 0, list_group: 'read', inbound_seq: 1 }))];
  assert.deepEqual(deskPlacement(mix, {}, { shelf: true }).ids.recent, ['shN', 'rdM', 'unO']);
  p = deskPlacement(clone(chats), entries, { passes: (c) => c.id !== 'act' });
  assert.ok(!p.ids.action.includes('act'), 'the filter applies');
});

await ok('sortingOf: fresh, failed, stale by a message, stale by the user\'s own word, a person\'s Bin', async () => {
  const c = chat('x', { inbound_seq: 3 });
  assert.deepEqual(sortingOf(c, null), { bucket: null, why: '' });
  assert.deepEqual(sortingOf(c, { bucket: 'archive', seq: 3 }), { bucket: 'archive', why: '' });
  assert.deepEqual(sortingOf(c, { bucket: null, error: 'boom', seq: 3 }), { bucket: null, why: 'Not sorted: boom.' });
  assert.equal(sortingOf(c, { bucket: 'action', seq: 2 }).why, 'A new message came in since it was sorted.');
  const mine = chat('y', { inbound_seq: 3, last: { ts: T(5), direction: 'out', author: 'user', text: 'ok' } });
  assert.equal(sortingOf(mine, { bucket: 'action', seq: 3, at: T(1) }).why, 'You wrote in it since it was sorted.');
  assert.deepEqual(sortingOf({ ...c, protected: true }, { bucket: 'delete', seq: 3 }), { bucket: 'archive', why: '' });
});

// ── Pure: holding still ─────────────────────────────────────────────────────
const P = (ids) => ({ order: ['starred', 'action', 'archive', 'delete', 'fresh'],
  ids: { starred: [], action: [], archive: [], delete: [], fresh: [], ...ids } });

await ok('holdStill: arrivals and moves held, gone rows marked, per-section counts', async () => {
  const layout = P({ action: ['a'], delete: ['d1', 'd2'], fresh: ['f1', 'f2'] });
  const live = P({ action: ['a', 'f1'], delete: ['n2', 'd1', 'd2'], fresh: ['n1', 'f2'] });
  // f2 gone? no: here g is gone.
  const hs = holdStill(layout, { ...live, ids: { ...live.ids, fresh: ['n1'] } });
  assert.equal(hs.arrivals, 2, 'n1 and n2 are not on screen');
  assert.equal(hs.changes, 2, 'f1 moved, f2 gone');
  assert.deepEqual(hs.held, { action: 1, delete: 1, fresh: 1 });
  const fresh = hs.sections.find((s) => s.id === 'fresh').rows;
  assert.deepEqual(fresh, [{ id: 'f1', gone: false, moved: true }, { id: 'f2', gone: true, moved: false }]);
  assert.deepEqual(hs.sections.find((s) => s.id === 'delete').rows.map((r) => r.id), ['d1', 'd2'], 'nothing inserted');
  assert.equal(pillText(hs.arrivals, hs.changes), '2 new · 2 changed · show');
  assert.equal(pillText(3, 0), '3 new · show');
  assert.equal(pillText(0, 0), '');
});

await ok('mergeLayout: whole, or only the rows the user acted on, in their live place', async () => {
  const layout = P({ action: ['a'], fresh: ['f1', 'f2', 'f3'] });
  const live = P({ action: ['a', 'f2'], fresh: ['n', 'f1', 'f3'] });
  assert.deepEqual(mergeLayout(layout, live).ids, live.ids, 'everything');
  const one = mergeLayout(layout, live, ['f2']);
  assert.deepEqual(one.ids.action, ['a', 'f2'], 'the acted-on row moved');
  assert.deepEqual(one.ids.fresh, ['f1', 'f3'], 'the arrival n stays held back');
  const gone = mergeLayout(layout, P({ action: ['a'], fresh: ['f1', 'f3'] }), ['f2']);
  assert.deepEqual(gone.ids.fresh, ['f1', 'f3'], 'a row the act took away leaves at once');
  const back = mergeLayout(gone, P({ action: ['a'], fresh: ['f1', 'f2', 'f3'] }), ['f2']);
  assert.deepEqual(back.ids.fresh, ['f1', 'f2', 'f3'], 'an Undo puts it back where it belongs');
});

await ok('the section action\'s words, and why a row left', async () => {
  assert.equal(sectionActionText('Bin', 14, 0), 'Bin all');
  assert.equal(sectionActionText('Bin', 14, 2), 'Bin 14 shown — 2 new not included');
  assert.equal(goneReason(null), 'Deleted elsewhere');
  assert.equal(goneReason(chat('x', { list_group: 'archived', archived: true })), 'Shelved elsewhere');
  assert.equal(goneReason(chat('x', { list_group: 'bin', binned_at: T(0) })), 'Moved to the Bin elsewhere');
  assert.equal(goneReason(chat('x', { list_group: 'read', waiting: true })), 'Answered — waiting on the Shelf');
});

await ok('matchesQuery: every word somewhere — name, participants, peer, preview — any case', async () => {
  const m = chat('m', { channel: 'email', name: 'Quarterly numbers', participants: [{ address: 'ann@example.org', name: 'Anna Muster' }],
    peer: { address: 'ann@example.org', name: 'Anna Muster' }, last: { ts: T(0), direction: 'in', text: 'See the table' } });
  assert.ok(matchesQuery(m, ''));
  assert.ok(matchesQuery(m, 'quarterly'));
  assert.ok(matchesQuery(m, 'ANNA table'));
  assert.ok(matchesQuery(m, 'example.org'));
  assert.ok(!matchesQuery(m, 'anna invoice'));
});

await ok('mountRules: the element where its module loads, "not available" where it does not', async () => {
  const box = { innerHTML: '' };
  globalThis.customElements.define('retinue-chat-rules', class {});
  assert.equal(await mountRules(box, async () => ({})), true);
  assert.equal(box.innerHTML, '<retinue-chat-rules></retinue-chat-rules>');
  const none = { innerHTML: '' };
  assert.equal(await mountRules(none, () => Promise.reject(new Error('404'))), false);
  assert.ok(none.innerHTML.includes('Rules are not available.'), none.innerHTML);
  // The real import: there is no chat-rules.js here (another part builds it).
  const real = { innerHTML: '' };
  const okNow = await mountRules(real);
  assert.ok(okNow === false ? real.innerHTML.includes('Rules are not available.') : real.innerHTML.includes('<retinue-chat-rules>'));
});

// ── The element ──────────────────────────────────────────────────────────────
const SORTED = { enabled: true, entries: {
  d1: { bucket: 'delete', note: 'Advertising.', seq: 1 },
  d2: { bucket: 'delete', note: 'Advertising.', seq: 1 },
  s1: { bucket: 'archive', note: 'Receipt.', seq: 1 },
} };
const BASE = [
  chat('d1', at(5, { unread: 1, list_group: 'unread', inbound_seq: 1 })),
  chat('d2', at(4, { unread: 1, list_group: 'unread', inbound_seq: 1 })),
  chat('s1', at(3, { unread: 1, list_group: 'unread', inbound_seq: 1 })),
  chat('f1', at(2, { unread: 1, list_group: 'unread', inbound_seq: 1 })),
  chat('f2', at(1, { unread: 0, list_group: 'read', inbound_seq: 1 })),
];
const refresh = async (el, chats, sorting = SORTED) => {
  el.load();
  take((w) => w.method === 'GET' && w.url === '/chats/triage', 'the sorting').answer(clone(sorting));
  takeList().answer(payload(chats));
  await settle();
};

await ok('a new arrival waits behind the pill; the pill merges it in, marked new', async () => {
  const el = await mount(payload(BASE), SORTED);
  const before = rowIds(html(el));
  const n1 = chat('n1', at(9, { unread: 1, list_group: 'unread', inbound_seq: 1 }));
  await refresh(el, [...BASE, n1]);
  let h = html(el);
  assert.deepEqual(rowIds(h), before, 'nothing inserted, nothing reordered');
  assert.ok(h.includes('<button type="button" class="pill" data-merge>1 new · show</button>'), h);
  el._showHeld();
  h = html(el);
  assert.ok(rowIds(h).includes('n1'), 'merged in');
  assert.ok(liOf(h, 'n1').includes('<span class="new-mark">new</span>'), 'carries a new mark');
  assert.ok(liOf(h, 'n1').startsWith('<li class="swipe fresh'));
  assert.ok(!h.includes('data-merge'), 'nothing held any more');
  // A later merge with nothing new clears the mark.
  el._showHeld();
  assert.ok(!html(el).includes('<span class="new-mark">'));
});

await ok('in-place updates stay live: a count or a preview changes where the row is', async () => {
  const el = await mount(payload(BASE), SORTED);
  await refresh(el, BASE.map((c) => (c.id === 'f2' ? { ...c, last: { ...c.last, text: 'edited preview' } } : c)));
  const h = html(el);
  assert.ok(liOf(h, 'f2').includes('edited preview'));
  assert.ok(!h.includes('data-merge'), 'no pill for a change in place');
});

await ok('a row the sorting moved stays where it is, saying where it went; a row taken away greys out', async () => {
  const el = await mount(payload(BASE), SORTED);
  const moved = clone(SORTED);
  moved.entries.f1 = { bucket: 'action', note: 'Reply.', seq: 1 };
  await refresh(el, BASE.filter((c) => c.id !== 'f2').concat([{ ...BASE[4], archived: true, list_group: 'archived' }]), moved);
  const h = html(el);
  assert.deepEqual(allRowIds(sectionOf(h, 'fresh')), ['f1'], 'f1 still under New arrivals');
  assert.ok(sectionOf(h, 'fresh').includes('Now under Needs you.'), sectionOf(h, 'fresh'));
  assert.ok(!h.includes('tri-sec action'), 'Needs you not inserted under the reader');
  assert.ok(/<li class="gone" data-gone="f2">[\s\S]*Shelved elsewhere/.test(h), h);
  assert.ok(h.includes('1 changed · show') || h.includes('2 changed · show'), h);
  el._showHeld();
  const after = html(el);
  assert.deepEqual(allRowIds(sectionOf(after, 'action')), ['f1']);
  assert.ok(!after.includes('data-gone="f2"'), 'the greyed row left on the merge');
});

await ok('section actions act on the snapshot, and say what they leave out', async () => {
  const el = await mount(payload(BASE), SORTED);
  const more = clone(SORTED);
  more.entries.d3 = { bucket: 'delete', note: 'Advertising.', seq: 1 };
  await refresh(el, [...BASE, chat('d3', at(8, { unread: 1, list_group: 'unread', inbound_seq: 1 }))], more);
  const sec = sectionOf(html(el), 'delete');
  assert.deepEqual(allRowIds(sec), ['d1', 'd2']);
  assert.ok(sec.includes('data-tri-all="delete">Bin 2 shown — 1 new not included</button>'), sec);
  const run = el._sectionAll('delete');
  await settle();
  const posts = wire.filter((w) => w.method === 'POST');
  assert.deepEqual(posts.map((w) => w.url).sort(), ['/chats/d1/flags', '/chats/d2/flags'], 'the rows on screen only');
  for (const w of posts) { wire.splice(wire.indexOf(w), 1); w.answer({ archived: true, binned_at: T(10) }); }
  await run;
  await settle();
  assert.ok(toast && /Moved to the Bin 2/.test(toast.text), 'one Undo for the section');
  dismissUndo();
  const h = html(el);
  assert.ok(!allRowIds(h).includes('d1') && !allRowIds(h).includes('d2'), 'the binned rows left at once');
  assert.ok(h.includes('1 new · show'), 'd3 still held');
});

await ok('a return to the page merges what was held back', async () => {
  const el = await mount(payload(BASE), SORTED);
  await refresh(el, [...BASE, chat('n1', at(9, { unread: 1, list_group: 'unread', inbound_seq: 1 }))]);
  assert.ok(!rowIds(html(el)).includes('n1'));
  // This element's own listener (every element mounted here still listens).
  wire.length = 0;
  document.visibilityState = 'visible';
  el._onVisible({ type: 'visibilitychange' });
  take((w) => w.method === 'GET' && w.url === '/chats/triage', 'the sorting').answer(clone(SORTED));
  takeList().answer(payload([...BASE, chat('n1', at(9, { unread: 1, list_group: 'unread', inbound_seq: 1 }))]));
  await settle();
  assert.ok(rowIds(html(el)).includes('n1'), html(el));
  assert.ok(liOf(html(el), 'n1').includes('<span class="new-mark">new</span>'));
  // …and so does a page restored from the back-forward cache.
  await refresh(el, [...BASE, chat('n1', at(9, { unread: 1, list_group: 'unread', inbound_seq: 1 })),
    chat('n2', at(10, { unread: 1, list_group: 'unread', inbound_seq: 1 }))]);
  assert.ok(!rowIds(html(el)).includes('n2'));
  el._onVisible({ type: 'pageshow', persisted: true });
  take((w) => w.method === 'GET' && w.url === '/chats/triage', 'the sorting').answer(clone(SORTED));
  takeList().answer(payload([...BASE, chat('n1', at(9, { unread: 1, list_group: 'unread', inbound_seq: 1 })),
    chat('n2', at(10, { unread: 1, list_group: 'unread', inbound_seq: 1 }))]));
  await settle();
  assert.ok(rowIds(html(el)).includes('n2'));
});

await ok('the Shelf checkbox: shelved rows mixed in, subdued, remembered; off again, gone', async () => {
  const list = [...BASE, chat('sh', at(0, { list_group: 'archived', archived: true }))];
  const el = await mount(payload(list), SORTED);
  assert.ok(!allRowIds(html(el)).includes('sh'));
  el._setShelf(true);
  assert.equal(stored.get(SHELF_KEY), '1');
  let h = html(el);
  assert.ok(h.includes('<input type="checkbox" data-shelf-box checked> Shelf'), 'checked');
  assert.ok(!h.includes('tri-sec fresh') && !h.includes('tri-sec shelf'), 'no section of its own any more');
  const mixed = allRowIds(sectionOf(h, 'recent'));
  assert.ok(mixed.includes('sh'), h);
  assert.equal(mixed[mixed.length - 1], 'sh', 'the oldest last: one list by activity');
  assert.ok(h.includes('>Desk and Shelf, newest first '), 'the mixed section\'s heading');
  assert.ok(h.indexOf('tri-sec recent') > h.indexOf('tri-sec delete'), 'under the proposals');
  assert.ok(liOf(h, 'sh').startsWith('<li class="swipe shelved'), 'subdued');
  for (const id of mixed.filter((x) => x !== 'sh')) {
    assert.ok(!liOf(h, id).startsWith('<li class="swipe shelved'), `a Desk row stays as it is: ${id}`);
  }
  assert.deepEqual(trayOf(h, 'sh'), ['star', 'restore', 'mute', 'bin'], 'a shelved row\'s own tray');
  const again = await mount(payload(list), SORTED);
  assert.equal(again._shelfOn, false, 'mount() clears it; a stored "1" turns it on:');
  stored.set(SHELF_KEY, '1');
  const kept = new List(); kept.setAttribute('full', ''); kept.connectedCallback(); clearInterval(kept._timer);
  assert.equal(kept._shelfOn, true);
  wire.length = 0;
  el._setShelf(false);
  h = html(el);
  assert.ok(!allRowIds(h).includes('sh'));
  assert.ok(!h.includes('tri-sec recent'), 'off: the Desk\'s own sections again');
});

await ok('the Bin view: its rows, when each is shredded, Restore and Shred, and back to the Desk', async () => {
  const list = [...BASE, chat('b1', at(0, { list_group: 'bin', archived: true, binned_at: T(0), shred_at: '2026-12-20T10:00:00Z' }))];
  const el = await mount(payload(list), SORTED);
  assert.ok(!allRowIds(html(el)).includes('b1'), 'never on the Desk');
  el._setScope('bin');
  const h = html(el);
  assert.deepEqual(allRowIds(h), ['b1']);
  assert.ok(liOf(h, 'b1').includes('class="turn shred">Shredded on '), liOf(h, 'b1'));
  assert.deepEqual(trayOf(h, 'b1'), ['unbin', 'delete']);
  assert.ok(h.includes('data-scope="desk">&#8249; Desk</button>'), 'the way back');
  assert.ok(!h.includes('data-triage="run"') && !h.includes('data-sorting'), 'no sorting in the Bin');
  el._setScope('desk');
  assert.ok(allRowIds(html(el)).includes('d1'));
});

await ok('Starred collapses on its heading, remembered, with a count and a dot while something is new', async () => {
  stored.delete('retinue.chats.triage.closed');
  const list = [...BASE, chat('st', at(0, { list_group: 'unread', unread: 1, starred: true }))];
  const el = await mount(payload(list), SORTED);
  assert.deepEqual(allRowIds(sectionOf(html(el), 'starred')), ['st']);
  el._toggleTriageSection('starred');
  let h = html(el);
  const head = h.slice(h.indexOf('<section class="tri-sec starred closed"'));
  assert.ok(head.startsWith('<section class="tri-sec starred closed"'), h);
  assert.ok(head.includes('<span class="tri-n">1</span><span class="sec-dot" role="img" aria-label="Something new"></span>'), head.slice(0, 600));
  assert.ok(!allRowIds(h).includes('st'));
  assert.deepEqual(JSON.parse(stored.get('retinue.chats.triage.closed')), ['starred']);
  // Nothing new in it: no dot.
  const quiet = await mount(payload([...BASE, chat('st', at(0, { list_group: 'read', unread: 0, starred: true }))]), SORTED);
  h = html(quiet);
  assert.ok(h.includes('tri-sec starred closed') && !h.includes('<span class="sec-dot"'), 'collapsed, no dot');
  stored.delete('retinue.chats.triage.closed');
});

await ok('a starred chat is outside every section action', async () => {
  const el = await mount(payload([...BASE, chat('st', at(0, { list_group: 'unread', unread: 1, starred: true }))]),
    { entries: { ...SORTED.entries, st: { bucket: 'delete', seq: 5 } } });
  const h = html(el);
  assert.deepEqual(allRowIds(sectionOf(h, 'starred')), ['st']);
  assert.ok(!allRowIds(sectionOf(h, 'delete')).includes('st'));
  assert.ok(!sectionOf(h, 'starred').includes('data-tri-all'));
});

await ok('conversations with Ara: unread under Needs you, read under With Ara', async () => {
  const list = [...BASE,
    chat('ara:' + ARA, at(7, { channel: 'ara', unread: 1, list_group: 'unread', href: `/conversations.html#conversation-${ARA}` })),
    chat('ara:' + 'c'.repeat(32), at(6, { channel: 'ara', unread: 0, list_group: 'read' }))];
  const el = await mount(payload(list), SORTED);
  const h = html(el);
  assert.deepEqual(allRowIds(sectionOf(h, 'action')), ['ara:' + ARA]);
  assert.ok(liOf(h, 'ara:' + ARA).includes(`href="/conversations.html#conversation-${ARA}"`));
  assert.deepEqual(allRowIds(sectionOf(h, 'ara')), ['ara:' + 'c'.repeat(32)]);
  assert.ok(sectionOf(h, 'ara').includes('With Ara'));
});

await ok('no answer by the date: back under Needs you, saying so', async () => {
  const past = new Date(Date.now() - 3600000).toISOString();
  const el = await mount(payload([...BASE, chat('w', { list_group: 'read', waiting: false, no_answer: true, expect_by: past,
    last: { ts: T(0), direction: 'out', text: 'any news?' } })]), SORTED);
  const sec = sectionOf(html(el), 'action');
  assert.deepEqual(allRowIds(sec), ['w']);
  assert.ok(sec.includes('class="turn no-answer">No answer since you wrote'), sec);
});

await ok('an arrival waiting for the sweep: New arrivals, saying so, whatever an older sorting said', async () => {
  const chats = [chat('w1', at(5, { unread: 1, list_group: 'unread', inbound_seq: 2 })),
    chat('w2', at(4, { unread: 0, list_group: 'read', inbound_seq: 1 }))];
  const entries = { w2: { bucket: 'delete', seq: 1 } };
  let p = deskPlacement(clone(chats), entries, { waiting: new Set(['w1', 'w2']) });
  assert.deepEqual(p.ids.fresh, ['w1', 'w2']);
  assert.deepEqual(p.ids.delete, []);
  assert.equal(p.meta.w2.why, C.WAITS_FOR_SWEEP);
  p = deskPlacement(clone(chats), entries, { waiting: ['w2'] });
  assert.deepEqual(p.ids.delete, [], 'an array works too');
  p = deskPlacement(clone(chats), entries);
  assert.deepEqual(p.ids.delete, ['w2'], 'without it, the sorting stands');
  assert.deepEqual([...C.sweepWaiting({ sweep: { waiting: ['a', 3, 'b'] } })], ['a', 'b']);
  assert.equal(C.sweepWaiting({}).size, 0, 'a gateway before the sweep: none');
  const el = await mount(payload(BASE), { ...clone(SORTED), sweep: { running: false, waiting: ['d1'] } });
  const h = html(el);
  assert.ok(allRowIds(sectionOf(h, 'fresh')).includes('d1'), h);
  assert.ok(liOf(h, 'd1').includes('Waits for the next sweep'), liOf(h, 'd1'));
  assert.ok(!allRowIds(sectionOf(h, 'delete')).includes('d1'));
});

await ok('search: the Desk and the Shelf alike, the Bin only when asked; a field that takes dictation', async () => {
  const list = [...BASE,
    chat('sh', at(0, { name: 'Invoice shelf', list_group: 'archived', archived: true })),
    chat('bn', at(0, { name: 'Invoice bin', list_group: 'bin', archived: true, binned_at: T(0) })),
    chat('dk', at(0, { name: 'Invoice desk', list_group: 'read' }))];
  const el = await mount(payload(list), SORTED);
  const h0 = html(el);
  assert.ok(/<input type="search" data-chat-search data-dictate-field="chats-search"/.test(h0), 'dictation');
  assert.equal(el._shelfOn, false);
  el._setQuery('invoice');
  let h = html(el);
  assert.deepEqual(allRowIds(h).sort(), ['dk', 'sh'], 'the Shelf too, though its checkbox is off');
  assert.ok(h.includes('<p class="found" role="status">2 found</p>'));
  assert.ok(liOf(h, 'sh').startsWith('<li class="swipe shelved'));
  assert.ok(!h.includes('data-sorting'), 'no sorting over a search');
  el._setSearchBin(true);
  h = html(el);
  assert.deepEqual(allRowIds(h).sort(), ['bn', 'dk', 'sh']);
  assert.deepEqual(trayOf(h, 'bn'), ['unbin', 'delete'], 'a binned row offers what the Bin does');
  el._setQuery('');
  assert.ok(html(el).includes('tri-sec delete'), 'back to the sections');
});

await ok('matchesQuery with the server\'s answer: a word counts on the row or in its set', async () => {
  const m = chat('ara:' + ARA, { channel: 'ara', name: 'Text-to-Speech', last: { ts: T(0), direction: 'in', text: 'Du hast recht' } });
  assert.ok(!matchesQuery(m, 'mp3'), 'titles: the row alone');
  // The server lists every word it searched, a word with no hit too.
  const found = C.foundSets({ hits: { mp3: ['ara:' + ARA], speech: [], invoice: [] } });
  assert.ok(matchesQuery(m, 'MP3', found), 'a word deep in the history');
  assert.ok(matchesQuery(m, 'speech mp3', found), 'one word on the row, one in the set');
  assert.ok(!matchesQuery(m, 'mp3 invoice', found), 'every word still has to be somewhere');
  assert.equal(C.foundSets(null), null);
  assert.equal(C.foundSets({ error: 'x' }), null);
  assert.deepEqual(C.SEARCH_MODES, ['titles', 'full']);
  // Words the server did not search are not required, and are named.
  const plan = C.foundSets({ words: ['plan'], hits: { plan: ['ara:' + ARA] } });
  assert.ok(matchesQuery(m, 'plan b', plan), 'a one-letter word does not hide the match');
  assert.deepEqual(C.notSearched('plan b', plan), ['b']);
  assert.ok(!matchesQuery(m, 'plan b'), 'titles: still every word on the row');
  const eight = 'w1 w2 w3 w4 w5 w6 w7 w8'.split(' ');
  const first8 = C.foundSets({ hits: Object.fromEntries(eight.map((w) => [w, ['ara:' + ARA]])) });
  assert.ok(matchesQuery(m, eight.join(' ') + ' w9', first8), 'a ninth word does not hide the match');
  assert.deepEqual(C.notSearched(eight.join(' ') + ' w9', first8), ['w9']);
  assert.deepEqual(C.notSearched('plan', null), [], 'no answer: nothing to name');
  // Skipped words alone: the row decides, as in Titles — never everything.
  assert.ok(!matchesQuery(m, 'b', C.foundSets({ words: [], hits: {} })), 'one letter does not match every chat');
  assert.ok(matchesQuery(m, 'd', C.foundSets({ words: [], hits: {} })), '"d" is on the row (Du hast recht)');
  assert.deepEqual(C.notSearched('b', C.foundSets({ words: [], hits: {} })), []);
  // A long word is keyed as the server cut it.
  const long = 'x'.repeat(120);
  const cut = C.foundSets({ hits: { [long.slice(0, 100)]: ['ara:' + ARA] } });
  assert.ok(matchesQuery(m, long, cut), 'found under its first 100 characters');
  assert.deepEqual(C.notSearched(long, cut), []);
});

await ok('search mode: Titles or Full text, remembered; Full text asks the server and shows what it found', async () => {
  stored.delete('retinue.chats.search.mode');
  const list = [...BASE, chat('deep', at(0, { name: 'Text-to-Speech', list_group: 'archived', archived: true }))];
  const el = await mount(payload(list), SORTED);
  let h = html(el);
  assert.ok(h.includes('data-search-mode="titles" aria-checked="true"'), h.slice(0, 4000));
  assert.ok(h.includes('data-search-mode="full" aria-checked="false"'));
  el._setQuery('mp3');
  assert.ok(html(el).includes('Nothing found'), 'titles: not on the row');
  assert.ok(!wire.some((w) => w.url.startsWith('/chats/search')), 'titles never ask the server');
  el._setSearchMode('full');
  assert.equal(stored.get('retinue.chats.search.mode'), 'full', 'remembered on this device');
  assert.ok(html(el).includes('searching messages'), html(el));
  await new Promise((r) => setTimeout(r, 5));
  const ask = take((w) => w.url === '/chats/search?q=mp3', 'GET /chats/search?q=mp3');
  ask.answer({ words: ['mp3'], hits: { mp3: ['deep'] }, partial: false });
  await settle(); await settle();
  h = html(el);
  assert.deepEqual(allRowIds(h), ['deep'], h);
  assert.ok(h.includes('<p class="found" role="status">1 found</p>'), h);
  el._setSearchMode('titles');
  assert.ok(html(el).includes('Nothing found'), 'back to the rows alone');
  // A server that cannot answer: the rows alone, and the list says so.
  el._setSearchMode('full');
  await new Promise((r) => setTimeout(r, 5));
  take((w) => w.url === '/chats/search?q=mp3', 'the second ask').answer({ error: 'down' }, 502);
  await settle(); await settle();
  assert.ok(html(el).includes('message search unavailable, titles only'), html(el));
  // Backspacing to the search already answered: nothing pending, and a
  // slower answer for the longer search is dropped when it comes.
  el._setQuery('mp3');
  el._foundFailed = false;
  el._found = C.foundSets({ hits: { mp3: ['deep'] } });
  el._foundQuery = 'mp3';
  el._setQuery('mp34');
  await new Promise((r) => setTimeout(r, 320));  // past the typing pause
  const longer = take((w) => w.url === '/chats/search?q=mp34', 'GET /chats/search?q=mp34');
  el._setQuery('mp3');
  assert.equal(el._foundBusy, false, 'back to an answered search: not searching');
  longer.answer({ words: ['mp34'], hits: { mp34: [] }, partial: false });
  await settle(); await settle();
  assert.equal(el._foundQuery, 'mp3', 'the late answer for mp34 is dropped');
  assert.deepEqual(allRowIds(html(el)), ['deep'], 'the deep hit stays');
  assert.ok(!html(el).includes('searching messages'), html(el));
  // Leaving mid-pause: nothing left pending; coming back asks again.
  el._dropFound();
  el._setQuery('feed');
  assert.equal(el._foundBusy, true);
  el.disconnectedCallback();
  assert.equal(el._foundBusy, false, 'a detached list is not searching');
  await new Promise((r) => setTimeout(r, 320));
  assert.ok(!wire.some((w) => w.url.startsWith('/chats/search?q=feed')), 'the cleared pause asks nothing');
  // A page restored with a Full text search asks for it at once.
  el._adoptView({ scope: 'desk', query: 'feed', searchBin: false });
  await new Promise((r) => setTimeout(r, 5));
  take((w) => w.url === '/chats/search?q=feed', 'asked again on restore').answer({ words: ['feed'], hits: { feed: [] } });
  await settle();
  el._dropFound();
  // A partial answer (store down) is not final: the same search asks again.
  el._setQuery('mp3');
  await new Promise((r) => setTimeout(r, 320));
  take((w) => w.url === '/chats/search?q=mp3', 'ask mp3').answer({ words: ['mp3'], hits: { mp3: ['deep'] }, partial: true });
  await settle(); await settle();
  assert.ok(html(el).includes('some chats not searched'), html(el));
  el._askFound(0);
  await new Promise((r) => setTimeout(r, 5));
  take((w) => w.url === '/chats/search?q=mp3', 'a partial answer is retried').answer({ words: ['mp3'], hits: { mp3: ['deep'] }, partial: false });
  await settle(); await settle();
  assert.ok(!html(el).includes('not searched'), html(el));
  // A skipped word is named in the count line.
  el._setQuery('mp3 x');
  await new Promise((r) => setTimeout(r, 320));
  take((w) => w.url.startsWith('/chats/search?q=mp3'), 'ask mp3 x').answer({ words: ['mp3'], hits: { mp3: ['deep'] }, partial: false });
  await settle(); await settle();
  assert.deepEqual(allRowIds(html(el)), ['deep'], html(el));
  assert.ok(html(el).includes('not searched in messages: “x”'), html(el));
  // An answer landing mid-swipe waits for the hands.
  el._setQuery('deepword');
  await new Promise((r) => setTimeout(r, 320));
  const mid = take((w) => w.url === '/chats/search?q=deepword', 'ask deepword');
  el._newOpen = true;  // the ＋ menu open: hands busy, as mid-swipe
  mid.answer({ words: ['deepword'], hits: { deepword: ['deep'] }, partial: false });
  await settle(); await settle();
  assert.ok(!allRowIds(html(el)).includes('deep'), 'not drawn under the hands');
  el._newOpen = false;
  await new Promise((r) => setTimeout(r, 300));
  assert.deepEqual(allRowIds(html(el)), ['deep'], 'drawn once the hands are free');
  // A superseded question is aborted.
  const signals = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = (url, init = {}) => { if (init.signal) signals.push(init.signal); return realFetch(url, init); };
  el._setQuery('abc');
  await new Promise((r) => setTimeout(r, 320));
  el._setQuery('abcd');
  assert.equal(signals.length, 1);
  assert.equal(signals[0].aborted, true, 'the older fetch is aborted');
  globalThis.fetch = realFetch;
  wire.length = 0;
  el._dropFound();
  el._query = '';
  stored.delete('retinue.chats.search.mode');
});

await ok('Rules: the entry opens a panel; the page stands without the component', async () => {
  const el = await mount(payload(BASE), SORTED);
  assert.ok(html(el).includes('class="rules-btn" data-rules aria-expanded="false"'));
  el._toggleRules(true);
  const h = html(el);
  assert.ok(h.includes('<section class="rules" aria-label="Rules">'), h);
  assert.ok(h.includes('data-rules-body'));
  el._toggleRules(false);
  assert.ok(!html(el).includes('<section class="rules"'));
});

await ok('＋ starts a new conversation with Ara', async () => {
  assert.equal(NEW_ARA_HREF, '/conversations.html#new');
  const el = await mount(payload(BASE), SORTED);
  assert.ok(html(el).includes(`<a class="new-item" href="${NEW_ARA_HREF}" data-new-ara>New conversation with Ara</a>`));
});

console.log(`${passed} checks passed`);
"""

PRELUDE = r"""
const sectionOf = (h, sec) => {
  const start = h.indexOf(`<section class="tri-sec ${sec}`);
  if (start < 0) return '';
  return h.slice(start, h.indexOf('</section>', start));
};
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the conversations page test needs it")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        for name in os.listdir(COMPONENTS):
            # chat-rules.js is left out: the page must stand without it.
            if name.endswith(".js") and name != "chat-rules.js":
                shutil.copy(os.path.join(COMPONENTS, name), os.path.join(tmp, name))
        with open(os.path.join(tmp, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"type":"module"}')
        with open(os.path.join(tmp, "harness.mjs"), "w", encoding="utf-8") as fh:
            fh.write(_list_harness() + PRELUDE + CHECKS)
        env = dict(os.environ, CHATS_FIXTURE=os.path.abspath(FIXTURE))
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True,
                              text=True, timeout=120, env=env)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr[-6000:])
            print("FAIL: conversations page test")
            return 1
    print("PASS: conversations page test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
