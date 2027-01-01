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

The mark says what the chat is. What follows is fixed, in the gateway, with
no model (`_intake_on_doc`, called by `TriageRunner` through `on_doc`). A
`bill` mark is worked **per mail**: every inbound mail of the chat that
carries attachments (the newest five) is claimed by its Message-ID and
worked once, on its own — a second mail in the chat is never taken for the
first, and no mail is worked twice. A mail whose attachments a mail
gateway could not be asked for (unreachable, an error answer) is marked
`failed` and the chat left **unsorted**, so the next sorting (the sweep,
*Sort again*) works it again; a claim a stopped gateway left `working` for
ten minutes is taken again too. An attachment that will **never** come —
empty, over 20 MB, or answered 404 by every gateway — is not retried: the
mail waits (`unfetchable`), nothing of it is filed, and Ara's note tells the
user, with *Ignore* as the only chip.

| Mark | The mail | What happens | Bucket |
|---|---|---|---|
| `notice` | any | one line on the notice board (`ref` = chat id and message count), once per message count | proposed for the Bin |
| `bill` | verified, from an approved address, passes the IBAN check | its documents go to the letterbox as `mail-<date>-<domain>-<name>.<kind>`; their IBANs are learned | proposed for the Shelf |
| `bill` | verified, approved, but held by the IBAN check | nothing filed; Ara's note says why: *File this one* / *Ignore* | Needs you |
| `bill` | verified, not approved | nothing filed; *File this one* / *File this one and future ones* / *Ignore* | Needs you |
| `bill` | not verified | nothing filed, even from an approved address; *File this one* / *Ignore* | Needs you |

The chat needs the user while any of its mails waits. Otherwise the
intake speaks for the chat only when the chat's **newest inbound mail** is
one it filed or ignored: a later mail in the thread — a payment reminder, a
question — is the sorting's to judge, and an old filed bill never turns it
into "Filed to the letterbox". The sorting's own bucket and note are kept with
the intake's entry (`intake.sorted`): when a tap decides the last waiting
mail and the newest mail is such a later one, the chat gets them back and
leaves *Needs you* at once.

### Verified: the provider's DMARC pass

Every header of a mail is its sender's to write, the `From` included. What a
sender cannot write is the header the user's own mailbox provider **prepends**
on receipt: `Authentication-Results`, which states whether the `From` domain
passed DMARC. The mail gateway (`_gate_verified`) believes exactly that:

- the **topmost** `Authentication-Results` header (a forged one the mail
  brought sits below the provider's);
- carrying one of `MAIL_AUTHSERV_ID` (the provider's authserv-id, e.g.
  `mx.zohomail.eu`) — a header with another id on top is not the provider's;
- with exactly one `dmarc=` result, `pass`, for a `header.from` equal to the
  gate sender's domain. The header is tokenised as RFC 8601 reads it, not
  matched by pattern: comments (nested ones too, such as an ARC summary) and
  quoted strings say nothing, whatever text they hold, and `header.from`
  must be a bare token. A header that does not tokenise (an unclosed quote
  or comment) verifies nothing.

Then the record carries `kb:gateVerified "true"`. Anything else — no header,
a `fail`, `none` (a domain that publishes no DMARC policy), another domain, a
header block cut at its bound, an unreadable mail — is not verified. With
`MAIL_AUTHSERV_ID` unset, no mail is; intake then never files on its own.

A domain whose DMARC record is `p=none` still passes when the mail aligns:
DMARC *pass* means SPF or DKIM authenticated the `From` domain, whatever the
policy says to do with failures. A spoof of that domain fails and is not
verified.

### Approved: one exact address, in the gateway's state

Approval lives in `doc-intake.json`, keyed by the **exact** gate sender
address — not on a contact. So a contact matched by a domain (`--add-domain`)
never approves its domain's other addresses, and `contacts.py` cannot
approve anyone: the gateway's only way in is the *future ones* chip (below).
A contact's name is still shown in the note where the exact address is
filed.

### The IBAN check

A forged invoice from a real sender (a hacked mailbox) changes the account.
It only matters where a document asks for a payment, so:

- **No IBAN** in a document's text: nothing to redirect — a receipt, a card
  payment, a paid invoice. Not held.
- **IBANs present:** every one is found and checked against the IBANs this
  address's filed documents named. **Any** new one holds the mail — a
  sender's very first IBAN included: an address approved on a plain receipt
  does not get its first IBAN through unseen. Filing it (the chip) teaches
  it. A new sender's note names the IBANs its document carries, and says
  that filing it accepts them: *File this one and future ones* approves the
  address **and** its IBANs, so the user sees the account before the tap.
- **No text to check:** a mail of images alone (a photographed receipt), or a PDF whose text layer is thinner than
  40 letters and digits a page (a scan, a photo) — held (`scan`). A PDF
  `pdftotext` cannot read — held (`uncheckable`). An approved sender
  normally sends PDFs with text, so this is rare.

The reader (`doc_intake.ibans_in`) NFKC-folds the text (fullwidth digits),
maps Cyrillic and Greek capitals that print like Latin ones, and drops every
character that is not a Latin letter or digit — so no kind of space
(no-break, thin, zero-width), dash, dot or line break between the groups
hides an IBAN. A candidate starts where a registered country code and two
digits follow a separator, the letters `IBAN`, or the end of an IBAN just
read (so one printed straight after another is found); it is cut to its
country's length (ISO 13616 registry) and must pass the mod-97 sum. A chance
hit (one candidate in 97 passes by luck) only ever holds a document — the
safe side. A candidate is tried at **every** position of that stream, not
only after a separator, so nothing glued in front of an IBAN — a word
("KontoCH93…"), an invisible letter in a PDF's text layer, another IBAN —
hides it; the price is more chance hits, and each only holds a document.

An **e-invoice XML** is read as a reader of it sees it
(`doc_intake.xml_text`, by hand, with no XML library and so no entity
expansion or fetch): comments and processing instructions dropped, CDATA
kept, character references decoded, attribute values read, every tag a
separator. Comments, processing instructions and CDATA are matched in one
left-to-right pass, as a parser meets them, so a `<!--` that is text inside
CDATA opens no comment that could swallow the IBAN after it. An XML that declares entities of its own is not read — held
(`uncheckable`).

**Known limits.** The check reads text only. An IBAN in a QR-bill's code,
or one **drawn** in a PDF (a picture of the text, or text in a font whose
glyphs do not map to the letters shown), is not seen: a forged invoice that
prints its IBAN that way, beside enough real text not to look like a scan,
from an approved sender's hacked mailbox with a DMARC pass, is filed. Swiss
QR-bills print the IBAN as text beside the code. Filing pays nothing: the
user still sees the IBAN when paying.

### Which attachments

An attachment is fetched when the mail calls it a PDF, an image or XML (so a
logo GIF or an `.ics` costs nothing), at most ten of 20 MB a mail. What it
*is* is decided by its **bytes** (`doc_intake.sniff`): PDF, JPEG, PNG, TIFF,
HEIC or XML — anything else is not filed, whatever it was called. A mail's
images count as its documents only where it carries no PDF or XML
(`doc_intake.documents_of`): a logo or signature picture beside an invoice
PDF is neither filed nor taken for a scan. A filed
document gets the extension of the kind it is, never the sender's, so no
`.csv`, `.html` or `.json` from a mail reaches the letterbox — nor a name a
chamber's `accepts` glob would route to a watcher with no model.

## The chips

Ara's note is written by the gateway (no model turn), in the chat's
companion. Every attachment name and address in it is reduced to letters,
digits, spaces, dots, dashes and underscores (`shown_name`) and set in a
code span, so a mail cannot put a chip or a link into it.

Each chip's prefill names its action and the mail (`chip_text`: e.g.
"File this document (ref 3fa91c07b2d4)." — twelve hex digits of the
Message-ID's hash). The tap sends that text as the user's
message, which starts a user turn; the note's agent-only context gives that
turn the command:

    doc-intake.py --chat <id> --mail <Message-ID> file
    doc-intake.py --chat <id> --mail <Message-ID> approve
    doc-intake.py --chat <id> --mail <Message-ID> ignore

`POST /internal/chats/<id>/intake` takes it only when **all** hold:

- the turn's proof (`X-User-Turn`) is valid, and no arrival turn's token is
  sent — never a scheduled job, an arrival turn or a triage follow-up;
- the turn runs in **this chat's companion** (the proof carries its thread);
- the user's message the turn answers is **exactly** the chip text for this
  mail and this action — so a message that quotes a mail, another mail's
  chip, or the *file* chip used to *approve*, does nothing;
- the mail waits, and the action is one its note offered (*approve* only for
  a verified, not yet approved sender).

The state moves atomically (`waiting` → `filing`), so a second tap files
nothing twice. Filing writes every document hidden first and renames them
into place only when all are written; a failure on the way removes what it
wrote and puts the mail back to `waiting`, so the tap can be repeated. `approve` files the documents and approves the address;
filing teaches the documents' IBANs.

## Safety

- The sorting pass stays tool-less: a crafted mail can at worst mark itself
  wrongly. Marked `notice`, it writes one line on the board. Marked `bill`,
  it asks the user — unless it is verified from an approved address and
  passes the IBAN check, in which case it is that sender's document anyway.
- **What it defends against: the mail's sender.** Everything a mail
  carries — its headers, its name, its text, its attachments — is someone
  else's to write, and the checks above are built against that. They are
  **not** a boundary against code already running in this container. The
  record's `kb:gateVerified` lives in the mail store, which the `retinue`
  service mounts read-write; approvals and learned IBANs live in
  `doc-intake.json` in its chat state. A session there could write either —
  but it could as well drop a file into the letterbox directly, which needs
  no marker at all. So the markers are trusted as the mail gateway and the
  chip wrote them; moving them out of the container's reach would not make
  the letterbox any safer.
- Filing puts a file in the letterbox, the same place the user's own drops
  go. A `mail-` file is read only through the Archivist's read-only reader,
  whatever its length (`.claude/agents/archivist.md`). This is a rule the
  Archivist follows, not a sandbox.
- **Nothing rings.** A notice filed here never opens a thread (notices.md).
  A waiting bill is *Needs you*, at the chat's own importance.
- Nothing pays anything. A booked invoice is an open bill the user pays
  themselves.
- A failure anywhere (the gateway does not serve an attachment, the notice
  board cannot be written) files nothing, and leaves the chat to be worked
  again by the next sorting.

## Configuration

| Variable | Where | Default | |
|---|---|---|---|
| `DOC_INTAKE` | retinue | `1` | `0` leaves the sorting's marks unacted on |
| `MAIL_AUTHSERV_ID` | mail-gateway | *(unset)* | the provider's authserv-id ([messaging.md](messaging.md)); unset, nothing is verified |

State: `<CHAT_STATE_DIR>/doc-intake.json` — per mail its state, reason and
files; per chat its mails; per address the approval and the IBANs learned.
An approval is taken back by deleting the address's `approved` there (no CLI
yet).

## Tests

`tests/test_doc_intake.py` (IBANs and hostile spellings, glued ones
included; e-invoice XML; which attachments are documents; the check,
sniffing, names, the note's chips, IBANs and escaping; the store and its
re-claims; the answer's mark; the runner's hook and its retry; the Archivist
rule); `tests/test_doc_intake_gateway.py` (the real mail reader
`_intake_scan` over the mirrored store; the proof `_conv_worker` itself mints
— thread and the user's exact message, none for an agent's "user" message;
then, with the mail source and fetch stubbed, real PDFs through real
`pdftotext`: notice once; stranger waits, its IBAN shown; the endpoint's
binding to proof, thread and chip text; a second tap; direct filing; a
receipt with no IBAN; new, hidden, glued IBANs held; scans held; a logo
beside a PDF; XML IBANs; non-documents by their bytes; unverified never
filed; markup in a name; each mail once; the gateway down, then retried;
filing failing after the tap; an old filed bill not hiding a later mail;
switched off); `tests/test_mail_gateway_gate.py` (`test_gate_verified_*`:
the DMARC reading, quoted strings and nested comments included).
