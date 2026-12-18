#!/usr/bin/env python3
"""Chat rules: the user's standing "everything from X goes to the Shelf / the
Bin" (issue #505, docs/chat-rules.md).

A rule names what it catches and where that goes:

    {"id": "r-…", "match": {...}, "target": "shelf" | "bin",
     "created_at": "<UTC stamp>", "include_protected": false, "note": "…"}

The match is one of five kinds, read off the keys it holds:

    {"sender": "ann@example.org"}            sender — the address, exact,
                                             case-insensitive (or a messenger
                                             handle: a phone number, a user id)
    {"domain": "example.org"}                domain — an address at it or at
                                             any domain below it (mail only)
    {"contact": "<id>", "messengers": bool}  contact — every address of an
                                             address-book person (and, with
                                             ``messengers``, their messenger
                                             chats too)
    {"subject": "your weekly digest"}        subject — a phrase anywhere in a
                                             mail's subject (mail only)
    {"sender": "…", "subject": "…"}          sender + subject (mail only)

No regular expressions: a phrase is a phrase, matched after Unicode case
folding and NFKC, with runs of whitespace taken as one space — so it works in
any language and a user never has to escape anything.

Who a chat is from (``facts``, built by the web gateway):

    {"channel": "email" | "signal" | …, "mail": bool,
     "sender": "<address or handle>", "subject": "<subject or ''>"}

(``senders``, a list, may stand in place of ``sender``, and ``subject`` may
be a list — a mail's own subject and its thread's: a rule catches the chat
when any of them matches.)

For a mail it is the address the delivery gate took the mail for (on
arrival) or the thread's peer (a chat as it stands); for a messenger chat it
is the chat's key — the peer of a one-to-one chat, the group's own id for a
group. A messenger chat or group is matched by sender rules only (sender, and
contact with ``messengers``), never by a subject or a domain.

**Protected chats.** A chat with a person (a one-to-one messenger chat, one
the user wrote in, one with somebody in the address book —
``_chat_protected`` in the web gateway) is never caught by a rule that does
not name the person: a *subject* or *domain* rule skips it unless the user
said ``include_protected`` when making it (``guarded``). A sender or contact
rule names the person, and is the user's word about them: it applies.

This module does no I/O but the store's own file; the web gateway owns the
chat list, the moves and the arrival hook.
"""
from __future__ import annotations

import json
import os
import re
import threading
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

TARGETS = ("shelf", "bin")
KINDS = ("sender", "domain", "contact", "subject", "sender_subject")
# The kinds that do not name a person, and so skip a protected chat unless
# the rule says otherwise.
GUARDED_KINDS = ("subject", "domain")
# The kinds a messenger chat can be caught by.
MESSENGER_KINDS = ("sender", "contact")

SUBJECT_MIN = 2
SUBJECT_MAX = 200
VALUE_MAX = 320
NOTE_MAX = 500
RULES_MAX = 500

RULE_ID_RE = re.compile(r"^r-[0-9a-f]{8,32}$")
_PHONE_PUNCT_RE = re.compile(r"[\s\-(). /]")
_PHONE_RE = re.compile(r"^\+[0-9]{6,20}$")
_WA_SUFFIX = "@s.whatsapp.net"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# ── Values as they are compared ──────────────────────────────────────────────

def norm_sender(value) -> str:
    """An address or handle as a sender rule compares it: trimmed, ``mailto:``
    dropped, lowercased; a WhatsApp phone-number JID as its number, and a
    phone number without its punctuation (``00`` read as ``+``)."""
    raw = str(value or "").strip()
    if raw.lower().startswith("mailto:"):
        raw = raw[7:]
    low = raw.lower()
    if low.endswith(_WA_SUFFIX):
        low = "+" + low[:-len(_WA_SUFFIX)].lstrip("+")
    if "@" not in low:
        compact = _PHONE_PUNCT_RE.sub("", low)
        if compact.startswith("00"):
            compact = "+" + compact[2:]
        if _PHONE_RE.match(compact):
            return compact
    return low


def norm_domain(value) -> str:
    """A domain as a domain rule keeps it: lowercased, without a leading
    ``@``, ``*@`` or ``*.`` (a domain rule always covers what is below it).
    Raises ValueError for what is no domain: an address, one label, a
    wildcard anywhere else, characters a domain does not hold."""
    spec = str(value or "").strip().lower()
    for head in ("*@", "@", "*."):
        if spec.startswith(head):
            spec = spec[len(head):]
            break
    spec = spec.rstrip(".")
    if "@" in spec:
        raise ValueError(f"not a domain but an address: {value!r}")
    labels = spec.split(".")
    if len(labels) < 2 or len(spec) > 253 or not all(
            0 < len(label) <= 63 and label[0] != "-" and label[-1] != "-"
            and all(c.isalnum() or c == "-" for c in label) for label in labels):
        raise ValueError(f"not an e-mail domain: {value!r} (expected example.org)")
    return spec


def fold(text) -> str:
    """Text as a subject phrase is compared: NFKC, case-folded (any script),
    whitespace runs as one space, trimmed."""
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def address_domain(address: str) -> str:
    return str(address or "").rpartition("@")[2].strip().lower().rstrip(".")


def domain_covers(domain: str, address: str) -> bool:
    """Whether an address is at ``domain`` or at a domain below it."""
    if "@" not in str(address or ""):
        return False
    at = address_domain(address)
    return bool(at) and (at == domain or at.endswith("." + domain))


# ── A rule ───────────────────────────────────────────────────────────────────

def kind(match: dict) -> str | None:
    """Which of KINDS a match is, by the keys it holds; None for none."""
    if not isinstance(match, dict):
        return None
    has = {k for k in ("sender", "domain", "contact", "subject") if match.get(k)}
    if has == {"sender"}:
        return "sender"
    if has == {"domain"}:
        return "domain"
    if has == {"contact"}:
        return "contact"
    if has == {"subject"}:
        return "subject"
    if has == {"sender", "subject"}:
        return "sender_subject"
    return None


def guarded(rule: dict) -> bool:
    """Whether the rule skips a protected chat unless it includes them."""
    return kind(rule.get("match") or {}) in GUARDED_KINDS


def clean_match(raw) -> dict:
    """The match a request body names, normalized; ValueError with what is
    wrong. One of the five kinds, and nothing else."""
    if not isinstance(raw, dict):
        raise ValueError("match must be an object")
    allowed = {"sender", "domain", "contact", "subject", "messengers"}
    extra = set(raw) - allowed
    if extra:
        raise ValueError(f"unknown match field(s): {', '.join(sorted(extra))}")
    for key in ("sender", "domain", "contact", "subject"):
        if key in raw and raw[key] is not None and not isinstance(raw[key], str):
            raise ValueError(f"match.{key} must be a string")
    k = kind({key: (raw.get(key) or "").strip() if isinstance(raw.get(key), str) else None
              for key in ("sender", "domain", "contact", "subject")})
    if k is None:
        raise ValueError("a match is one of: sender, domain, contact (with messengers), "
                         "subject, or sender + subject")
    out: dict = {}
    if k in ("sender", "sender_subject"):
        sender = norm_sender(raw["sender"])
        if not sender or len(sender) > VALUE_MAX or any(c.isspace() for c in sender):
            raise ValueError(f"not a sender address or handle: {raw['sender']!r}")
        out["sender"] = sender
    if k == "domain":
        out["domain"] = norm_domain(raw["domain"])
    if k == "contact":
        contact = raw["contact"].strip()
        if len(contact) > VALUE_MAX:
            raise ValueError("match.contact is too long")
        out["contact"] = contact
        messengers = raw.get("messengers", False)
        if not isinstance(messengers, bool):
            raise ValueError("match.messengers must be a boolean")
        out["messengers"] = messengers
    elif "messengers" in raw and raw["messengers"] not in (None, False):
        raise ValueError("match.messengers goes with a contact only")
    if k in ("subject", "sender_subject"):
        phrase = " ".join(unicodedata.normalize("NFC", raw["subject"]).split())
        if len(fold(phrase)) < SUBJECT_MIN:
            raise ValueError(f"a subject phrase is at least {SUBJECT_MIN} characters")
        if len(phrase) > SUBJECT_MAX:
            raise ValueError(f"a subject phrase is at most {SUBJECT_MAX} characters")
        out["subject"] = phrase
    return out


def clean_rule(body) -> dict:
    """A new rule from a request body ``{match, target, include_protected?,
    note?}``: normalized, without id or stamp (the store adds them).
    ValueError with what is wrong."""
    if not isinstance(body, dict):
        raise ValueError("a rule is an object")
    match = clean_match(body.get("match"))
    target = body.get("target")
    if target not in TARGETS:
        raise ValueError("target must be \"shelf\" or \"bin\"")
    include = body.get("include_protected", False)
    if not isinstance(include, bool):
        raise ValueError("include_protected must be a boolean")
    rule = {"match": match, "target": target, "include_protected": include}
    note = body.get("note")
    if note is not None:
        if not isinstance(note, str):
            raise ValueError("note must be a string")
        note = " ".join(note.split())
        if len(note) > NOTE_MAX:
            raise ValueError(f"a note is at most {NOTE_MAX} characters")
        if note:
            rule["note"] = note
    return rule


def describe(rule: dict) -> str:
    """One line for a person: what the rule catches and where it goes."""
    m = rule.get("match") or {}
    k = kind(m)
    where = {"shelf": "the Shelf", "bin": "the Bin"}.get(rule.get("target"), "?")
    what = {
        "sender": f"everything from {m.get('sender')}",
        "domain": f"everything from @{m.get('domain')} (and below)",
        "contact": (f"everything from contact {m.get('contact')}"
                    + (" (mail and messenger chats)" if m.get("messengers") else " (mail)")),
        "subject": f"mail with “{m.get('subject')}” in the subject",
        "sender_subject": (f"mail from {m.get('sender')} with “{m.get('subject')}” "
                           "in the subject"),
    }.get(k, "nothing")
    extra = " — chats with people included" if guarded(rule) and rule.get("include_protected") else ""
    return f"{what} → {where}{extra}"


# ── Matching ─────────────────────────────────────────────────────────────────

Owns = Callable[[str, str, str], bool]  # (contact id, channel, sender) → bool


def matches(rule: dict, facts: dict, owns: Owns | None = None) -> bool:
    """Whether the rule catches a chat (or an arriving message) described by
    ``facts`` (see the module doc). ``owns`` answers whether an address or
    handle is the contact's — needed for a contact rule only; without it a
    contact rule catches nothing. Protection is not looked at here (see
    ``applies``)."""
    m = rule.get("match") or {}
    k = kind(m)
    if k is None:
        return False
    mail = bool(facts.get("mail"))
    if not mail and k not in MESSENGER_KINDS:
        return False
    senders = [norm_sender(s) for s in (facts.get("senders") or [facts.get("sender")])]
    senders = [s for s in senders if s]
    if k in ("sender", "sender_subject"):
        if m.get("sender") not in senders:
            return False
    if k == "domain":
        if not any(domain_covers(m.get("domain") or "", s) for s in senders):
            return False
    if k == "contact":
        if not mail and not m.get("messengers"):
            return False
        channel = str(facts.get("channel") or "")
        if owns is None or not any(owns(m.get("contact") or "", channel, s) for s in senders):
            return False
    if k in ("subject", "sender_subject"):
        phrase = fold(m.get("subject"))
        subjects = facts.get("subject")
        subjects = subjects if isinstance(subjects, (list, tuple)) else [subjects]
        if not phrase or not any(phrase in fold(s) for s in subjects if s):
            return False
    return True


def applies(rule: dict, facts: dict, protected: bool | Callable[[], bool],
            owns: Owns | None = None) -> bool:
    """``matches`` and the guard: a guarded rule catches a protected chat
    only where it includes them. ``protected`` may be a callable, asked only
    when the answer matters (it is costly in the gateway)."""
    if not matches(rule, facts, owns):
        return False
    if guarded(rule) and not rule.get("include_protected"):
        is_protected = protected() if callable(protected) else protected
        if is_protected:
            return False
    return True


def first_applying(rules: list[dict], facts: dict, protected: bool | Callable[[], bool],
                   owns: Owns | None = None) -> dict | None:
    """The rule an arrival goes by, or None. Where several apply the
    gentler place wins (the Shelf before the Bin: nothing is lost there),
    and between two of the same target the older rule. The protection
    callable is asked at most once."""
    cache: list = []

    def prot() -> bool:
        if not cache:
            cache.append(bool(protected() if callable(protected) else protected))
        return cache[0]

    hits = [r for r in rules if applies(r, facts, prot, owns)]
    if not hits:
        return None
    hits.sort(key=lambda r: (TARGETS.index(r.get("target")) if r.get("target") in TARGETS
                             else len(TARGETS), r.get("created_at") or ""))
    return hits[0]


def in_place(target: str, archived: bool, binned: bool) -> bool:
    """Whether a chat stands where ``target`` puts it: the Bin is binned;
    the Shelf archived and not binned."""
    if target == "bin":
        return bool(binned)
    return bool(archived) and not binned


def placement(rule: dict, at: str | None = None) -> dict:
    """The chat-state field (``placed_by_rule``) a rule's move writes: which
    rule, when, and where to — what *restore* goes by."""
    return {"id": rule["id"], "at": at or _now_iso(), "target": rule["target"]}


def still_placed(placed, rule_id: str | None, archived: bool, binned: bool) -> bool:
    """Whether a chat's ``placed_by_rule`` (by ``rule_id``, any rule when
    None) still describes it: the rule put it there and it has not moved."""
    if not isinstance(placed, dict) or placed.get("target") not in TARGETS:
        return False
    if rule_id is not None and placed.get("id") != rule_id:
        return False
    return in_place(placed["target"], archived, binned)


# What takes a chat a rule moved back to the Desk: out of the Bin and off
# the Shelf (the user's own flags, so the mailbox and the item follow).
RESTORE_FLAGS = {"archived": False, "binned": False}


# ── The store ────────────────────────────────────────────────────────────────

class RulesStore:
    """``rules.json`` beside the chat state: ``{"rules": [rule, …]}``, oldest
    first, written atomically. A file that cannot be read is no rules — and
    is not overwritten until a rule is added or removed."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _load(self) -> list[dict]:
        try:
            doc = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return []
        rules = doc.get("rules") if isinstance(doc, dict) else None
        out = []
        for r in rules if isinstance(rules, list) else []:
            if (isinstance(r, dict) and RULE_ID_RE.match(str(r.get("id") or ""))
                    and r.get("target") in TARGETS and kind(r.get("match") or {})):
                out.append(r)
        return out

    def _save(self, rules: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.tmp")
        tmp.write_text(json.dumps({"rules": rules}, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, self.path)

    def all(self) -> list[dict]:
        with self.lock:
            return self._load()

    def get(self, rule_id: str) -> dict | None:
        return next((r for r in self.all() if r.get("id") == rule_id), None)

    def add(self, rule: dict) -> dict:
        """Store a rule from clean_rule; returns it with id and stamp. An
        identical rule (same match, target and include_protected) is not
        stored twice: the one there is returned."""
        with self.lock:
            rules = self._load()
            for r in rules:
                if (r.get("match") == rule["match"] and r.get("target") == rule["target"]
                        and bool(r.get("include_protected")) == bool(rule["include_protected"])):
                    return r
            if len(rules) >= RULES_MAX:
                raise ValueError(f"at most {RULES_MAX} rules")
            stored = {"id": "r-" + uuid.uuid4().hex[:12], **rule, "created_at": _now_iso()}
            rules.append(stored)
            self._save(rules)
            return stored

    def remove(self, rule_id: str) -> dict | None:
        with self.lock:
            rules = self._load()
            gone = next((r for r in rules if r.get("id") == rule_id), None)
            if gone is not None:
                self._save([r for r in rules if r.get("id") != rule_id])
            return gone
