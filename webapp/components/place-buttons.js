// Desk · Shelf · Bin as three icon buttons (issue #505): the one control
// every single conversation view carries — a chat's page, a thread with Ara,
// a project's page — whatever place the item is in now. The button for the
// current place is marked (aria-current, aria-pressed) and disabled: it does
// nothing. The host decides what each move sends; this only draws the group
// and says which place is current.
//
//   placeButtonsHtml(current, {titles, disabled, label})
//     current   'desk' | 'shelf' | 'bin' (anything else: none is current)
//     titles    per place, the tooltip of the move (the current one says
//               where the item is instead)
//     disabled  places that cannot be chosen from here, besides the current
//     label     the group's accessible name ("Place")
//
// Each button carries data-place-to="desk|shelf|bin"; bind with
// bindPlaceButtons(root, (place) => …). PLACE_CSS styles the group; a host
// with a shadow root includes it in its own CSS. It sets the Bin apart from
// the other two (a gap and a divider), and a Bin pressed on a chat's or a
// thread's page offers Undo like a swipe in the list (move-undo.js).

import { esc } from './base.js';

export const PLACES = ['desk', 'shelf', 'bin'];
const NAMES = { desk: 'Desk', shelf: 'Shelf', bin: 'Bin' };
const HERE = { desk: 'On the Desk', shelf: 'On the Shelf', bin: 'In the Bin' };
const MOVES = {
  desk: 'To the Desk: in front of you',
  shelf: 'To the Shelf: put away, nothing lost',
  bin: 'Into the Bin: kept and restorable for a while, then shredded',
};

// Inline icons, stroked in currentColor: a desk, a shelf with two books, a bin.
const ICONS = {
  desk: '<path d="M3 9h18"/><path d="M5 9v10"/><path d="M19 9v10"/><path d="M14 9v5h5"/>',
  shelf: '<path d="M3 20h18"/><path d="M3 12h18"/><path d="M6 12V6h3v6"/><path d="M10.5 12V7.5l2.6-.7 1.4 5.2"/>' +
    '<path d="M6 20v-5h3v5"/>',
  bin: '<path d="M4 7h16"/><path d="M9 7V4h6v3"/><path d="M6 7l1 13h10l1-13"/><path d="M10 11v6"/><path d="M14 11v6"/>',
};

// The place of something that says `archived` and `binned_at`, as a chat
// and a thread do: the Bin first (a binned item is archived too).
export function placeOfFlags(item) {
  const x = item || {};
  if (x.binned_at) return 'bin';
  return x.archived ? 'shelf' : 'desk';
}

export function placeButtonsHtml(current, { titles = {}, disabled = [], label = 'Place' } = {}) {
  const off = new Set(disabled);
  const btns = PLACES.map((p) => {
    const here = p === current;
    const title = here ? `${HERE[p]}` : (titles[p] || MOVES[p]);
    return `<button type="button" class="place-btn ${p}${here ? ' current' : ''}" data-place-to="${p}" ` +
      `aria-label="${NAMES[p]}" title="${esc(title)}" aria-pressed="${here}"` +
      `${here ? ' aria-current="true"' : ''}${here || off.has(p) ? ' disabled' : ''}>` +
      `<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.9" ` +
      `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[p]}</svg></button>`;
  }).join('');
  return `<span class="place-group" role="group" aria-label="${esc(label)}" data-place-group>${btns}</span>`;
}

// Click wiring for every group under `root`: `act(place)` for an enabled,
// non-current button.
export function bindPlaceButtons(root, act) {
  if (!root || !root.querySelectorAll) return;
  root.querySelectorAll('[data-place-to]').forEach((el) => {
    el.addEventListener('click', () => {
      if (el.disabled || el.getAttribute('aria-current') === 'true') return;
      act(el.getAttribute('data-place-to'));
    });
  });
}

export const PLACE_CSS = `
  .place-group { flex: none; display: inline-flex; align-items: center; gap: 2px; padding: 2px;
                 border-radius: 999px; background: var(--card-2, #1c2230); }
  .place-btn { width: 30px; height: 30px; border-radius: 50%; border: 0; padding: 0;
               background: transparent; color: var(--fg2, #c3cad6); cursor: pointer;
               display: inline-flex; align-items: center; justify-content: center;
               -webkit-tap-highlight-color: transparent; }
  .place-btn:hover:not(:disabled) { background: rgba(110, 168, 254, .16); color: var(--fg, #e7ebf2); }
  .place-btn:focus-visible { outline: 2px solid var(--accent, #6ea8fe); outline-offset: 1px; }
  .place-btn:disabled { cursor: default; opacity: .4; }
  .place-btn.current, .place-btn.current:disabled { opacity: 1; background: var(--accent, #6ea8fe);
                                                    color: #0b0d12; }
  .place-btn.bin.current { background: #b3261e; color: #fff; }
  /* The Bin stands apart from Desk and Shelf — a gap and a hairline — so a
     thumb aiming for Shelf does not land on it (it can be undone, but should
     not need to be). */
  .place-btn.bin { position: relative; margin-left: 11px; }
  .place-btn.bin::before { content: ''; position: absolute; left: -7px; top: 7px; bottom: 7px;
                           width: 1px; background: var(--line, rgba(231, 235, 242, .18)); }
  .place-btn.bin:hover:not(:disabled) { background: rgba(255, 138, 128, .16); color: #ff8a80; }
`;
