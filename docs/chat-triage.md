# Chat triage — clearing the Chats page on one press

## Problem

The delivery gate spends a model turn only on a VIP's or an instructed
sender's message ([messenger-chats.md](messenger-chats.md), *Inbound flow*;
[mail-chats.md](mail-chats.md), *The gate*). Every other message lands in
its chat and nobody judges it. That is cheap, and it leaves the *Unread* tab
long: newsletters are filed as news already, but invoices from no-reply
addresses, receipts, account notices, a friend's "thanks!" and advertising
all sit side by side, and the user has to open each one to decide.

Judging each message as it arrives would undo the gate's economics. Triage
judges **on the user's press, many chats per model call**: one fast pass over
the whole backlog, which puts each chat in one of three lists, and a
higher-tier look only at the chats that need the user.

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
| **Proposed for the Bin** | `delete`: nothing to do, nothing to keep | **Bin all** (one Undo for the section; nothing is erased — see *The Bin* below) |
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
and kept whole — messages, media, companion. The Chats page lists them
under a **Bin** tab, with when each is shredded (`shred_at`), where a swipe
right or **Restore** takes a chat back out and **Shred** (two taps) erases
it at once with the existing erase (`POST /chats/<id>/delete`).

- **The Shredder**: after `CHAT_BIN_DAYS` (default 30; `0` keeps binned
  chats for good) the attention tick erases a binned chat
  (`_bin_shred_due`, the same erase as Shred). An erase that fails leaves
  the chat in the Bin for the next tick.
- **An arrival** brings a binned chat back only when it is a person's (a
  *protected* chat, below); anyone else's — the advertiser writing again —
  stays in the Bin. A muted chat stays where it is either way.
- **A starred chat** is never binned: the tray and the bar offer no Bin for
  one, and binning unstars.
- Binning is the user's act: an arrival turn's `--bin` is refused like its
  mute (`_turn_flags`).

The sections fill as soon as the fast pass has answered — a minute or two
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

**Only on the press** — there is no schedule, and an arrival never starts a
sorting (an arrival turn that runs anyway leaves its own word: *Arrival
turns* below). The
Triage button is the press: `POST /chats/triage {}` sorts every chat on the
*Unread* tab that has no fresh word — a chat sorted before and not spoken in
since (same `inbound_seq`, and no message of the user's own newer than the
sorting) is not sorted again, so pressing twice spends nothing the second
time. **Sort again** (`{again: true}`) sorts them all,
except a chat an arrival turn judged and nobody has spoken in since.
One run at a time, and a run lasts until its follow-ups are over too: a
press while one sorts or while Ara's notes are still on their way starts
nothing and shows that run (`busy`; *Sort again* is disabled meanwhile), so
two turns never work one companion and its draft at once.

Why only the *Unread* tab: that is the backlog. A read chat triage sorted
before stays in its section until it is archived, deleted or spoken in; a
read chat it never sorted is not shown, and neither is a read chat whose
word failed or went stale (a newer message, the user's own included): *Not
sorted* holds only what the next press sorts, so a row there never waits
for a sorting that will not come.

## How it works

```
press ─► POST /chats/triage
           │  scope: the Unread tab, minus fresh results
           ▼
         batches of CHAT_TRIAGE_BATCH (12) chats ──► fast model, tool-less,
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
(`_triage_*`): the scope, each chat's digest, the spawn, the follow-up.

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
with what was cut said. The instruction defines the buckets (automated
senders can need action: a tax reminder from a no-reply address is action),
says to prefer *action* when unsure between it and the others and *archive*
when unsure between archive and delete, and asks for a one-sentence note in
the chat's own language — the mechanism is language-agnostic.

The answer must be one JSON object, `{"chats": [{"n", "bucket", "note",
"reply"}]}`, optionally fenced. An entry for a chat outside the batch, an
unknown bucket, or a chat named twice is dropped; a chat the answer leaves
out, or whose batch failed, is stored **unsorted** with the reason — never
guessed.

The model is `CHAT_TRIAGE_MODEL`, else the router tier
(`RETINUE_ROUTER_MODEL`), else `haiku`: fast enough that several dozen chats
come back in a couple of minutes.

### The follow-up

Each chat sorted *action* is handed, as soon as its batch answers, to one
turn in that chat's companion thread (created if it has none) on
`CHAT_TRIAGE_FOLLOWUP_MODEL`, else the frontier tier
(`RETINUE_FRONTIER_MODEL`), else the companion's own model. It is the
companion's *Propose* chip run for the user, with the sorting's note quoted
as data: read the chat, tell the user in two or three sentences what to do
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
stands for. `CHAT_TRIAGE_FOLLOWUPS` bounds how many one press buys; the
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

### Protected chats: never proposed for deletion

Deleting a chat erases the **whole conversation** — on a messenger its
ledger, media and companion at once — not the message that was judged. So a
chat with a person is never proposed for *delete*, whoever judged it:

- **protected** (`protected` on every GET /chats row, `_chat_protected`): a
  one-to-one messenger chat, a chat the user wrote in (or an agent for them —
  `participated`), or a chat with somebody in the address book
  (`in_contacts`);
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
buys a model turn on arrival, in the chat's companion, with the sender's
instruction, the chat and the tools ([messenger-chats.md](messenger-chats.md),
*Inbound flow*; [contacts.md](contacts.md), "The instruction"). That turn
also says how triage lists the chat, so the next press spends no second,
weaker judgement on it:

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
  press as any other. Where the worked messages stand in the count is read
  by message id, as the turn's own archive reads it, since a merge of the
  chat while the turn ran renumbers the count; a message placed by no id in
  a merged chat leaves no word either.
- A sorting skips such a chat while its word is fresh — *Sort again* and
  feedback included: the arrival turn had more to go on than the quick pass.
  A newer message makes it stale, and the next press sorts the chat as any
  other. A batch that was out when the word landed does not overwrite it:
  the check and the write are one operation under the store's lock.
- A word never replaces an entry for a **newer** message — a sorting that
  ran while the turn did, a later turn's word — the same compare-and-write.
- A mail batch too big to quote whole is worked in turns (the newest mails
  first, the older ones deferred to a turn of their own). No one of those
  turns has seen every mail, so **none leaves a word**: a first turn's
  `archive` must not cover an older mail it was told to leave alone. The
  next press judges the thread.

### Feedback

Inside the Sorting disclosure, under its status line, is **Feedback on the sorting**: a field for
what the sorting got wrong, in the user's own words ("Mails from my bank
are never to be deleted", "a school newsletter is action"), and the notes
saved so far, each with ✕ to take it back. **Save and sort again** keeps the
note for every run from now on and sorts every unread chat again with it
(`again`) — but one an arrival turn judged and nobody has spoken in since
(*Arrival turns*) — so the correction applies to the whole list at once. While a run
is busy the note is still saved, and the next press uses it.

The notes reach the sorting pass as a `<guidance>` block between the
instruction and the chats — each escaped on a line of its own, and said to
outrank the default rules where they disagree. They are the user's words,
set apart from the chats', which stay data whatever they say. At most
`MAX_NOTES` (30) are kept, the oldest giving way, each at most
`NOTE_TEXT_CHARS` (400) characters. Notes are guidance to the fast model,
not rules the gateway enforces: a note that the model reads differently
than meant shows in the next sorting, and is fixed by another note or by
taking that one back.

### The store

`<CHAT_STATE_DIR>/triage.json`: the last run (`state`: running, done,
failed, interrupted; `total`, `sorted`, `failed`, times) per chat
`{bucket, note, reply, seq, at, run, error?, followup?: {state, text?}}`,
and the feedback notes `[{id, text, at}]`.
Atomic writes; a run or follow-up a dead process left running reads as
interrupted; entries of chats that are gone — deleted (no state document)
or merged into another — are pruned on the next press. A chat merely missing
from that press's list is not gone (the life store may still serve an older
index after a restart), and its entry, an arrival turn's word included, stays. A
follow-up writes only onto the entry of its own run.

## API

- `GET /chats/triage` → `{enabled, running, busy, model, run, entries, notes}`
  (`running`: sorting; `busy`: sorting or a follow-up still open). Which
  entries are shown is the page's to decide against its list (archived chats
  and chats with a newer `inbound_seq` are not in a bucket; nor is a chat
  whose newest message is the user's own, sent after the sorting — the
  action it suggested was most likely taken, and no message came in to
  change `inbound_seq`: it shows under *New arrivals*, saying why).
- `POST /chats/triage` (body `{again?, feedback?}`; `feedback` saves a note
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

## Configuration

| Variable | Default | |
|---|---|---|
| `CHAT_TRIAGE` | `1` | `0`/`false`/`no`/`off` switches the button's endpoint off |
| `CHAT_TRIAGE_MODEL` | router tier, else `haiku` | the sorting pass |
| `CHAT_TRIAGE_FOLLOWUP_MODEL` | frontier tier, else the companion's | the follow-up turns |
| `CHAT_TRIAGE_BATCH` | `12` | chats per call |
| `CHAT_TRIAGE_CONCURRENCY` | `4` | calls at once |
| `CHAT_TRIAGE_TIMEOUT` | `180` | seconds a call may take |
| `CHAT_TRIAGE_FOLLOWUPS` | `0` (off) | follow-ups one press buys; see "Follow-ups are off by default" |
| `CHAT_TRIAGE_FOLLOWUP_CONCURRENCY` | `2` | follow-ups at once |

## Not built

- **Showing Ara's suggestions off the Desk.** A chat where Ara wrote
  something — a triage follow-up, an instructed turn's flags — is marked on
  the Shelf only by a staged draft's preview. Surfacing her note on
  the list and on the home's attention row, for archived chats too, is the
  next design ([dashboard.md](dashboard.md), the instruction line).
- Moving a row to another section by hand, and learning from it (feedback
  is said in words, not by moving rows).
- Triage of the *Read* tab.

## Tests

`tests/test_chat_triage.py` (prompt, answer, store, run),
`tests/test_chat_triage_gateway.py` (the endpoints over the real handler:
scope, spawn flags, follow-up model and companion, freshness, `again`, the
cross-site and off refusals), `tests/test_webapp_chat_triage.py` (the Desk's
sorted sections), `tests/test_webapp_conversations_page.py` (placement,
holding still, the snapshot actions).
