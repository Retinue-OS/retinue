// Desk · Shelf · Bin of a project (issue #505), in words: shared by the
// Projects page (projects.js) and a project's own page (project-page.js).
// The places themselves are the gateway's (scripts/project_places.py, GET
// /projects `place`/`shelf_reason`/`until`); this only says them.

// A day of the year as the reader says it: "3 Jan", "3 Jan 2028" in another year.
export function fmtDay(iso) {
  const d = new Date(`${String(iso || '').slice(0, 10)}T00:00:00`);
  if (Number.isNaN(d.getTime())) return String(iso || '');
  const opts = { day: 'numeric', month: 'short' };
  if (d.getFullYear() !== new Date().getFullYear()) opts.year = 'numeric';
  return d.toLocaleDateString('en-GB', opts);
}

// Why a project is on the Shelf, in words: "Waiting on Anna until 3 Jan".
export function shelfReasonText(p) {
  const until = p.until ? ` until ${fmtDay(p.until)}` : '';
  switch (p.shelf_reason) {
    case 'waiting': return `${p.waitingOn ? `Waiting on ${p.waitingOn}` : 'Waiting'}${until}`;
    case 'paused': return `Paused${until}`;
    case 'done': return 'Done';
    case 'shelved': return `Shelved${until}`;
    default: return 'On the Shelf';
  }
}

// An agent's proposal to bin a project, in words.
export function binProposalText(b) {
  if (!b) return '';
  const why = b.reason === 'superseded'
    ? `superseded${b.superseded_by ? ` by ${b.superseded_by}` : ''}` : 'no longer of use';
  return `${b.by ? b.by.replace(/^.*:/, '').replace(/^\w/, (c) => c.toUpperCase()) : 'An agent'} `
    + `proposes the Bin: ${why}${b.note ? ` — ${b.note}` : ''}`;
}
