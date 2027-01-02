# Chat triage — the sweep that sorts the Desk

## Problem

The delivery gate spends a model turn only on a VIP's or an instructed
sender's message ([messenger-chats.md](messenger-chats.md), *Inbound flow*;
[mail-chats.md](mail-chats.md), *The gate*). Every other message lands in
its chat and nobody judges it. That is cheap, and it leaves the Desk
long: newsletters are filed as news already, but invoices from no-reply
addresses, receipts, account notices, a friend's "thanks!" and advertising
all sit side by side, and the user has to open each one to decide.

Judging each message as it arrives would undo the gate's economics. Triage
judges **in sweeps, many chats per model call**: one tool-less pass of the
frontier tier over every Desk conversation that has something new, which
puts each chat in one of three lists. A sweep runs on the Triage press, on a
schedule, and after every urgent arrival turn (*When it runs*). There is no
fast model anywhere in it (issue #505): what the user sees first is decided
by the strongest model the deployment has.

## What the user sees

There is no separate triage view (issue #505): the Conversations page's
**Desk is always shown sorted** by the stored sorting (`GET /chats/triage`,
asked with every refresh of the list; opening the page starts nothing) —
[dashboard.md](dashboard.md), "Conversations". The **Triage** button beside
the Desk/Shelf checkboxes starts a run now; the small **Sorting**
disclosure says how it went and holds *Sort again* and the feedback. The
sorting's words map onto the Desk's sections:

| Section | What it holds | Section action |
|---|---|---|
| **Starred** | starred chats: outside the sorting, never proposed | — |
| **Needs you** (*— see Ara* where follow-ups run) | `action`: the user should do or decide something; also an answer-by that passed with no answer, and an unread conversation with Ara | — (a row with Ara's note opens the chat on her pane) |
| **Proposed for the Shelf** | `archive`: nothing to do, worth keeping | **Shelve all** (one Undo for the section) |
| **Proposed for the Bin** | `delete`: nothing to do, nothing to keep | **Bin all** (one Undo for the section; nothing is erased — see *The Bin* below; *Binning… n of N* shows from the tap on until every request has answered) |
| **New arrivals** | a Desk chat with no fresh word: none yet, a failed sorting, a message newer than the sorting, or one the user wrote in since | — (the next sorting takes them) |
| **With Ara** | a read conversation with Ara: never sorted | — |

**A section's heading closes and opens it**, remembered on this device. A
closed section keeps its count and shows neither its rows nor its section
action: nothing is shelved or binned that is not on screen. Section actions
act on the rows on screen — the list holds still while it is read, and rows
that arrived or were re-sorted since wait behind the pill, so the button
says when it leaves some out (*Bin 14 shown — 2 new not included*).

**Multi-select works across the sections**: a long press on a row, or
*Select*, starts it, and the bar acts on what is selected — whatever the
sorting proposed for it, so rows proposed for the Shelf can be binned
together. While selecting, each open section offers
**Select all** (*Select none* once all are) in place of its own action, so
the bar is the only thing that acts; a Shift-click range and the selection
itself run over the rows of the open sections only. Binning what the sorting
proposed to shelve teaches it nothing — that is what the feedback is for.

Every row is the list's own row: tapping opens the chat, the swipes and
the tray (mark read, archive, mute, spam, bin) do what they always do. Under the row stands the sorting's one-line note ("Invoice from
the plumber, CHF 320, due 30 Nov — pay it."). Where follow-ups are switched
on (`CHAT_TRIAGE_FOLLOWUPS`, off by default: *The follow-up* below), an action
chat also gets Ara's own note once her follow-up lands — *Ara is looking at
it…* until then — the section is headed *Action suggested — see Ara*, and the
row opens the chat on its companion pane (`chat.html?id=…&pane=ara`), where
the note is in full and a staged reply waits in the composer. Without a
follow-up, an action row opens the chat on its messages like any other.

### The Bin

Nothing triage offers erases (issue #505). **Bin all** and the
tray's **Bin** put chats in the **Bin**: archived (the mailbox, the
attention item and the lists follow as for an archive), with `binned_at`,
and kept whole — messages, media, companion. The Conversations page lists them
under a **Bin** tab, with when each is shredded (`shred_at`), where a swipe
right or **Restore** takes a chat back out and **Shred** (two taps) erases
it at once with the existing erase (`POST /chats/<id>/delete`).

- **The Shredder**: after `CHAT_BIN_DAYS` (default 30; `0` keeps binned
  chats for good) the attention tick erases a binned chat
  (`_bin_shred_due`, the same erase as Shred). An erase that fails leaves
  the chat in the Bin for the next tick.
- **An arrival** brings a binned chat back only when it is a person's (a
  *protected* chat, below); anyone else's — the advertiser writing again —
  stays in the Bin, and as quiet as a muted chat: no attention arrival, no
  push, a VIP's neither. A muted chat stays where it is either way.
- **A starred chat** is never binned: the tray and the bar offer no Bin for
  one, and binning unstars.
- Binning is the user's act: `binned: true` on the agent door
  (`POST /internal/chats/<id>/flags`) needs the proof of a dashboard
  thread's turn the user started (`X-User-Turn`, `RETINUE_USER_TURN`), and
  is refused (`403`) without it — a scheduled job, a triage follow-up, any
  other session. An arrival turn's bin is refused like its mute
  (`_turn_flags`).

The sections fill as soon as the sorting pass has answered — a few minutes
for several dozen chats — while Ara's notes are still being written; the
Sorting disclosure says how many are still on their way. A chat shelved or
binned from here leaves its section at once.

Leaving the page for a chat and coming back shows the Desk as the stored
sorting has it, with nothing sorted anew; only the Triage button and *Sort
again* start a run. An old `chats.html#triage` link lands on the Desk, the
hash dropped in place.

Triage never acts on a chat by itself. Archive and delete are the user's
presses; the follow-up turn is told to send nothing, change no flag and queue
nothing.

## When it runs

Every inbound message passes, in order:

| Step | Who | Model | When |
|---|---|---|---|
| 1. VIP, or an instruction timed *arrival* | an **arrival turn** in the chat's companion, full tools | the companion's | on arrival |
| 2. An instruction timed *sweep* | the same arrival turn, **deferred** | the companion's | at the next sweep |
| 3. Everyone else | the **sorting pass**: tool-less, batched | `CHAT_TRIAGE_MODEL`, else the frontier tier | at the next sweep |

A **sweep** is steps 2 and 3 together: the waiting instructed turns, and the
sorting of every Desk chat whose sorting is missing or stale (*Scope*). It
runs:

- **On the Triage press** (`POST /chats/triage`), whatever the hour, and
  however recently the last one ran. *Sort again* and feedback stay as they
  were (below).
- **On the schedule** (`CHAT_SWEEP_SCHEDULE`, in `RETINUE_DISPLAY_TZ`). The
  default is hourly on weekdays from 07:00 to 19:00, every three hours on
  weekday evenings until 22:00 and at weekends from 08:00 to 22:00, and
  nothing at night: the 07:00 sweep (08:00 at weekends) picks up the night.
  **A scheduled slot with nothing new since the last sweep is skipped**:
  no model call at all, and the last sort the page shows (`sweep.last_at`)
  stays the last real one — a skipped slot sorted nothing. One slot is swept
  however many passed while the gateway was down, and the slot handled last
  is kept (`triage.json`, `sweep.slot`), so a restart neither repeats nor
  loses one.
- **After every urgent turn.** When an arrival turn started on arrival — a
  VIP's, or an instruction timed *arrival* — has **completed**, a sweep
  starts at once, at any hour, night included. It resets the sweep clock:
  the next scheduled slot then runs only if something new arrived since. The
  urgent turn itself is never held for the sweep; the sweep starts once it
  is over. A turn that failed starts none, and neither does a turn the
  sweep itself ran.

  The urgent turn is **not** given the other chats to sort. It holds tools
  (it drafts, files, adds calendar entries), and the other chats are
  strangers' words; handed to it, a crafted message could make a
  tool-holding turn act. The sweep it triggers is the ordinary tool-less
  pass, where a message can at worst mis-sort its own chat.

Opening the Conversations page starts nothing: it shows the stored sorting.

**One sweep at a time.** A sweep that finds the sorting still busy (a press,
another sweep, follow-ups) waits for it to end and then runs — one such
waiting sweep at a time, whatever asked for it. The press while one sorts
starts nothing and shows that run (`busy`), as before.

### Scope

A sweep sorts **the Desk**: every chat not archived and not binned, **read
or unread** — the read ones were never sorted before issue #505, and are
now. Left out:

- a **starred** chat: it stands outside the sorting; the next sweep after
  it is unstarred sorts it;
- a chat that **waits on the other side** (the user wrote last: on the
  Shelf until an answer comes or its `expect_by` passes; *dashboard.md*,
  "whose turn");
- a chat whose instructed arrival **waits for this sweep's turn**: that turn
  gives its word (*Arrival turns*), not the pass;
- a chat whose expected answer **did not come in time** (`no_answer`): the
  page puts it under *Needs you* whatever a sorting says, so it is not
  sorted;
- conversations with Ara (`ara:<id>` rows): never swept or proposed.

The freshness rules stay: a chat sorted before is not sorted again until a
message comes in (`inbound_seq`), the user writes in it, or an arrival turn's
word goes stale. A sorting that failed for the message the chat has now is
tried again by the next sweep that runs, but it is no reason for a scheduled
one to run.

**The first sweeps after deployment** meet every read chat that was never
sorted. A sweep the schedule or an urgent turn starts sorts at most
`CHAT_SWEEP_MAX` (96) of them, the newest first, in batches of
`CHAT_TRIAGE_BATCH` (12), `CHAT_TRIAGE_CONCURRENCY` (4) calls at once; the
rest are still new at the next slot, so a backlog of a few hundred is worked
off within a few hours of the first morning. The press sorts at most
`CHAT_SWEEP_PRESS_MAX` (200), also the newest first, so the first press after
an upgrade cannot spend without bound; the rest are taken by the next press
or sweeps. How many a capped sweep left is `sweep.unsorted`, and the page's
Sorting line says "N more not sorted yet".
What it costs: one frontier call per 12 chats, each a prompt of at most
2400 characters of messages per chat plus the instruction — roughly 10k
input tokens and 1k output tokens a call. A backlog of 300 chats is 25
calls; afterwards a sweep sorts the handful that arrived since, usually in
one call, and a quiet slot costs nothing.

### Instructed senders: when the instruction is worked

A contact's instruction carries a **timing** (`kb:instructionTiming`,
`contacts.py update <id> --instruction-timing arrival|sweep`;
[contacts.md](contacts.md), "The instruction"):

- **`arrival`** — a turn works each message the moment it lands, as it
  always has. **A missing timing is `arrival`**, so no instruction written
  before the field existed changes how it is worked.
- **`sweep`** — the message waits for the next sweep. On arrival nothing
  runs and nothing rings: the chat has the message (the rail accepts it,
  with no job), it shows under *New arrivals* with no sorting, and
  `GET /chats/triage` lists it in `sweep.waiting`. The next sweep runs the
  turn exactly as an arrival would have — the same companion turn, the same
  brief, the verdict, the ring the verdict decides (a failed turn rings by
  the failure rule), the triage word via `chat-verdict.py` — so the
  sender's instruction is followed and its verdict may ring then.

A **VIP is always worked on arrival**, whatever the timing says. With no
schedule (`CHAT_SWEEP_SCHEDULE=off`) or the sorting off (`CHAT_TRIAGE=0`),
nothing would come to work a deferred message by itself, so a `sweep` timing
is worked on arrival then, and anything that waited from before is worked at
the next start.

**Nothing waiting is lost.** The waiting arrivals are kept in
`<CHAT_STATE_DIR>/sweep-deferred.json` (written atomically before the rail
answers), with what the turn needs: the message, its stored files, its place
in the chat's count, the read count at arrival (a user who reads or answers
the chat before the sweep is not rung for it, as with any instructed ring).
A mail stays owed on the chat's state meanwhile (`untold`,
`chat_state.owes`) and is told when its ring goes out — so after a restart
the next sweep finds the record and runs its turn, and a mail whose turn
had already completed only gets the ring it was still owed. A turn that
fails is tried again at the next sweep (the failure rule has rung it, so the
retry rings nothing), at most three times. Where the user has taken the
instruction away meanwhile, the waiting message is delivered as anyone's —
listed by the attention model — and no turn runs.

**Put away meanwhile, it is owed nothing.** Where the chat left the Desk
before the sweep — the user binned or shelved (archived or muted) it, or a
rule took it — the waiting arrival is dropped and noted as told: no turn
runs, nothing rings, and the chat is not brought back. The user's act and a
rule's move drop the record at once (`_sweep_drop_deferred`); the sweep
checks again before it starts a turn (in the Bin, or archived since the
arrival was deferred: `_sweep_start_turn`), and a ring the sweep's turn
still owes is not delivered into a chat that is in the Bin or was put on the
Shelf by the user (`_instructed_deliver`). A chat that was already archived
(muted) when the message came stays quiet as ever.

## How it works

```
sweep ─► the press, a scheduled slot, an urgent turn that ended
           │  waiting instructed turns ──► their companion turns (in the background)
           │  scope: the Desk, minus fresh results, starred and waiting chats
           ▼
         batches of CHAT_TRIAGE_BATCH (12) chats ──► frontier tier, tool-less,
           │  CHAT_TRIAGE_CONCURRENCY (4) at once      one JSON answer a batch
           ▼
         per chat: {bucket, note, reply, seq}  ──► triage.json (chat state dir)
           │
           └─ bucket = action ─► follow-up: a companion turn on the
                                 frontier tier (CHAT_TRIAGE_FOLLOWUP_CONCURRENCY
                                 at once, CHAT_TRIAGE_FOLLOWUPS a run)
                                 → Ara's note, a staged reply where wanted
```

The parts are `scripts/chat_triage.py` (prompt, answer, store, run — no I/O
of its own, tested without a model) and the glue in `scripts/web-gateway.py`
(`_triage_*`): each chat's digest, the spawn, the follow-up; and
`scripts/chat_sweep.py` (the schedule's format and clock, the waiting
instructed turns' store — no I/O of its own beyond that file) with its glue
`_sweep_*` in the gateway: the scope, the triggers, the deferred turns.

### The sorting pass

One `claude -p` per batch, spawned like the mail trim's turn: **no tools, no
MCP server, no session kept, away from `/workspace`**, the allowlisted
environment. Everything in its prompt but the fixed instruction is a
correspondent's, so it has nothing to act with: at worst a message mis-sorts
its own chat, and the user sees that row.

Each chat is one numbered `<chat>` element — its channel, kind (chat, group
chat, mail thread) and name as escaped attributes, its messages as escaped
`<msg at from>` elements: the user's own last message and everything since,
else the last three; at most six messages, 700 characters each, 2400 a chat,
with what was cut said. The instruction defines the buckets — `action`
(the user should do or decide something; automated senders can need action:
a tax reminder from a no-reply address is action), `archive` (*keep it on
the Shelf*: nothing to do, worth keeping) and `delete` (*propose it for the
Bin*: nothing to do, nothing to keep — nothing is erased by the word, and
the Bin keeps the whole conversation for its grace period) — says to prefer
*action* when unsure between it and the others and *archive* when unsure
between archive and delete, and asks for a one-sentence note in the chat's
own language — the mechanism is language-agnostic. The stored names stay
`action`/`archive`/`delete`; the page shows them as **Needs you**,
**Proposed for the Shelf** and **Proposed for the Bin**.

The answer must be one JSON object, `{"chats": [{"n", "bucket", "note",
"reply"}]}`, optionally fenced. An entry for a chat outside the batch, an
unknown bucket, or a chat named twice is dropped; a chat the answer leaves
out, or whose batch failed, is stored **unsorted** with the reason — never
guessed.

The model is `CHAT_TRIAGE_MODEL`, else the **frontier tier**
(`RETINUE_FRONTIER_MODEL`), else the deployment's pinned model
(`RETINUE_CLAUDE_MODEL`), else claude's own default — never the router tier
or a fast model (issue #505). Several dozen chats take a few minutes; the
lists fill in as each batch answers.

### The follow-up

Each chat sorted *action* is handed, as soon as its batch answers, to one
turn in that chat's companion thread (created if it has none) on
`CHAT_TRIAGE_FOLLOWUP_MODEL`, else the frontier tier
(`RETINUE_FRONTIER_MODEL`), else the companion's own model. It does for the
user what the companion's *Propose* chip does, under a prompt of its own:
the chip always drafts, except to a sender no person reads, while this turn
drafts only where a reply is wanted. The prompt quotes the sorting's note
as data and asks the turn to read the chat, tell the user in two or three sentences what to do
(or that the note was wrong), have the `secretary` write a reply and stage it
in the draft where one is wanted — and nothing else: no send, no flag, no
calendar entry, nothing queued; such steps are offered as chips. The turn
carries no user-turn proof and may not type on a paired device (it is an
arrival-style turn, `_conv_worker(arrival=…)`), and it pushes nothing: the
Desk shows it. Its own reply — handed back by the worker that stored it, never read off
the thread, where another turn may have answered since — is copied, as
words, onto the triage entry
(600 characters; the full note is in the companion).

A follow-up is a full-tool turn on a correspondent's words — the same
exposure as the user tapping *Propose* on that chat, which is what the press
stands for. So only the press buys follow-ups: a sweep the schedule or an
urgent turn starts never runs one. `CHAT_TRIAGE_FOLLOWUPS` bounds how many one press buys; the
rest are marked *skipped* and say so on the row.

**Follow-ups are off by default** (`CHAT_TRIAGE_FOLLOWUPS=0`): the press
then only sorts, and an action row shows the sorting's note alone, with no
*skipped* mark. The reason: what keeps a follow-up from sending, queuing or
setting flags is its prompt, not the backend. The turn carries no user-turn
proof, yet a token-less `chat-flags.py` call on a messenger chat acts with
the user's authority, and the push CLIs send or queue by the account's
policy. Unlike a VIP's or an instructed sender's arrival turn, triage would
run that turn on a chat from anyone — so a crafted message could do what the
prompt forbids. Follow-ups become the default once the backend enforces a
triage-turn capability that refuses those calls; until then a deployment
that accepts the exposure opts in with a number.

### Document marks

Besides the bucket, the pass may mark a mail as a portal notice (`doc:
notice`, with the board line) or as carrying an invoice or receipt (`doc:
bill`). The gateway then files the notice on the board, or — for a mail the
provider verified (DMARC) from an address the user approved, past the IBAN
check — the document into the letterbox, and otherwise asks the user in the
companion — fixed steps, no model: [doc-intake.md](doc-intake.md).

### Protected chats: never proposed for deletion

Deleting a chat erases the **whole conversation** — on a messenger its
ledger, media and companion at once — not the message that was judged. So a
chat with a person is never proposed for *delete*, whoever judged it:

- **protected** (`protected` on every GET /chats row, `_chat_protected`): a
  one-to-one messenger chat, or a chat the user wrote in (or an agent for
  them — `participated`). Being in the address book (`in_contacts`) is **not**
  protection: a contact is often only the hook for an instruction ("put it on
  the notice board, then propose the Bin"), so who is never to be binned is
  the user's word — a contact instruction ("never propose binning mail from
  family and friends") or a rule — not a hard rule of the framework;
- the sorting pass is told so, and whatever it answers, a protected chat's
  `delete` is stored as `archive` with `guarded: true`
  (`chat_triage.guard`);
- an arrival turn's `--triage delete` on a protected chat is kept as
  `archive` the same way (`_triage_protected`; a chat the list cannot place
  counts as protected — a wrong *archive* costs a swipe, a wrong *delete* a
  conversation);
- the page lists a stored `delete` word on a protected chat under *proposed
  archive*, which covers words stored before the guard.

The user's own press still deletes any chat. This is step 1 of issue #505
(Desk / Shelf / Bin), which replaces deletion from triage with a Bin that
keeps everything for a grace period.

### Arrival turns

A message from a VIP or from a sender with a standing instruction already
buys a model turn — on arrival, or for an instruction timed `sweep` at the
next sweep (*When it runs*) — in the chat's companion, with the sender's
instruction, the chat and the tools ([messenger-chats.md](messenger-chats.md),
*Inbound flow*; [contacts.md](contacts.md), "The instruction"). That turn
also says how triage lists the chat, so the next sweep spends no second
judgement on it:

```
chat-verdict.py --chat <id> --triage <action|archive|delete> --triage-note "<one sentence>"
```

- An instructed turn adds `--triage` and `--triage-note` to the verdict it
  sets anyway (`--importance …`); a VIP's turn, which sets no importance,
  gives the triage word alone, as the last step of its prompt. The endpoint
  (`POST /internal/chats/<id>/verdict`) takes the triage word from any
  running arrival turn, and the importance verdict, as before, only from an
  instructed one (`409` for a VIP's; `400` for an instructed turn without
  importance).
- The word is kept when the turn **completes** — not when it is given — as
  an entry with `source: "arrival"` for the newest message count the turn
  worked (`seq`), and with the turn's own reply in the companion as Ara's
  note on the row (`followup.state: done`), so an action row opens on her
  pane. A turn that fails leaves no word; the chat is sorted by the next
  sweep as any other. Where the worked messages stand in the count is read
  by message id, as the turn's own archive reads it, since a merge of the
  chat while the turn ran renumbers the count; a message placed by no id in
  a merged chat leaves no word either.
- A sorting skips such a chat while its word is fresh — *Sort again* and
  feedback included: the arrival turn had more to go on than the tool-less pass.
  A newer message makes it stale, and the next sweep sorts the chat as any
  other. A batch that was out when the word landed does not overwrite it:
  the check and the write are one operation under the store's lock.
- A word never replaces an entry for a **newer** message — a sorting that
  ran while the turn did, a later turn's word — the same compare-and-write.
- A mail batch too big to quote whole is worked in turns (the newest mails
  first, the older ones deferred to a turn of their own). No one of those
  turns has seen every mail, so **none leaves a word**: a first turn's
  `archive` must not cover an older mail it was told to leave alone. The
  next sweep judges the thread.

### Feedback

Inside the Sorting disclosure, under its status line, is **Feedback on the sorting**: a field for
what the sorting got wrong, in the user's own words ("Mails from my bank
are never to be deleted", "a school newsletter is action"), and the notes
saved so far, each with ✕ to take it back. **Save and sort again** keeps the
note for every run from now on and sorts every Desk chat again with it
(`again`) — but one an arrival turn judged and nobody has spoken in since
(*Arrival turns*) — so the correction applies to the whole list at once. While a run
is busy the note is still saved, and the next sweep uses it.

The notes reach the sorting pass as a `<guidance>` block between the
instruction and the chats — each escaped on a line of its own, and said to
outrank the default rules where they disagree. They are the user's words,
set apart from the chats', which stay data whatever they say. At most
`MAX_NOTES` (30) are kept, the oldest giving way, each at most
`NOTE_TEXT_CHARS` (400) characters. Notes are guidance to the sorting model,
not rules the gateway enforces: a note that the model reads differently
than meant shows in the next sorting, and is fixed by another note or by
taking that one back.

### The store

`<CHAT_STATE_DIR>/triage.json`: the last run (`state`: running, done,
failed, interrupted; `total`, `sorted`, `failed`, times) per chat
`{bucket, note, reply, seq, at, run, error?, followup?: {state, text?}}`,
the feedback notes `[{id, text, at}]`, and the sweeps `{last_at, reason,
slot, deferred}` (the last sweep that sorted, what started it — `press`,
`schedule`, `urgent` — the newest scheduled slot handled, and how many it
left for its cap). Beside it, `sweep-deferred.json` holds
the instructed arrivals waiting for a sweep (*When it runs*).
Atomic writes; a run or follow-up a dead process left running reads as
interrupted; entries of chats that are gone — deleted (no state document)
or merged into another — are pruned on the next sweep. A chat merely missing
from that sweep's list is not gone (the life store may still serve an older
index after a restart), and its entry, an arrival turn's word included, stays. A
follow-up writes only onto the entry of its own run.

## API

- `GET /chats/triage` → `{enabled, running, busy, model, run, entries, notes,
  sweep}` (`running`: sorting; `busy`: sorting or a follow-up still open;
  `sweep`: `{running, last_at, next_at, schedule, waiting, unsorted}` — a
  sweep is sorting or running waiting turns, when the last sweep really
  sorted (a skipped slot leaves it), the next scheduled slot as an ISO time
  in the display zone (null with no schedule), the schedule in force (`off`
  for none), the chats whose instructed arrival waits for the next sweep
  (shown under *New arrivals*, saying so), and how many Desk chats the last
  sweep left for its cap). Which
  entries are shown is the page's to decide against its list (archived chats
  and chats with a newer `inbound_seq` are not in a bucket; nor is a chat
  whose newest message is the user's own, sent after the sorting — the
  action it suggested was most likely taken, and no message came in to
  change `inbound_seq`: it shows under *New arrivals*, saying why).
- `POST /chats/triage` — a sweep now (body `{again?, feedback?}`; `feedback` saves a note
  and implies `again`, `400` for one empty or over 400 characters) → `202 {started: true, total,
  skipped, …payload}` for a run started (`total` 0: nothing new to sort),
  `200 {started: false, busy: true, …}` while one sorts or its follow-ups work, `409` with
  `CHAT_TRIAGE` off, `502` with the life store down, `403` cross-site (the
  press spends model calls on the user's behalf).
- `POST /internal/chats/<id>/verdict` (the agent token; `chat-verdict.py`)
  also takes `{triage, triage_note}` from a running arrival turn — *Arrival
  turns*.
- `POST /chats/triage/notes` (body `{remove: <note id>}`) → `200` with the
  payload, `404` for no such note, `403` cross-site. It starts no run.

### The schedule's format

`CHAT_SWEEP_SCHEDULE` is rules separated by `;`, each `<days> <from>-<to>/<every>`
(slots from `<from>` to `<to>`, both included) or `<days> <at>` (one slot).
Days are `mon` … `sun`, a range (`mon-fri`; `fri-mon` wraps), a list
(`mon,wed,fri`) or `daily`; times are `HH` or `HH:MM` (`24` only as the end of
a window); intervals `<n>h` or `<n>m`. Overlapping rules give each slot once.
`off` (or empty, `none`) is no schedule. A schedule that does not parse is
logged and the default is used. Examples: `mon-fri 08-18/2h`,
`daily 07:30; daily 12:30; daily 18:30`.

## Configuration

| Variable | Default | |
|---|---|---|
| `CHAT_TRIAGE` | `1` | `0`/`false`/`no`/`off` switches the sorting off — the button's endpoint and the scheduled sweeps |
| `CHAT_TRIAGE_MODEL` | frontier tier (`RETINUE_FRONTIER_MODEL`), else `RETINUE_CLAUDE_MODEL` | the sorting pass; never the router tier |
| `CHAT_SWEEP_SCHEDULE` | `mon-fri 07-19/1h; mon-fri 19-22/3h; sat-sun 08-22/3h` | when sweeps run by themselves, in `RETINUE_DISPLAY_TZ`; `off` for none (the button and urgent turns still sweep) |
| `CHAT_SWEEP_MAX` | `96` | chats one scheduled or urgent sweep sorts at most, the newest first |
| `CHAT_SWEEP_PRESS_MAX` | `200` | chats one Triage press sorts at most, the newest first (the rest: the next press or sweeps) |
| `CHAT_SWEEP_TURN_CONCURRENCY` | `2` | waiting instructed turns a sweep runs at once |
| `CHAT_TRIAGE_FOLLOWUP_MODEL` | frontier tier, else the companion's | the follow-up turns |
| `CHAT_TRIAGE_BATCH` | `12` | chats per call |
| `CHAT_TRIAGE_CONCURRENCY` | `4` | calls at once |
| `CHAT_TRIAGE_TIMEOUT` | `300` | seconds a call may take |
| `CHAT_TRIAGE_FOLLOWUPS` | `0` (off) | follow-ups one press buys (a scheduled or urgent sweep buys none); see "Follow-ups are off by default" |
| `CHAT_TRIAGE_FOLLOWUP_CONCURRENCY` | `2` | follow-ups at once |

## Not built

- **Showing Ara's suggestions off the Desk.** A chat where Ara wrote
  something — a triage follow-up, an instructed turn's flags — is marked on
  the Shelf only by a staged draft's preview. Surfacing her note on
  the list and on the home's attention row, for archived chats too, is the
  next design ([dashboard.md](dashboard.md), the instruction line).
- Moving a row to another section by hand, and learning from it (feedback
  is said in words, not by moving rows).

## Tests

`tests/test_chat_triage.py` (prompt, answer, store, run),
`tests/test_chat_sweep.py` (the schedule's format, the default, one slot per
tick, the waiting turns' store across a restart),
`tests/test_chat_triage_gateway.py` (the endpoints over the real handler:
scope — read chats in, starred out — spawn flags, the frontier default,
follow-up model and companion, freshness, `again`, the cross-site and off
refusals; the sweep: a slot with nothing new makes no call, an urgent turn
sweeps once it completed and a failed one does not, a `sweep`-timed
instruction waits and is worked at the sweep with its verdict and word),
`tests/test_webapp_chat_triage.py` (the Desk's
sorted sections), `tests/test_webapp_conversations_page.py` (placement,
holding still, the snapshot actions).
