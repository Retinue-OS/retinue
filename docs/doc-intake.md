# Document intake — portal notices and mailed bills from the sorting pass

*Design for `scripts/doc_intake.py` (decisions, IBAN check, store),
`scripts/doc-intake.py` (the user's chip) and the gateway's `_intake_*` glue.
The sorting pass it hangs off is [chat-triage.md](chat-triage.md); the notice
board is [notices.md](notices.md).*

## Problem

Two kinds of mail recur from senders who have no contact and no instruction:
the **portal notice** ("a new document is in your e-banking") and the mail
that **carries an invoice or a receipt**. Before this, each sender needed a
contact with its own instruction, and the instruction bought a full-tool
model turn per mail. That does not scale, and a per-sender turn for anyone
would run a tool-holding session on a stranger's words.

## How it works

The sorting pass (tool-less, frontier tier) marks a chat, beside its bucket,
with `doc`:

- `notice`, with `{source, account, line}`: a document waits elsewhere, and
  the mail carries none;
- `bill`: the mail carries an invoice or a receipt as an attachment.

The mark says what the mail is. What follows is fixed, in the gateway, with
no model (`_intake_on_doc`, called by `TriageRunner` through `on_doc`):

| Mark | Sender | What happens | Bucket |
|---|---|---|---|
| `notice` | anyone | one line on the notice board (`notices.add`, `ref` = chat id and message count) | proposed for the Bin |
| `bill` | a contact with `kb:fileDocuments` (approved) | the document attachments go to the letterbox as `mail-<date>-<sender>-<name>`; the IBANs they name are learned | proposed for the Shelf, note "Filed to the letterbox: …" |
| `bill` | approved, but a document names an IBAN their filed documents never did | nothing filed; Ara's note in the companion: check the IBAN, *File this one* / *Ignore* | Needs you |
| `bill` | anyone else | nothing filed; Ara's note: *File this one* / *File this one and future ones* / *Ignore* | Needs you |
| `bill` | no gate sender (the mail's `From` could not be vouched for) | as anyone else's, but no *future ones* chip | Needs you |

- **Only mail.** A messenger chat's mark is ignored.
- **The sender is the gate sender** (`kb:gateSender`, [mail-chats.md](mail-chats.md),
  "Who the sender is"), never the shown `From`: only a sender the mailbox
  provider's DMARC check stood behind can be approved.
- **Once per message.** The intake claims each chat's message count
  (`doc-intake.json`); *Sort again* and feedback get the first decision back
  and file nothing twice.
- **Nothing rings.** A notice filed here never opens a thread: an urgent
  notice needs a frontier session quoting a deadline and a consequence
  (notices.md). A waiting bill is *Needs you*, at the chat's own importance.
- **Which attachments.** PDF, JPEG, PNG, TIFF, HEIC and XML, at most ten of
  20 MB each (`doc_intake.is_document`); a logo or an `.ics` is not filed.
- **No follow-up turn.** The companion note is written by the gateway with
  its chips; a chat the intake left waiting gets no triage follow-up.
- A failure anywhere (the gateway does not serve the attachment, the notice
  board cannot be written) leaves the sorting's own entry: the user sees the
  chat as sorted, nothing is filed.

## The chips

The note carries, for the session that answers the tap, the exact command as
agent-only context. The tap is a user turn, and the gateway takes
`POST /internal/chats/<id>/intake` (`doc-intake.py`) **only with that turn's
proof** (`X-User-Turn`) and no arrival turn's token — never from a scheduled
job, an arrival turn or a triage follow-up:

    doc-intake.py --chat <id> file                       # this one
    doc-intake.py --chat <id> file --approve [--chamber C]   # and future ones
    doc-intake.py --chat <id> ignore

`--approve` sets `kb:fileDocuments` on the sender's contact
(`contacts.py update <id> --file-documents`), creating one in `--chamber`
where the address has none. It is refused for a mail without a gate sender
and for the IBAN case: a new IBAN is approved by filing that one document,
and the IBAN is then learned. `--no-file-documents` takes the approval back.

## The IBAN check

A forged invoice from a known sender changes the account. The gateway reads
each filed document's text with `pdftotext` (a parser; an image has no text,
so it is never checked), takes the IBANs it names by country length and
mod-97 sum, and keeps per sender the IBANs their filed documents named. A
new document is held when it names an IBAN not on that list. A sender's first
document teaches the list; a document naming none is not held.

## Safety

- The sorting pass stays tool-less: a crafted mail can at worst mark itself
  wrongly. Marked `notice`, it writes one line on the board. Marked `bill`
  from a stranger, it asks the user.
- Filing puts a file in the letterbox, the same place the user's own drops
  go; the Archivist files it by its chamber's rules. A `mail-` file is read
  only through the Archivist's read-only reader, whatever its length
  (`.claude/agents/archivist.md`): the Archivist, which can run commands and
  write files, never opens a mailed document itself, so a document that
  tries to instruct its reader reaches one with nothing to act with. This is
  a rule the Archivist follows, not a sandbox: a file a chamber declares by
  type (`accepts`) is filed by the watcher and read by no model at all.
- Nothing pays anything. A booked invoice is an open bill the user pays
  themselves.

## Configuration

| Variable | Default | |
|---|---|---|
| `DOC_INTAKE` | `1` | `0` leaves the sorting's marks unacted on |

State: `<CHAT_STATE_DIR>/doc-intake.json` — per chat the message count worked
and the decision, per sender the IBANs learned.

## Tests

`tests/test_doc_intake.py` (IBANs, the check, names, the note, the store, the
answer's mark, the runner's hook), `tests/test_doc_intake_gateway.py` (notice
once, a stranger's bill waits, the endpoint's user-turn gate, approval and a
new contact, direct filing, a new IBAN held, switched off).
