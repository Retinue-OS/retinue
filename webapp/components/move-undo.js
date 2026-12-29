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
//   offerMoveUndo({url, before, text, here = true})
//     url     where the flags are written (POST /conversations/<id>/flags or
//             /chats/<id>/flags)
//     before  the flags that put the item back as it was
//     text    what the toast says ("Moved to the Bin · Mara")
//     here    false for a page that leaves at once (location.replace): only
//             the list it lands on offers the Undo
//   adoptMoveUndo(onDone)  on a list page: offers what a page left, if its
//             window has not ended; onDone() after an Undo went through.

import { UNDO_MS, offerUndo } from './swipe-rows.js';

export const MOVE_UNDO_KEY = 'retinue-move-undo';

function store(doc) {
  try {
    if (doc) sessionStorage.setItem(MOVE_UNDO_KEY, JSON.stringify(doc));
    else sessionStorage.removeItem(MOVE_UNDO_KEY);
  } catch (_e) { /* storage blocked: the toast here is all there is */ }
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

function offer(doc, onDone) {
  offerUndo(doc.text, async () => {
    store(null);
    const ok = await putBack(doc);
    if (typeof onDone === 'function') onDone(ok);
  });
}

export function offerMoveUndo({ url, before, text, here = true }, onDone = null) {
  if (!url || !before) return;
  const doc = { url, before, text: String(text || ''), at: Date.now() };
  store(doc);
  if (!here) return;
  offer(doc, onDone);
  // The window ended here: nothing left for a list to take up.
  setTimeout(() => {
    try {
      const raw = sessionStorage.getItem(MOVE_UNDO_KEY);
      if (raw && JSON.parse(raw).at === doc.at) store(null);
    } catch (_e) { /* nothing kept */ }
  }, UNDO_MS);
}

export function adoptMoveUndo(onDone = null) {
  const doc = take();
  if (!doc) return false;
  const age = Date.now() - Number(doc.at || 0);
  if (!(age >= 0 && age < UNDO_MS)) return false;
  offer(doc, onDone);
  return true;
}
