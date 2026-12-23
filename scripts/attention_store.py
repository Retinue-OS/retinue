"""What the attention model keeps, and how the gateway's documents become its
items.

The policy (scripts/attention.py) decides over plain items; this module is
the plumbing around it that the web-gateway and the boot emitter share:

- **The two small documents** under ``ATTENTION_DIR`` — ``focus.json`` (modes,
  the week of day plans, holidays, digest times, the manual override) and ``profile.json``
  (importance and sphere priors per sender or kind, lead times per kind,
  permits per mode, expiry per sender, the learned log) — plus ``projects.json``, the delivery
  state of projects, which have no document of their own in the gateway (their
  properties live in chamber frontmatter; only what the model does with them
  is kept here). Single-writer, one lock, atomic writes: the chat-state
  precedent.
- **The clock.** Modes are a schedule over the local day, so the model needs
  a zone: ``ATTENTION_TZ``, else ``RETINUE_DISPLAY_TZ``, else ``TZ``, else
  the container's local zone.
- **The adapters** from a thread, a chat and a project row to a policy item,
  each carrying the display fields the home screen renders beside the three
  attention fields, and the way back (``block_for``) to the ``attention``
  block that is stored on the document.
- **The life-store emit**: the four properties of every open item as
  N-Triples under ``chambers/_generated/attention/``, sorted, blank-node-free
  and write-if-changed (the discover-agents discipline), so the question
  "what wants attention, at which level" is one SELECT.

Stdlib only.
"""
from __future__ import annotations

import os
import re
import threading
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import attention as policy

# Where a sender's sphere comes from when nothing has said: people who write
# to the user on a messenger are friends until the profile, a triage turn or a
# correction says otherwise. Threads and projects default to admin
# (item_from_doc).
DEFAULT_CHAT_SPHERE = "friends"
# …except a sender nothing vouches for: not a VIP (docs/triage-delivery-
# gate.md), no contact card, no sphere the user taught the profile. A stranger
# who has the user's number is not a friend and not a customer; nobody has
# said which, and guessing "friends" would let anyone who learns the number
# ring during Social. So an unnamed sender gets a sphere of
# their own that no mode admits by default: the message is *screened* — listed
# and carried by the next digest, never rung — until the user files a contact
# card and says which sphere they belong to. Hey's Screener, in one word.
UNKNOWN_SPHERE = "unknown"
# What a message is worth before anyone has judged it. A person writing to
# the user directly is *active* (importance 4 — 3.5 is the row's edge): held
# for the next digest in every default mode, pushed at once where the sender
# holds a permit, so a human's message is never merely listed. A group is
# chatter (importance 1, passive) until the triage says otherwise — the
# fourteen messages about the street party are listed, never rung.
DEFAULT_DIRECT_IMPORTANCE = 4.0
DEFAULT_GROUP_IMPORTANCE = 1.0
# …and a channel can have a default of its own, whatever the chat's shape.
# E-mail is the one that does: **a mail pushes nothing by default; a contact
# can say otherwise** (docs/mail-chats.md, "The gate"). A mailbox is mostly
# mail nobody asked for, written by senders who lose nothing by writing, so
# "someone took the trouble" — the reason a direct message is active — does
# not hold for it. An unjudged mail is therefore worth what group chatter is:
# passive, listed, never pushed and in no digest, one-to-one or not. What
# raises it is what raises anything: the person's importance prior, a VIP
# flag, a judgement of the message.
MAIL_CHANNEL = "email"
CHANNEL_DEFAULT_IMPORTANCE = {MAIL_CHANNEL: DEFAULT_GROUP_IMPORTANCE}
# The same reasoning holds for the sphere. "Someone who writes to the user is
# a friend" is a fair guess for a messenger, where writing takes the user's
# number; it is no guess at all for a mailbox. An address the address book
# knows — a contact filed for a sender of receipts, a whole domain filed for
# an organisation — says *who* writes, not *where they belong*: a contact
# without a sphere is a bank, a shop or a mailing list as often as a friend,
# and reading it as `friends` would let it through during Social. So a mail
# whose sender's sphere nobody has said lands in UNKNOWN_SPHERE, which no
# mode admits by default, until the contact card or a correction names one.
CHANNEL_DEFAULT_SPHERE = {MAIL_CHANNEL: UNKNOWN_SPHERE}
# A mail the gate took for nobody's — no From it could read, or more than one
# (docs/mail-chats.md, "The gate") — is about nobody: the gateway puts this
# peer on its row, and it has no card, no prior, no permit and a stranger's
# sphere, whoever the thread was with until then. Its item is filed under
# MAIL_UNKNOWN_SENDER.
MAIL_UNKNOWN_SENDER = "Unknown sender"
MAIL_NOBODY = {"address": "", "name": "", "contact": None, "nobody": True}


def _mail_nobody(peer) -> bool:
    return isinstance(peer, dict) and peer.get("nobody") is True

# The sphere vocabulary the sheet offers. A deployment can extend it in
# focus.json (``spheres``); the modes' ``admits`` lists use the same words.
DEFAULT_SPHERES = ["customers", "admin", "health", "friends", "family", "system", UNKNOWN_SPHERE]


def zone():
    """The zone the schedule is read in (see the module docstring).

    The containers run on UTC and the retinue service takes no env_file, so a
    deployment that sets nothing here would switch modes and send digests on
    UTC. RETINUE_DISPLAY_TZ — the zone the owner lives in, which the compose
    file already passes for the approval pages — is therefore the fallback
    before TZ; ATTENTION_TZ is only for a schedule that keeps another zone."""
    name = (os.environ.get("ATTENTION_TZ") or os.environ.get("RETINUE_DISPLAY_TZ")
            or os.environ.get("TZ") or "").strip()
    if name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - an unknown name falls back to local time
            pass
    return datetime.now().astimezone().tzinfo or timezone.utc


class AttentionStore:
    """focus.json, profile.json and projects.json under one directory."""

    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self.lock = threading.RLock()
        self.tz = zone()

    def now(self) -> datetime:
        return datetime.now(self.tz)

    # -- the documents --------------------------------------------------------

    def focus(self) -> dict:
        with self.lock:
            # A document from before the week is read as one (upgrade_focus)
            # before the shipped defaults fill in what it does not say.
            stored = policy.upgrade_focus(policy.load_json(self.dir / "focus.json", {}))
            focus = policy.default_focus()
            focus.update(stored)
            # Every mode the document names exists, whatever wrote it — or
            # every reading of the mode would fail on the missing one.
            policy.heal_focus(focus)
            focus.setdefault("spheres", list(DEFAULT_SPHERES))
            if UNKNOWN_SPHERE not in focus["spheres"]:
                # Structural, not a matter of taste: the model itself puts a
                # sender nobody has named into this sphere, so a document
                # written before it existed (or a deployment that pruned the
                # vocabulary) still has to be able to name it in a rule.
                focus["spheres"].append(UNKNOWN_SPHERE)
            # The nesting names only spheres the vocabulary holds.
            policy.heal_within(focus)
            for mid, mode in focus["modes"].items():
                # A document from before the flag: the shipped default for
                # the mode of that name, off for one the deployment named.
                mode.setdefault("only_admitted", bool(policy.DEFAULT_MODES.get(mid, {}).get("only_admitted")))
                mode.setdefault("admit_tags", [])
            return focus

    def save_focus(self, focus: dict) -> None:
        with self.lock:
            policy.save_json(self.dir / "focus.json", focus)

    def profile(self) -> dict:
        with self.lock:
            profile = policy.load_json(self.dir / "profile.json", policy.default_profile())
            profile.setdefault("spheres", {})
            profile.setdefault("tags", {})
            profile.setdefault("priors", {})
            profile.setdefault("permits", {})
            profile.setdefault("expiry", {})
            profile.setdefault("learned", [])
            return profile

    def save_profile(self, profile: dict) -> None:
        with self.lock:
            # The learned log is a diary, not an archive: keep the last 200.
            profile["learned"] = (profile.get("learned") or [])[-200:]
            policy.save_json(self.dir / "profile.json", profile)

    def projects(self) -> dict:
        """Delivery state per project URI (an ``attention`` block each)."""
        with self.lock:
            return policy.load_json(self.dir / "projects.json", {})

    def save_project(self, uri: str, block: dict | None) -> None:
        with self.lock:
            states = self.projects()
            if block is None:
                states.pop(uri, None)
            else:
                states[uri] = block
            policy.save_json(self.dir / "projects.json", states)

    def digest_marks(self) -> dict:
        """When the last digest went out (``sent``) and the latest one the
        user marked Done on any device (``seen``), as datetimes or None —
        so every open dashboard shows the digest until one of them saw it."""
        with self.lock:
            marks = policy.load_json(self.dir / "digest.json", {})
            out = {}
            for key in ("sent", "seen"):
                try:
                    out[key] = policy.parse_dt(marks.get(key))
                except (TypeError, ValueError):
                    out[key] = None
            return out

    def mark_digest(self, key: str, at: datetime) -> None:
        """Record a digest as sent or seen; a mark never moves back."""
        with self.lock:
            marks = policy.load_json(self.dir / "digest.json", {})
            try:
                before = policy.parse_dt(marks.get(key))
            except (TypeError, ValueError):
                before = None
            if before is None or at > before:
                marks[key] = at.isoformat()
                policy.save_json(self.dir / "digest.json", marks)

    def last_tick(self) -> datetime | None:
        """The last minute the gateway's tick acted on, as it left it — so a
        restart can make up a digest or a mode change it slept through."""
        with self.lock:
            try:
                return policy.parse_dt(policy.load_json(self.dir / "tick.json", {}).get("minute"))
            except (TypeError, ValueError):
                return None

    def save_last_tick(self, minute: datetime) -> None:
        with self.lock:
            policy.save_json(self.dir / "tick.json", {"minute": minute.isoformat()})


# -- adapters ---------------------------------------------------------------------

def _first_message(conv: dict) -> dict:
    msgs = conv.get("messages") or []
    return msgs[0] if msgs else {}


def _last_message(conv: dict) -> dict:
    msgs = conv.get("messages") or []
    return msgs[-1] if msgs else {}


# A thread's reply chips belong to the thread; a one-line preview — the row,
# the push, the digest line — shows the words ([[chip: Send it]] · [[chip: …]]).
_CHIP_RE = re.compile(r"\[\[chip:[^\]]*\]\]\s*(?:·\s*)?")
# A call directive ([[call: <number> | <name> | no-voice-cancel]],
# webapp/components/markdown.js) shows as its name, or as the number when it
# has none, which is how the thread labels its tap-to-dial link. The flag
# written in the name's place, with no name, is the flag there, not a name.
CALL_MARKUP_RE = re.compile(r"\[\[call:\s*([^|\]]*?)\s*(?:\|\s*([^|\]]*?)\s*)?(?:\|[^\]]*)?\]\]", re.I)
_CALL_FLAG = "no-voice-cancel"


def markup_words(text) -> str:
    """A message's words without the dashboard's own markup: chips dropped,
    a call as its name (or number). Shared with the gateway's push, so the
    row, the digest line and the notification read alike."""
    def label(m):
        name = m.group(2)
        return name if name and name.lower() != _CALL_FLAG else m.group(1)
    return CALL_MARKUP_RE.sub(label, _CHIP_RE.sub("", str(text or "")))


def _one_line(text: str, limit: int = 160) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


def thread_wants_attention(conv: dict) -> bool:
    """Whether a thread is an item at all.

    A thread an agent opened is a request for a decision: it stays an item
    until the user marks it done or archives it. A thread the user opened is
    theirs; it appears only while Ara's reply lies unread. Edit, companion and
    cowork threads never appear — they belong to a project page, a chat, or
    the audit trail."""
    if conv.get("archived") or (conv.get("kind") or "chat") != "chat":
        return False
    block = conv.get("attention") or {}
    if block.get("state") == "done":
        return False
    if conv.get("initiator") == "agent":
        return True
    return bool(conv.get("unread"))


def own_project_thread(conv: dict) -> bool:
    """A thread the user opened about a project, not settled: archived and
    marked-done threads drop out as any thread does. The home keeps it on
    the list for as long as its project is listed (fold_projects), read or
    not, so a conversation about running work does not vanish once Ara's
    reply has been read. Only the gateway's list asks (its items carry
    ``listed_for_project``); what acts on its own — pushes, digests, the
    life-store emit — keeps to thread_wants_attention."""
    if conv.get("archived") or (conv.get("kind") or "chat") != "chat":
        return False
    if conv.get("initiator") == "agent" or not conv.get("project"):
        return False
    return (conv.get("attention") or {}).get("state", "open") != "done"


def sphere_declared(block: dict) -> bool:
    """Whether a sphere was declared for the thread itself (``--sphere``),
    as against inherited from its project or left to the default. The block
    says so (``sphere_declared``, written by _attention_spec_to_block and
    kept by block_for) — the main sphere's own provenance, which a later
    tags-only declaration (``sphere_from`` "message" again, the sphere
    kept) must not be mistaken for. A block from before the flag is read as
    it used to be: a judged sphere ("message" with one) was declared."""
    if "sphere_declared" in block and block["sphere_declared"] is not None:
        return bool(block["sphere_declared"])
    # Before the flag: a judged sphere ("message" with one) was declared, and
    # a corrected one ("you") stands — a tags-only correction from then
    # cannot be told apart, so it stands too, until the sphere is corrected.
    return block.get("sphere_from") in ("message", "you") and bool(block.get("sphere"))


def sphere_inherits(block: dict) -> bool:
    """Whether a thread's main sphere is open to its project's: nothing
    declared for it (tags alone included), or inherited before. A declared
    sphere and the user's correction of the main sphere set the flag
    (sphere_declared; policy.correct) and stand; a correction of the tags
    alone does not. Reads a block or an item alike."""
    return not sphere_declared(block)


def thread_item(conv: dict, profile: dict, projects: dict | None = None) -> dict:
    """A conversation thread as a policy item, display fields included.

    ``projects`` maps a project URI to ``{"sphere", "tags"}`` as the home
    has the project — its frontmatter, the defaults, the user's corrections
    (the gateway's _project_spheres). A thread started on a project — from
    its page, or by an agent with ``--project`` — is about that work, so
    its main sphere is the project's unless a sphere was declared for the
    thread itself (``--sphere``, sphere_declared) or corrected by the user
    ("you"); the item then says ``sphere_from`` "project". Tags declared
    alone (``--tag`` without ``--sphere``) sit beside the project's main
    sphere, with the project's tags, as a chat's judged tags sit beside its
    sender's sphere (chat_item). The block keeps both: ``tags`` as they
    stand (declared and inherited, what a re-evaluation or a read with the
    store down works with) and ``declared_tags``, the thread's own alone,
    complete even where one names the project's sphere (block_for), so the
    next read tells them apart and follows the project when it moves. A
    thread's own frontmatter-less sphere would otherwise be the default,
    ``admin``, and a Focused scope on the project's sphere would hide it.
    Without ``projects`` (the emit, a caller without the store) the thread
    keeps what its block says."""
    first = _first_message(conv)
    block = dict(conv.get("attention") or {})
    project = conv.get("project") or None
    if project:
        # Pin the main sphere's provenance, so a tags-only declaration later
        # cannot pass for a declared sphere (sphere_declared).
        block["sphere_declared"] = sphere_declared(block)
    if project and projects and sphere_inherits(block):
        inherited = projects.get(project)
        if inherited and inherited.get("sphere"):
            sphere = inherited["sphere"]
            # The thread's own tags: kept apart since the last inheritance,
            # else whatever the block has is what was declared.
            own = block["declared_tags"] if isinstance(block.get("declared_tags"), list) else block.get("tags")
            declared_tags = list(dict.fromkeys(own or []))
            tags = list(dict.fromkeys([*declared_tags, *(inherited.get("tags") or [])]))
            block = dict(block, sphere=sphere, tags=[t for t in tags if t != sphere],
                         sphere_from="project", declared_tags=declared_tags)
    agent = first.get("agent") or ("Ara" if first.get("role") == "assistant" else None)
    if conv.get("initiator") == "agent":
        agent = agent or "Retinue"
        preview_msg = first
    else:
        preview_msg = _last_message(conv)
    doc = {"id": f"thread:{conv['id']}", "title": conv.get("title") or "Conversation",
           "attention": block, "archived": bool(conv.get("archived"))}
    item = policy.item_from_doc(doc, "thread", profile)
    if conv.get("initiator") != "agent":
        # Ara's reply to the user's own question is never an interruption to
        # rule on; it is listed while unread and pushed the way it always was.
        item["released"] = True
        item["importance_from"] = block.get("importance_from") or "your thread"
    item.update({
        "source_id": conv["id"],
        # The user's own thread stays visible in every mode (sections' fold).
        "own": conv.get("initiator") != "agent",
        # The project the thread is about, if any: the list shows the thread
        # in the project's place (fold_projects), the row links to both.
        "project": project,
        "project_title": conv.get("project_title") if project else None,
        "project_href": ("/project.html?" + urllib.parse.urlencode({"id": project})) if project else None,
        "preview": _one_line(markup_words(preview_msg.get("text"))
                             or ("Sent you a file" if preview_msg.get("attachments") else "")),
        "agent": agent,
        "unread": bool(conv.get("unread")),
        "pending": bool(conv.get("pending")),
        "count": 1,
        "href": f"/#conversation-{conv['id']}",
        "channel": None,
    })
    return item


def chat_wants_attention(chat: dict, state: dict) -> bool:
    """A chat is an item while its attention state is open — set when an
    inbound message arrives and cleared by a reply or *Mark handled* — or,
    for a chat from before the model existed, while it holds unread
    messages.

    A mail thread has one rule, block or no block: it is an item **while it
    holds unread mail the user has not settled**. Not every mail is judged
    on arrival — one of a held group is not, nor is history the mirror is
    catching up on, nor an instructed sender's while its turn works — so
    the block is not what opens the item — the unread mail is — and a
    block that happens to exist must not change the answer: one the sweep
    wrote for a listed thread, one a reply from a mail client settled on a
    thread that never had any. So:

    - unread mail lists the thread, with or without a block;
    - what the user did settles it: a reply or *Mark as read* (nothing is
      unread any more), an archive, *Mark handled* (the block says done);
    - a mail that is gone from the mailbox is not unread, so a thread whose
      unread mail was deleted in a client leaves the list by itself;
    - the next mail brings a settled thread back: the attention model opens
      the block for a mail it judges, and the gateway reopens it for every
      other counted arrival (its _attention_relist_chat);
    - and a thread somebody put on the list stays until the user settles it,
      read or not: one they put back by hand (``pulled``), and one an agent
      declared attention on and left open (``declared``, set by the
      gateway's /internal/attention/set — importance, a deadline, an actor,
      or just open). Such a block does not "happen to exist": it is
      somebody's word about the thread, whatever is unread in it, and a
      deadline nobody lists is a deadline nobody is reminded of."""
    if chat.get("archived"):
        return False
    block = (state or {}).get("attention") or {}
    unread = int(chat.get("unread") or 0) > 0
    if chat.get("channel") == MAIL_CHANNEL:
        if block.get("state", "open") != "open":
            return False
        return unread or bool(block.get("pulled")) or bool(block.get("declared"))
    if block:
        return block.get("state", "open") == "open"
    return unread


def chat_card(chat: dict, state: dict | None) -> dict:
    """The contact card that speaks for a chat — ``{}`` where none does.

    A chat's card is its state's (``contact``): the user's word, or the
    address book's, about who the chat is with. A messenger chat is with one
    peer for good, so its card always applies. A mail thread's people change
    with every mail, and its card was filed for **one address** — the peer
    the thread had while it was one-to-one. It speaks for the thread only
    while that is still who the thread is with:

    - not for a group. A thread a third address has joined is no longer
      "with" the person on the card, and the newcomer — who needs nothing
      but a ``Message-ID`` to cite — must not be read as them: no sphere,
      no tags, no name of theirs;
    - not where the address book gives the thread's peer to someone else, or
      to nobody (a row that carries the resolved peer says so with its
      ``contact``): the card's person is then not the one writing.

    The card stays in the document either way; a thread that is one-to-one
    with its person again is theirs again."""
    card = (state or {}).get("contact") or {}
    if not card or chat.get("channel") != MAIL_CHANNEL:
        return card
    if chat.get("group"):
        return {}
    peer = chat.get("peer")
    if _mail_nobody(peer):
        return {}
    if (card.get("person") and isinstance(peer, dict) and "contact" in peer
            and peer["contact"] != card["person"]):
        return {}
    return card


def chat_is_unknown(state: dict, chat: dict | None = None) -> bool:
    """Is this chat's peer a stranger? — nothing on the rail vouched for the
    last arrival's sender (they are not a VIP; see the web-gateway's
    _rail_unknown_sender) and no contact card has since named them. A sphere
    the user taught the profile for them still wins in `chat_item`.

    With the chat's row (``chat``) the card is the one that speaks for the
    chat (:func:`chat_card`): a card that no longer applies names nobody.
    A mail thread's peer the address book places — the holder of the
    address, or the person whose domain covers it (:func:`mail_peer_person`)
    — is no stranger either, card or not: a domain is filed on nobody's
    chat, and a group thread keeps no card at all. A mail from nobody
    (:data:`MAIL_NOBODY`) is a stranger's, whatever the rail said."""
    state = state or {}
    if chat is not None and chat.get("channel") == MAIL_CHANNEL and _mail_nobody(chat.get("peer")):
        return True
    card = state.get("contact") if chat is None else chat_card(chat, state)
    if (chat is not None and chat.get("channel") == MAIL_CHANNEL
            and mail_peer_person(chat.get("peer"))):
        return False
    return bool(state.get("unknown_sender")) and not card


def chat_screened(item: dict) -> bool:
    """Is this chat item screened — nothing vouches for its sender *and*
    nothing has placed them either, so its sphere is still ``unknown``?
    Read off the item's current sphere, so a correction that moves it answers
    at once."""
    return bool(item.get("stranger")) and item.get("sphere") == UNKNOWN_SPHERE


def mail_peer_person(peer) -> str | None:
    """The name of the address-book person a mail thread's resolved peer is
    — None where the book places the address with nobody. The gateway
    resolves a peer (its _mail_party) and says how: ``contact`` with the
    person's name as ``name`` for the holder of the address, else
    ``by_domain`` — ``{contact, name, domain}`` — for the person whose
    e-mail domain covers it (docs/contacts.md, "E-mail domains"). The
    holder comes first, as in every lookup of the address book."""
    if not isinstance(peer, dict):
        return None
    if peer.get("contact") and peer.get("name"):
        return peer["name"]
    covered = peer.get("by_domain")
    if isinstance(covered, dict) and covered.get("contact") and covered.get("name"):
        return covered["name"]
    return None


def chat_sender(chat: dict, state: dict | None) -> str:
    """Who a chat's item is about: the name the profile's priors, spheres and
    permits are keyed on.

    For a messenger chat that is the chat's name — a person or a group —
    since that is how the user thinks of them. A mail thread's name is its
    subject, and a subject is nobody: every thread would be a sender of its
    own and nothing the user taught about a person would ever match. So a
    mail chat's sender is the **person** it is with: the contact the chat is
    linked to, while that card speaks for it (:func:`chat_card` — a
    one-to-one thread with that person, not one a third participant has
    joined), else the person the address book gives its peer's address to
    (the row's ``peer``, which the gateway resolves: the holder of the
    address, else the person whose domain covers it —
    :func:`mail_peer_person`), else that address.

    Never the display name a mail carried for an address nobody holds. That
    name is whatever its sender typed, and anyone can type the name of
    someone the user gave a high prior or a permit; the address they cannot
    choose. The display name is the item's *title* (:func:`chat_item`), where
    it only has to read well. And never the thread's earlier correspondent
    for a mail from nobody (:data:`MAIL_NOBODY`): that one is
    :data:`MAIL_UNKNOWN_SENDER`."""
    if chat.get("channel") != MAIL_CHANNEL:
        return chat.get("name") or chat.get("key") or chat.get("id") or "Chat"
    state = state or {}
    card = chat_card(chat, state)
    if card.get("name"):
        return card["name"]
    for peer in (chat.get("peer"), state.get("peer")):
        if _mail_nobody(peer):
            return MAIL_UNKNOWN_SENDER
        if isinstance(peer, dict) and peer.get("address"):
            return mail_peer_person(peer) or peer["address"]
    # No peer on record yet (a chat the rail has not passed by, its state
    # lost): the channel stands in. Never the subject, which would file the
    # thread's judgements under a name no later mail carries, and never the
    # key, which is a Message-ID.
    return "E-mail"


def chat_item(chat: dict, state: dict, profile: dict) -> dict:
    """A chat (a /chats row plus its state document) as an item.

    The sender (:func:`chat_sender`) is also the key the profile's priors and
    permits use, and the item's title — but for a mail from an address
    nobody in the address book holds, whose key is the address and whose
    title is the name the mail carried, when it carried one.

    An item whose block says it is about **nobody** (``nobody``: the arrival
    that opened it was a mail the gate took for nobody's, and none with a
    sender has come since — the web gateway's _attention_arrive_chat) is
    nobody's however it is rebuilt: the chat's peer on record is whoever
    wrote last with an address, and must not lend that mail their name,
    card, prior or permits — on the home list, in the sweep, in a
    correction (:data:`MAIL_NOBODY`)."""
    block = dict((state or {}).get("attention") or {})
    # Read before the defaults below fill the block in.
    predates_model = not block
    mail = chat.get("channel") == MAIL_CHANNEL
    nobody = mail and block.get("nobody") is True
    if nobody:
        chat = dict(chat, peer=dict(MAIL_NOBODY))
    name = chat_sender(chat, state)
    peer = (chat.get("peer") or (state or {}).get("peer") or {}) if mail else {}
    # The title: for a mail from an address nobody holds, the name the mail
    # carried (else the address). Where somebody's e-mail domain covers the
    # address, that person is named beside it, as the mail's notification
    # does (the web gateway's chat push): the domain's person — an
    # organisation, or a mail provider many people write through — is who
    # the item is filed under, for priors, permits and sphere, but not who
    # wrote, and a list naming every mail through one domain after it says
    # nothing about any of them.
    title = None
    if mail and peer.get("address") and not peer.get("contact"):
        own = peer.get("name") or peer["address"]
        if name == peer["address"]:
            title = own
        elif name == mail_peer_person(peer):
            title = own if own == name else f"{own} ({name})"
    # The card that speaks for the chat: none for a mail thread that is no
    # longer one-to-one with its person (chat_card).
    card = chat_card(chat, state)
    stranger = chat_is_unknown(state, chat)
    priors = profile.get("priors") or {}
    if "importance" not in block:
        if name in priors:
            block["importance"] = priors[name]
            block["importance_from"] = "prior"
        else:
            block["importance"] = CHANNEL_DEFAULT_IMPORTANCE.get(
                chat.get("channel"),
                DEFAULT_GROUP_IMPORTANCE if chat.get("group") else DEFAULT_DIRECT_IMPORTANCE)
            block["importance_from"] = "default"
    # The spheres: a triage judgement of the latest message where there is
    # one (a customer who is also a friend, asking about Saturday's
    # barbecue, is friends for that message), otherwise the sender's own —
    # every sphere they are in, as the profile learned them from the contact
    # card and the corrections, the card itself for one filed before the
    # profile kept further spheres. A stranger keeps the importance of a
    # human writing to a human — someone took the trouble — and loses only
    # the guess about *where they belong*. A mail never gets that guess
    # (CHANNEL_DEFAULT_SPHERE), stranger or not.
    sphere = ((profile.get("spheres") or {}).get(name) or card.get("sphere")
              or (UNKNOWN_SPHERE if stranger
                  else CHANNEL_DEFAULT_SPHERE.get(chat.get("channel"), DEFAULT_CHAT_SPHERE)))
    known = profile.get("tags") or {}
    tags = list(known[name] if name in known else card.get("tags") or [])
    if block.get("sphere_from") == "message":
        # A judged sphere is the message's alone (with the tags judged
        # beside it); judged tags alone sit beside the sender's main sphere.
        if block.get("sphere"):
            sphere = block["sphere"]
        tags = list(block.get("tags") or [])
    judged = dict(block, sphere=sphere, tags=[t for t in dict.fromkeys(tags) if t != sphere])
    doc = {"id": f"chat:{chat['id']}", "title": title or name, "attention": judged, "sphere": sphere,
           "sender": name, "archived": bool(chat.get("archived"))}
    item = policy.item_from_doc(doc, "chat", profile)
    last = chat.get("last") or {}
    if predates_model:
        # No block yet (the chat predates the model): it is on the list, not
        # held — nobody decided to hold it, and hiding it would lose it.
        item["released"] = True
    item.update({
        "source_id": chat["id"],
        "preview": _one_line(last.get("text") or ("Photo" if last.get("kind") == "image" else "")),
        "channel": chat.get("channel"),
        # The chat's current name, not the copy the block was persisted with:
        # naming a number renames its peer, and the profile's priors, permits
        # and sphere are keyed on the name the user sees.
        "sender": name,
        # What the contact card would file: the peer's handle. A mail
        # thread's key is a Message-ID, which reaches nobody — there it is
        # the peer's address.
        "handle": (peer.get("address") or "") if mail else chat.get("key") or "",
        # Screened is where that lands (see chat_screened): a sender the
        # profile or an earlier judgement on this chat already placed is not a
        # stranger, whatever the rail said.
        "stranger": stranger,
        "unknown_sender": chat_screened({"stranger": stranger, "sphere": sphere}),
        "contact": card or None,
        # An agent declared attention on this chat (the gateway's
        # /internal/attention/set): what keeps a mail thread on the list
        # with nothing unread in it (chat_wants_attention). Kept in the
        # block (block_for) while the judgement it belongs to is.
        "declared": bool(block.get("declared")),
        # About nobody (see above): kept in the block (block_for) until an
        # arrival with a sender judges the item afresh.
        "nobody": nobody,
        # How a standing instruction is working, or worked, its newest
        # message (the web gateway's _instructed_note), for the details sheet.
        "instructed": (state or {}).get("instructed") or None,
        "group": bool(chat.get("group")),
        "count": int(chat.get("unread") or 0),
        "unread": int(chat.get("unread") or 0) > 0,
        "muted": bool(chat.get("muted")),
        "draft": chat.get("draft"),
        "href": "/chat.html?" + urllib.parse.urlencode({"id": chat["id"]}),
        "agent": None,
    })
    return item


_FRONTMATTER_LEAD_RE = re.compile(r"^\s*(\d+)\s*([dwm]?)\s*$", re.IGNORECASE)
_FRONTMATTER_LEAD_DAYS = {"": 1, "d": 1, "w": 7, "m": 30}


def frontmatter_lead(text) -> float | None:
    """A project's ``remind_before`` in minutes. The frontmatter speaks the
    grammar of recurring-projects.py — a bare number or ``Nd`` days, ``Nw``
    weeks, ``Nm`` calendar months (thirty days here) — not the agents' one,
    where a bare number and ``m`` are minutes. None when it is not one."""
    m = _FRONTMATTER_LEAD_RE.match(str(text or ""))
    if not m:
        return None
    return float(int(m.group(1)) * _FRONTMATTER_LEAD_DAYS[m.group(2).lower()] * policy.DAY)


def frontmatter_spheres(row: dict) -> dict:
    """A project row's spheres as its frontmatter states them, in the words
    the rules use — ``{"sphere", "tags"}``, ``sphere`` None where it names
    none. What a thread started on the project inherits (thread_item)."""
    said = _frontmatter_said(row)
    return {"sphere": said["sphere"], "tags": list(said["tags"] or [])}


def _frontmatter_said(row: dict) -> dict:
    """What a project's frontmatter says about the four properties, as plain
    comparable values — the snapshot project_item keeps in the block."""
    tags = sorted({t for t in (policy.sphere_id(_humanize_sphere(x)) for x in row.get("tags") or []) if t})
    return {
        "importance": row.get("importance"),
        "sphere": policy.sphere_id(_humanize_sphere(row["sphere"])) if row.get("sphere") else None,
        "tags": tags or None,
        "kind": row.get("kind") or None,
        "deadline": row.get("expected") or row.get("next_due") or None,
        "remind_before": row.get("remind_before") or None,
    }


def _apply_frontmatter(block: dict, key: str, value, now: datetime) -> None:
    """Put one frontmatter value into the block — or, where the author took
    it out, the field back to its default."""
    if key == "importance":
        block.pop("importance", None)
        block.pop("importance_from", None)
        try:
            block["importance"] = max(0.0, min(5.0, float(value)))
            block["importance_from"] = "frontmatter"
        except (TypeError, ValueError):
            pass
    elif key == "sphere":
        if value:
            block["sphere"] = value
        else:
            block.pop("sphere", None)
    elif key == "tags":
        block["tags"] = list(value or [])
    elif key == "kind":
        if value:
            block["kind"] = value
        else:
            block.pop("kind", None)
    elif key == "deadline":
        due = policy.parse_due(value, now) if value else None
        block["due"] = due.isoformat() if due else None
    elif key == "remind_before":
        block.pop("lead", None)
        block.pop("lead_from", None)
        lead = frontmatter_lead(value) if value else None
        if lead is not None:
            block["lead"] = lead
            block["lead_from"] = "remind_before"


def project_item(row: dict, state_block: dict | None, profile: dict, now: datetime,
                 you: str) -> dict:
    """A project (one SPARQL row of the projects query) as an item.

    ``row`` carries what the frontmatter said (``title``, ``actor``, ``next``,
    ``expected``, ``next_due``, ``since``, ``importance``, ``sphere``, ``tags``,
    ``kind``, ``remind_before``); ``state_block`` is what the model keeps
    about it. A correction on a project changes the state block, never the
    chamber file — the author's frontmatter stays the author's.

    The two meet by the latest word: the block keeps a snapshot of what the
    frontmatter said when it was last stored (``frontmatter``), and a value
    the author has changed since — a deadline moved, recurring-projects.py
    advancing ``next_due``, an importance raised — replaces whatever the block
    held, while one the author left alone lets a correction stand. A block
    from before the snapshot takes what the frontmatter states."""
    block = dict(state_block or {})
    seen = block.pop("frontmatter", None)
    seen = seen if isinstance(seen, dict) else {}
    said = _frontmatter_said(row)
    for key, value in said.items():
        changed = seen[key] != value if key in seen else value is not None
        if changed:
            _apply_frontmatter(block, key, value, now)
    if block.get("lead_from") == "kind default":
        # A stored copy of the kind's lead is no decision about this project:
        # its kind's lead as the profile has it now (a correction on another
        # item of the kind teaches it), for the kind the frontmatter names now.
        block.pop("lead", None)
        block.pop("lead_from", None)
    actor_uri = row.get("actor") or ""
    actor = "you" if (not actor_uri or actor_uri == you) else _humanize(actor_uri)
    block["actor"] = actor
    if row.get("since") and not block.get("waiting_since"):
        since = policy.parse_due(row["since"], now)
        if since is not None:
            block["waiting_since"] = since.replace(hour=0).isoformat()
    doc = {"id": row["id"], "title": row.get("title") or _humanize(row["id"]), "attention": block,
           "sphere": block.get("sphere") or "admin"}
    item = policy.item_from_doc(doc, "project", profile)
    if not state_block:
        # First sight of a running project: it is listed at its level from
        # the start. Projects surface by their deadlines through the sweep and
        # the recurring-projects wake threads, never by arriving.
        item["released"] = True
    item.update({
        "source_id": row["id"],
        # Stored with the block (block_for), so the next read can tell the
        # author's changes from what the block has held since.
        "frontmatter": said,
        "preview": _one_line(row.get("next") or ""),
        "href": "/project.html?" + urllib.parse.urlencode({"id": row["id"]}),
        "count": 1,
        "unread": False,
        "channel": None,
        "agent": None,
    })
    return item


def fold_projects(items: list[dict], projects_known: bool = True,
                  listing: bool = True) -> list[dict]:
    """One row per thing: a project that an open thread is about — the
    wake-up recurring-projects opened, a question an agent asked about it —
    shows as that thread, not beside it. The thread carries the news and
    the decision; the project page is one link away on its row. A project
    nobody has a thread open about stays its own row. A thread the user
    opened about a project is theirs, not the project's: the project stays
    the item, the thread shows while Ara's reply lies unread, as any of
    their threads does.

    The user's own thread about a project stays listed beside it for as long
    as the project is listed (own_project_thread). When the project is done,
    paused or gone, the thread is listed only while Ara's reply lies unread.
    ``projects_known`` is False when the projects could not be read (the
    store down): then no thread is dropped for a project the list cannot
    see. A thread's spheres are its project's already where the item was
    built with the projects at hand (thread_item, ``sphere_from``
    "project"); a thread built without them and listed beside its project
    takes the project's main sphere here, its own tags beside the project's,
    so the two rows read as one piece of work either way — unless a sphere
    was declared for the thread or corrected by the user (sphere_inherits).

    That is the home list's view only. ``listing`` False folds for what acts
    on its own — the tick's sweep and digests, a rule change's re-evaluation,
    the life-store emit: a thread admitted only as the user's own project
    thread (``listed_for_project``) is left out. The items passed in are
    never changed: a thread given the project's spheres is a copy."""
    if not listing:
        kept = [i for i in items if not i.get("listed_for_project")]
    else:
        projects = {i["id"]: i for i in items if i.get("kind") == "project"}
        kept = []
        for i in items:
            if i.get("kind") == "thread" and i.get("own") and i.get("project"):
                listed = projects.get(i["project"])
                if listed is None and projects_known and not i.get("unread"):
                    continue
                if listed is not None and i.get("sphere_from") != "project" and sphere_inherits(i):
                    sphere = listed.get("sphere") or i["sphere"]
                    own = i["declared_tags"] if isinstance(i.get("declared_tags"), list) else i.get("tags")
                    tags = dict.fromkeys([*(own or []), *(listed.get("tags") or [])])
                    i = dict(i, sphere=sphere, tags=[t for t in tags if t != sphere], sphere_from="project",
                             declared_tags=list(dict.fromkeys(own or [])))
            kept.append(i)
    claimed = {i["project"] for i in kept
               if i.get("kind") == "thread" and i.get("project") and not i.get("own")
               and i.get("state", "open") == "open"}
    if not claimed:
        return kept
    return [i for i in kept if not (i.get("kind") == "project" and i["id"] in claimed)]


def _humanize(uri: str) -> str:
    tail = uri.rsplit(":", 1)[-1] if uri else ""
    for pfx in ("project-", "goal-"):
        if tail.startswith(pfx):
            tail = tail[len(pfx):]
    return " ".join(w.capitalize() for w in tail.replace("_", "-").split("-") if w) or uri


def _humanize_sphere(value: str) -> str:
    """A sphere as frontmatter or the store spells it — a bare word, or a
    ``urn:retinue:sphere:<word>`` URI — as the bare word."""
    v = str(value or "").strip()
    return v.rsplit(":", 1)[-1] if v.startswith("urn:") else v


def block_for(item: dict) -> dict:
    """The ``attention`` block to store back on the item's document — for a
    project with the snapshot of its frontmatter (see project_item), for a
    chat an agent declared attention on with that fact, and for a mail
    chat's item about nobody with that one (see chat_item)."""
    block = policy.item_to_attention(item)
    if item.get("frontmatter") is not None:
        block["frontmatter"] = item["frontmatter"]
    if item.get("sphere_declared") is not None:
        # The main sphere's provenance (attention_store.sphere_declared).
        block["sphere_declared"] = bool(item["sphere_declared"])
    if item.get("declared_tags") is not None and item.get("sphere_from") == "project":
        # A thread in its project's spheres (thread_item): ``tags`` stay as
        # they stand, and the tags declared for the thread alone are kept
        # beside them, so the next read tells them apart and follows the
        # project. A correction since (sphere_from "you") stands as the
        # item has it, and keeps nothing apart.
        block["declared_tags"] = list(item["declared_tags"])
    if item.get("declared"):
        block["declared"] = True
    if item.get("nobody"):
        block["nobody"] = True
    return block


# -- the life-store emit --------------------------------------------------------

def subject_iri(item: dict) -> str:
    kind = item.get("kind")
    if kind == "thread":
        return f"urn:retinue:thread:{item['source_id']}"
    if kind == "chat":
        return "urn:retinue:chat:" + urllib.parse.quote(str(item["source_id"]), safe=":~+@=.-_")
    if kind == "reminder":
        return "urn:retinue:reminder:" + urllib.parse.quote(str(item["source_id"]), safe=":~+@=.-_")
    return str(item["source_id"])


def emit(items: list[dict], path: Path) -> bool:
    """Write the open items' four properties as N-Triples; True when the file
    changed (a qlever-dir rebuild follows only then)."""
    open_items = [i for i in items if i.get("state", "open") == "open"]
    return policy.write_if_changed(path, policy.to_ntriples(open_items, subject_iri))


def default_emit_path(chambers_dir: Path) -> Path:
    return Path(chambers_dir) / "_generated" / "attention" / "items.nt"


__all__ = [
    "AttentionStore", "DEFAULT_CHAT_SPHERE", "DEFAULT_SPHERES", "DEFAULT_DIRECT_IMPORTANCE",
    "DEFAULT_GROUP_IMPORTANCE", "CHANNEL_DEFAULT_IMPORTANCE", "CHANNEL_DEFAULT_SPHERE", "MAIL_CHANNEL",
    "MAIL_NOBODY", "MAIL_UNKNOWN_SENDER", "zone",
    "thread_wants_attention", "own_project_thread", "thread_item", "chat_wants_attention", "chat_card",
    "chat_is_unknown", "chat_screened", "mail_peer_person", "chat_sender", "chat_item",
    "project_item", "fold_projects", "block_for", "subject_iri", "emit", "default_emit_path",
]
