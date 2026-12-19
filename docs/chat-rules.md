# Rules: "everything from X goes to the Shelf / the Bin"

Issue #505, step 4. A **rule** is the user's standing word about a sender, a
domain, a contact or a subject: every conversation it catches goes to the
**Shelf** or the **Bin**, both what is on the Desk now (after a preview) and
whatever arrives from now on. A rule costs no model turn. A matching message
goes straight to its place on arrival, before the delivery gate, so it rings
nothing and nobody judges it. Rules replace contact instructions that only say
"delete silently" and spend a full turn per mail.

A rule moves chats. It never erases them: the Bin keeps a chat for the grace
period (`CHAT_BIN_DAYS`), and the Shredder erases it only after that
([chat-triage.md](chat-triage.md), "The Bin").

## What a rule is

```json
{"id": "r-3f9a0c1d2e4b",
 "match": {"sender": "news@example.org"},
 "target": "bin",
 "include_protected": false,
 "created_at": "2026-12-18T10:00:00Z",
 "note": "the user's words, optional"}
```

| Kind | `match` | Catches | Channels |
|---|---|---|---|
| sender | `{"sender": "news@example.org"}` | that address, exactly, case-insensitive; or a messenger handle (`+41791234567`, a Telegram id) | mail and messengers |
| domain | `{"domain": "example.org"}` | any address at the domain or at a domain below it (`a@mail.example.org`), never a look-alike (`notexample.org`) | mail |
| contact | `{"contact": "<id>", "messengers": false}` | every e-mail address of that address-book person; with `messengers: true` their messenger chats too (their accounts and numbers) | mail (+ messengers) |
| subject | `{"subject": "weekly digest"}` | a mail whose subject contains the phrase | mail |
| sender + subject | `{"sender": "…", "subject": "…"}` | both | mail |

- **No regular expressions.** A phrase is a phrase: matched after Unicode
  NFKC and case folding (`STRASSE` catches `Straße`, any script), with runs of
  whitespace read as one space. Nothing has to be escaped.
- Values are normalized when a rule is made: an address lowercased (and
  `mailto:` dropped), a phone number or WhatsApp JID as E.164, a domain
  without `@`, `*@` or `*.`. What is no address, no domain, or a phrase
  shorter than 2 characters is refused.
- **Messenger chats and groups match sender rules only**: sender, and contact
  with `messengers`. A subject or domain rule never touches them. A
  one-to-one chat is matched by its peer, a group by its own id (a rule on a
  member's number does not take the group).
- A mail is matched by the **gate sender** (the one `From` address the gate
  took the mail for, `docs/mail-chats.md`, "Who the sender is"), never by a
  display name or a `Sender` header. A mail with no gate sender is caught
  only by a subject rule. The subject is checked against the mail's own
  subject and the thread's name. On the list (preview and `apply`), a mail
  thread is matched by its peer and its name — see *Retroactive* for how
  that differs.

## Precedence: star > rule > triage

- A **starred** conversation is never moved by a rule, neither on arrival nor
  when a rule is applied. The preview counts it as `starred_count`.
- A rule moves before anything else sees the arrival. Triage (the sorting
  pass, the sweep, arrival turns) only proposes, and it never sees a chat a
  rule has already put away: the Shelf and the Bin are outside its scope.
- Where several rules catch one arrival, the Shelf wins over the Bin (nothing
  is lost there), then the older rule.

## Protected chats

A chat with a person is protected (`_chat_protected`, the guard of
[chat-triage.md](chat-triage.md)): a one-to-one messenger chat, a chat the
user wrote in, or a chat with somebody in the address book. Rules treat them
like this:

- A **subject or domain rule** does not name the person, so it skips a
  protected chat unless the rule says `include_protected: true`. The preview
  lists such chats separately (`protected_count`, `protected_examples`), and
  the form shows an **Include them** checkbox under them. Ara asks the user
  before she passes `--include-protected`.
- A **sender or contact rule** names the person. It is the user's word about
  them (blocking a stalker they once wrote to, say) and applies to them.
- On arrival, a guarded rule skips a protected chat in the same way.

## Retroactive, with a preview

`POST /chats/rules/preview` computes over the current chat list (Desk and
Shelf; the Bin is left out) and moves nothing. `POST /chats/rules` with
`apply: true` moves the current matches at once. Without `apply`, the rule acts
only on what arrives from now on. A chat that is already where the rule would
put it, or further away (in the Bin, for a Shelf rule), stays where it is. A
**muted** chat counts as further away for every rule, a Bin rule included: the
user put it away and silenced it themselves, so no rule moves it (and no
restore can meet one muted and bring it back half — unarchived but muted).

**What an existing mail thread is matched by.** An arrival is matched by its
gate sender. The chat state does not keep the gate sender of a thread's mails,
so on the list a mail thread is matched by its **peer**: the address its latest
mail with an address is shown as from (`From`). The two agree for every mail
the gate took for its `From` address. They differ where the gate took a mail
for nobody (no single readable `From`): the chat state then says the peer is
not vouched for (`peer_vouched` false), and the preview and `apply` match such
a thread by no address, as an arrival would. A thread whose older mails came
from someone else is matched by its latest correspondent only. Each preview
example says which address it matched (`matched`; empty for a subject rule),
so the user sees what the rule caught before creating it.

## How a move is made

A rule moves a chat with the user's own flags, through the same function as
the user's press (`_set_chat_flags`, `user=True`). The **Shelf** sets
`archived`, the **Bin** sets `binned` (archived, unstarred, `binned_at`). The
mailbox follows as for the user's archive (the mails leave the inbox), and the
chat's attention item settles.

Each move a rule makes is noted on the chat state in a new, additive field:

```json
"placed_by_rule": {"id": "r-3f9a0c1d2e4b", "at": "2026-12-18T10:00:00Z", "target": "bin"}
```

Any later change of the chat's place clears it: the user's archive, restore,
bin or unbin (any `set_flags` that touches `archived`, `muted` or `binned`),
an arrival that brings the chat back (`unarchive_unless_muted`), a turn's or
the attention timer's archive (`archive_through`, `archive_unless_arrived`),
and a merge that changes the surviving chat's place. `placed_by_rule`
therefore always means "the rule put it here, and it has not moved since".
Code that predates this field ignores it.

A rule's move (on arrival or by `apply`), like the user's own archive, mute
or bin, also drops what the chat had waiting for the next sweep's turn (an
instructed sender timed `sweep`, [chat-triage.md](chat-triage.md)): the
message is noted as told, no turn runs and nothing rings.

**Restore what it moved** (`POST /chats/rules/<id>/restore`) brings back to
the Desk every chat whose `placed_by_rule` names the rule and that is still
where the rule put it. It uses the user's own unarchive/unbin, so the
attention item reopens as after their Restore. A chat the user moved since is
left alone, and so is a muted one: a rule never moves a muted chat, so one
that is muted now was muted by the user after the move, and stays put. **Remove** (`POST /chats/rules/<id>/delete`) drops the rule and
moves nothing back. The chats it moved keep their note, but no restore can
name a removed rule any more.

## On arrival

The hook is `_chat_rule_arrival`, called by the chats rail
(`POST /internal/chats/inbound`, `_chats_inbound_event`) for every inbound
message that is not a backfill. It runs after the message is counted (the chat
holds it, and unread counts stay right) and before the un-archive, the
attention step, the push and the arrival turn. When a rule applies:

- the chat goes to the rule's place; a chat already there or further away
  stays (a new mail in a thread the rule binned stays in the Bin, a
  protected sender's too when the rule includes them, even though a
  person's message would otherwise bring the chat out of the Bin:
  `_chat_bin_returns`). A new mail in such a thread leaves the inbox like
  the thread's others;
- no un-archive, no attention arrival, no push, no model turn (a VIP's and
  an instructed sender's neither), no triage;
- the handover is accepted (`{"accepted": true, "rule": "<id>"}`), so the
  gateway marks the message delivered and forwards it nowhere — as on the
  normal path, only where this rail takes handovers (`CHAT_ARRIVAL_TURNS`)
  or the message is a mail; with the turns off a messenger's gateway
  forwards it as the switch means it to;
- a mail the mail gateway offers again is asked again without a move. If a
  rule takes it, it gets no turn on the second offer either.

**Why the web gateway and not the mail gateway.** The mail gateway decides
nothing about pushes or turns. It persists, gates (`news`, VIP, instructed)
and offers each mail to this same rail, and the web gateway decides the
attention step, the push and the turn ([mail-chats.md](mail-chats.md), "The
gate"). One hook at the earliest point of that decision covers mail and every
messenger alike, and it has everything a rule needs: the chat id, the gate
sender, the subject, the chat's state (star, place) and the protection guard.
`rules.json` therefore stays in the web gateway's state directory. No second
process reads it, and the issue's per-chamber `chat-rules.json` was not needed.
A `news` mail the mail gateway files to the feed never reaches a chat, so no
rule sees it. That is the feed's business ([news.md](news.md)).

A failure inside the hook (an unreadable store, a broken contact file) is
logged and treated as no rule: the message is delivered as ever.

## API

Behind the dashboard's sign-in. Every POST is the user's act: same-origin only
(`_user_act_same_origin`, 403 for a cross-site request), and like a chat's
flags only through the reverse proxy (`_request_from_edge`). Otherwise an
arrival turn inside the container could call the user's endpoint in place of
the internal one.

| | Body | Answer |
|---|---|---|
| `GET /chats/rules` | | `{rules: [rule + {moved, describe}]}` (`moved`: chats still where it put them) |
| `POST /chats/rules/preview` | `{match, target, include_protected?}` | `{count, examples: [{id, name, channel, last, list_group}], protected_count, protected_examples, guarded, starred_count, describe}` (up to 5 examples each; 502 when the chat list is away) |
| `POST /chats/rules` | `{match, target, include_protected?, note?, apply?}` | `{rule, moved}`; an identical rule returns the one there |
| `POST /chats/rules/<id>/delete` | | `{removed}`; 404 for no such rule |
| `POST /chats/rules/<id>/restore` | | `{id, restored, chats}` |

The internal twins under `/internal/chats/rules` are for `scripts/chat-rules.py`
and take the backend token (`X-Conversation-Backend-Token`). `GET` and
`/preview` read for any agent. Creating, removing and restoring need the
**user's word**: the proof of a dashboard thread's turn the user started and
that is running now (`X-User-Turn`, `RETINUE_USER_TURN`, `_user_turn_valid`).
A call carrying an arrival turn's token (`X-Arrival-Turn`) is refused, and so
is one with no proof (a scheduled job, a triage follow-up, a turn that is
over). This is the same distinction `chat-flags.py` relies on
([mail-chats.md](mail-chats.md), "Who is asking").

## Storage

`<CHAT_STATE_DIR>/rules.json`: `{"rules": [rule, …]}`, oldest first, written
atomically (temp file + rename) under one lock, at most 500 rules. An
unreadable file reads as no rules and is overwritten only by the next add or
remove. Chat state gains `placed_by_rule` (above). Both are new; nothing
existing is renamed or repurposed.

## The CLI: `scripts/chat-rules.py`

```bash
chat-rules.py list
chat-rules.py preview --subject "weekly digest" --target shelf
chat-rules.py add     --sender news@example.org --target bin --apply
chat-rules.py add     --domain example.org --target shelf
chat-rules.py add     --contact <id> --messengers --target bin --apply
chat-rules.py add     --subject "promo" --target bin --include-protected --note "…"
chat-rules.py remove  r-3f9a0c1d2e4b
chat-rules.py restore r-3f9a0c1d2e4b
```

Ara uses it when the user tells her ("bin everything from that shop", "shelve
every mail with 'digest' in the subject"): preview first, tell the user the
count and any conversations with people it would catch, then `add` (with
`--apply` to move the current matches too). A standing "bin/shelve everything
from X" is a rule, not a contact instruction: an instruction buys a model turn
for every message.

## The UI

`<retinue-chat-rules>` (`webapp/components/chat-rules.js`) lists the rules
(what each catches, where it puts it, how many it moved; **Remove**, **Restore
what it moved**) and has a form: kind, value(s) (the subject phrase and the
note take dictation; an address or domain is exempt, since it has a machine
format), Shelf/Bin, *Also move what matches now*, **Preview** (the count,
examples, and the conversations with people behind an *Include them*
checkbox), then **Create**. Create stays disabled until there is a preview of
the rule as it stands. The Conversations page mounts it behind a *Rules*
entry.

On a contact's card (`contacts.js`), the editor shows the rules that concern
the person (a contact rule for them, or a sender rule on one of their
handles), read-only with Remove, and **Shelve everything from them** / **Bin
everything from them**, which opens a contact rule and previews it at once.

## Tests

- `tests/test_chat_rules.py`: the module (kinds, normalization, matching,
  folding, guard, order, placement, store).
- `tests/test_chat_rules_gateway.py`: the endpoints over the real handler;
  preview, apply, restore, delete, the arrival hook (VIP included, star,
  protected, an arrival into the Bin), contact rules, cross-site and
  edge refusal, the internal endpoint and the CLI's refusal for an arrival
  turn.
- `tests/test_webapp_chat_rules.py`: the component.
