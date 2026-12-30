// The way back from a place button (Desk · Shelf · Bin) on a conversation's
// own page — a thread with Ara, a messenger or mail chat. A swipe in the list
// has always offered Undo (swipe-rows.js offerUndo); a press on the page's
// Bin, close to other buttons, now offers the same, for as long.
//
// The page usually leaves for its list right after the move, which takes the
// toast with it. So the offer is also kept in sessionStorage, and the list
// the user lands on takes it up (adoptMoveUndo) if it is still within its
// window, and offers it afresh: the Undo follows the user from the page to
// the list.
//
//   offerMoveUndo({url, before, text, row, here = true}) -> stored?
//     url     where the flags are written (POST /conversations/<id>/flags or
//             /chats/<id>/flags)
//     row     the item's id in the Conversations list (a chat's id, or
//             `ara:<thread id>`), so the list can bring the row back
//     before  the flags that put the item back as it was
//     text    what the toast says ("Moved to the Bin · Mara")
//     here    true: offer it on this page, and keep nothing (the page
//             stays); false: only keep it for the list the page is leaving
//             for. Returns false when it could not be kept (storage
//             blocked) — the caller then offers it here after all.
//   adoptMoveUndo(onDone)  on a list page: offers what a page left for what
//             is left of its window; onDone(ok, row) after the Undo.
// A failed Undo says so (showNotice): the toast is gone by then.

import { UNDO_MS, offerUndo, showNotice } from './swipe-rows.js';

export const MOVE_UNDO_KEY = 'retinue-move-undo';

function store(doc) {
  try {
    if (doc) {
      sessionStorage.setItem(MOVE_UNDO_KEY, JSON.stringify(doc));
      return sessionStorage.getItem(MOVE_UNDO_KEY) !== null;
    }
    sessionStorage.removeItem(MOVE_UNDO_KEY);
    return true;
  } catch (_e) {
    return false; // storage blocked
  }
}

function take() {
  try {
    const raw = sessionStorage.getItem(MOVE_UNDO_KEY);
    if (raw === null) return null;
    sessionStorage.removeItem(MOVE_UNDO_KEY);
    const doc = JSON.parse(raw);
    return doc && typeof doc.url === 'string' && doc.before && typeof doc.before === 'object' ? doc : null;
  } catch (_e) {
    return null;
  }
}

async function putBack(doc) {
  try {
    const res = await fetch(doc.url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(doc.before),
    });
    return res.ok;
  } catch (_e) {
    return false;
  }
}

// Never throws: the move it follows is done, whatever the toast does.
function offer(doc, onDone, ms = UNDO_MS) {
  try {
    offerUndo(doc.text, async () => {
      const ok = await putBack(doc);
      if (!ok) showNotice('Not restored: the dashboard did not take it back. It is still in the Bin.');
      if (typeof onDone === 'function') onDone(ok, doc.row || '');
    }, { ms });
  } catch (_e) { /* no toast: the move stands */ }
}

export function offerMoveUndo({ url, before, text, row = '', here = true }, onDone = null) {
  if (!url || !before) return false;
  const doc = { url, before, text: String(text || ''), row: String(row || ''), at: Date.now() };
  if (here) {
    offer(doc, onDone);
    return true;
  }
  if (store(doc)) return true;
  offer(doc, onDone); // nothing can be kept: the way back here, while it lasts
  return false;
}

export function adoptMoveUndo(onDone = null) {
  const doc = take();
  if (!doc) return false;
  const left = UNDO_MS - (Date.now() - Number(doc.at || 0));
  if (!(left > 0 && left <= UNDO_MS)) return false;
  offer(doc, onDone, left);
  return true;
}
