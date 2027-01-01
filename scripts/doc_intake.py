#!/usr/bin/env python3
"""Document intake from the sorting pass: portal notices to the notice board,
mailed invoices and receipts to the letterbox (docs/doc-intake.md).

The sorting pass (scripts/chat_triage.py) reads every Desk chat, tool-less,
and may mark one as a **portal notice** (a document waits in a portal; the
mail carries nothing) or a **bill** (the mail carries an invoice or a receipt).
What follows from that mark is fixed here and run by the web gateway — no
model takes part in it:

- **notice** → one line on the notice board (scripts/notices.py), the chat
  proposed for the Bin. Nothing rings: an urgent notice needs a frontier
  session quoting a deadline and a consequence, which this never is.
- **bill**, from a sender the user approved (``kb:fileDocuments`` on their
  contact) → the attachments go to the letterbox, named ``mail-…`` so the
  Archivist hands them to its read-only reader whatever their length, and
  the chat is proposed for the Shelf with a note saying so.
- **bill**, from anyone else, or from an approved sender whose document
  names an IBAN their earlier documents never did → *action*: the chat's
  companion gets Ara's note with three chips (file this one, file this one
  and future ones, ignore). A chip is the user's word; the user turn it
  starts runs scripts/doc-intake.py, which the gateway takes only with that
  turn's proof.

This module owns what can be said without the gateway, so it is tested
without one: which attachments count as documents, the IBANs a text names
(checked by their mod-97 sum), the IBAN check, the letterbox file names, the
companion note, and the store of what was decided per chat and which IBANs
each sender's documents have named.
"""
from __future__ import annotations

import json
import os
import re
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

DOCS = ("notice", "bill")

# What a mailed document may be: the files an invoice or a receipt comes as.
# Anything else on the mail (a logo, a signature card, an .ics) is not filed.
DOCUMENT_TYPES = frozenset({
    "application/pdf", "image/jpeg", "image/png", "image/tiff", "image/heic",
    "image/heif", "application/xml", "text/xml",
})
DOCUMENT_SUFFIXES = (".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".heif", ".xml")
# Bounds: files per mail, bytes per file.
MAX_FILES = 10
MAX_BYTES = 20 * 1024 * 1024
# Every file the intake drops into the letterbox starts with this: the
# Archivist reads such a file only through its read-only reader, however
# short (.claude/agents/archivist.md, "Mailed documents").
PREFIX = "mail-"

# The board line and the note a notice may carry.
LINE_CHARS = 200
SOURCE_CHARS = 80

# An IBAN as printed: two letters, two digits, then 11–30 letters or digits,
# in groups separated by single spaces or none. Tried on upper-cased text.
_IBAN_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{2}[0-9]{2}(?: ?[A-Z0-9]){11,30})(?![A-Z0-9])")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def is_document(name: str | None, content_type: str | None) -> bool:
    """Whether an attachment is a file an invoice or a receipt comes as."""
    ctype = str(content_type or "").split(";", 1)[0].strip().lower()
    if ctype in DOCUMENT_TYPES:
        return True
    return str(name or "").strip().lower().endswith(DOCUMENT_SUFFIXES)


def iban_valid(iban: str) -> bool:
    """Whether ``iban`` (no spaces, upper case) passes the ISO 13616 check."""
    if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}", iban or ""):
        return False
    moved = iban[4:] + iban[:4]
    digits = "".join(str(int(c, 36)) for c in moved)
    return int(digits) % 97 == 1


# The IBAN length of every country in the ISO 13616 registry (SWIFT, 2024).
# A printed IBAN is often followed on its line by more groups (a reference),
# so a candidate is cut to its country's length; a country not listed is
# tried at every length, longest first.
IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22,
    "BH": 22, "BI": 27, "BR": 29, "BY": 28, "CH": 21, "CR": 22, "CY": 28, "CZ": 24,
    "DE": 22, "DJ": 27, "DK": 18, "DO": 28, "EE": 20, "EG": 29, "ES": 24, "FI": 18,
    "FK": 18, "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23, "GL": 18, "GR": 27,
    "GT": 28, "HR": 21, "HU": 28, "IE": 22, "IL": 23, "IQ": 23, "IS": 26, "IT": 27,
    "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32, "LI": 21, "LT": 20, "LU": 20,
    "LV": 21, "LY": 25, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MN": 20, "MR": 27,
    "MT": 31, "MU": 30, "NI": 28, "NL": 18, "NO": 15, "OM": 23, "PK": 24, "PL": 28,
    "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "RU": 33, "SA": 24, "SC": 31,
    "SD": 18, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "SO": 23, "ST": 25, "SV": 28,
    "TL": 23, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20, "YE": 30,
}


def ibans_in(text: str | None) -> list[str]:
    """The valid IBANs a text names, each once, in order of appearance: each
    candidate cut to its country's length (IBAN_LENGTHS) and checked by its
    mod-97 sum."""
    found: list[str] = []
    for m in _IBAN_RE.finditer(str(text or "").upper()):
        compact = m.group(1).replace(" ", "")
        known = IBAN_LENGTHS.get(compact[:2])
        ends = ([known] if known and len(compact) >= known else [] if known
                else range(len(compact), 14, -1))
        for end in ends:
            if iban_valid(compact[:end]):
                if compact[:end] not in found:
                    found.append(compact[:end])
                break
    return found


def iban_check(found: list[str], known: list[str]) -> list[str]:
    """The IBANs a document names that the sender's earlier documents never
    did: empty when it names none, when nothing is known yet (the first
    document teaches), or when every one is known."""
    if not found or not known:
        return []
    return [i for i in found if i not in set(known)]


def pretty_iban(iban: str) -> str:
    return " ".join(iban[i:i + 4] for i in range(0, len(iban), 4))


def _slug(text: str, limit: int = 40) -> str:
    norm = unicodedata.normalize("NFKD", str(text or ""))
    norm = "".join(c for c in norm if not unicodedata.combining(c)).lower()
    out = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
    return out[:limit].strip("-") or "sender"


def file_name(name: str | None, sender: str | None, at: datetime | None = None,
              content_type: str | None = None) -> str:
    """The letterbox name for one mailed document:
    ``mail-<YYYYMMDD>-<sender>-<original name>``, reduced to letters, digits,
    dots, dashes and underscores, never hidden and never a name the framework
    reads (those start with the fixed prefix)."""
    at = at or datetime.now(timezone.utc)
    base = os.path.basename(str(name or "").replace("\\", "/"))
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    ext = re.sub(r"[^a-z0-9]", "", ext.lower())[:8]
    if not ext:
        ctype = str(content_type or "").split(";", 1)[0].strip().lower()
        ext = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png",
               "image/tiff": "tif", "image/heic": "heic", "image/heif": "heif",
               "application/xml": "xml", "text/xml": "xml"}.get(ctype, "bin")
    sender_part = _slug(str(sender or "").split("@")[-1] if sender else "", 30)
    stem_part = _slug(stem, 60) if stem else "document"
    return f"{PREFIX}{at.strftime('%Y%m%d')}-{sender_part}-{stem_part}.{ext}"


def unique_path(directory: Path, name: str) -> Path:
    """``directory/name``, or ``name`` with ``-2``, ``-3``… before its
    extension where that is taken."""
    path = directory / name
    stem, dot, ext = name.rpartition(".")
    n = 2
    while path.exists():
        path = directory / (f"{stem}-{n}.{ext}" if dot else f"{name}-{n}")
        n += 1
    return path


def clean_notice(item: dict) -> dict | None:
    """A notice as the sorting answer gave it, cut to size: ``{source,
    account, line}``, or None where it names no source or line."""
    source = " ".join(str(item.get("source") or "").split())[:SOURCE_CHARS]
    line = " ".join(str(item.get("line") or "").split())[:LINE_CHARS]
    account = " ".join(str(item.get("account") or "").split())[:SOURCE_CHARS] or None
    if not source or not line:
        return None
    return {"source": source, "account": account, "line": line}


# ── The companion note ───────────────────────────────────────────────────────

def companion_note(*, sender: str | None, person: str | None, files: list[str],
                   reason: str, new_ibans: list[str] | None = None) -> str:
    """Ara's note in the chat's companion when a mailed document waits for
    the user: what came, from whom, why it was not filed, and the chips.
    ``reason`` is ``unknown`` (no approved sender), ``nobody`` (the mail has
    no sender the gate could vouch for) or ``iban`` (an approved sender's
    document names an IBAN their earlier ones never did)."""
    who = person or sender or "an unknown sender"
    if person and sender:
        who = f"{person} ({sender})"
    names = ", ".join(files) if files else "a document"
    if reason == "iban":
        ibans = ", ".join(pretty_iban(i) for i in new_ibans or [])
        head = (f"**Check before filing.** The invoice or receipt from {who} ({names}) names "
                f"an IBAN their earlier documents never did: {ibans}. A changed account is "
                "the usual sign of a forged invoice, so I haven't filed it. Check it with the "
                "sender through a channel you already know.")
        chips = ("[[chip: File this one | File this document, the new IBAN is correct.]] · "
                 "[[chip: Ignore | Don't file this document.]]")
    elif reason == "nobody":
        head = (f"**Document from a sender I can't verify.** This mail carries {names}, but "
                "its sender address could not be verified, so I can't approve it for future "
                "filing. File it only if you expected it.")
        chips = ("[[chip: File this one | File this document once.]] · "
                 "[[chip: Ignore | Don't file this document.]]")
    else:
        head = (f"**Invoice or receipt from a new sender.** {who} sent {names}. I file "
                "documents directly only from senders you've approved.")
        chips = ("[[chip: File this one | File this document once.]] · "
                 "[[chip: File this one and future ones | File this document, and file "
                 "documents from this sender directly from now on.]] · "
                 "[[chip: Ignore | Don't file this document.]]")
    return f"**Ara:** {head}\n\n{chips}"


def companion_context(chat_id: str, reason: str) -> str:
    """The agent-only context carried with the note: how the user turn a
    chip starts carries the choice out. Never shown to the user."""
    q = chat_id.replace("'", "'\\''")
    lines = [
        "A mailed document waits for the user's word (docs/doc-intake.md). "
        "Carry out the chip they tapped, and nothing else:",
        f"- File this one: python3 /workspace/scripts/doc-intake.py --chat '{q}' file",
    ]
    if reason == "unknown":
        lines.append(
            f"- File this one and future ones: python3 /workspace/scripts/doc-intake.py "
            f"--chat '{q}' file --approve  (when the sender has no contact yet, add "
            "--chamber <chamber> by the usual rule for a new contact — ask when unclear)")
    lines.append(f"- Ignore: python3 /workspace/scripts/doc-intake.py --chat '{q}' ignore")
    lines.append("Then confirm in one sentence what was done.")
    return "\n".join(lines)


# ── The store ────────────────────────────────────────────────────────────────

class IntakeStore:
    """What the intake decided per chat, and the IBANs each sender's filed
    documents named — one JSON document beside the chat state, written
    atomically under one lock. A file that cannot be read starts empty: the
    worst that costs is one IBAN check that has nothing to compare with."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self._doc = self._load()

    def _load(self) -> dict:
        try:
            doc = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            doc = {}
        if not isinstance(doc, dict):
            doc = {}
        chats = doc.get("chats")
        senders = doc.get("senders")
        return {"chats": chats if isinstance(chats, dict) else {},
                "senders": senders if isinstance(senders, dict) else {}}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._doc, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)

    def chat(self, chat_id: str) -> dict | None:
        with self.lock:
            c = self._doc["chats"].get(chat_id)
            return json.loads(json.dumps(c)) if isinstance(c, dict) else None

    def claim(self, chat_id: str, seq) -> bool:
        """Whether this message count of the chat is still to be worked: True
        once, and the claim is recorded, so a second sorting of the same
        message (Sort again, feedback) files nothing twice."""
        with self.lock:
            c = self._doc["chats"].get(chat_id)
            if isinstance(c, dict) and c.get("seq") == seq:
                return False
            self._doc["chats"][chat_id] = {"seq": seq, "state": "working", "at": _now()}
            self._save()
            return True

    def set_chat(self, chat_id: str, **fields) -> None:
        with self.lock:
            c = self._doc["chats"].get(chat_id)
            if not isinstance(c, dict):
                c = {}
            c.update(fields)
            c["at"] = _now()
            self._doc["chats"][chat_id] = c
            self._save()

    def known_ibans(self, sender_key: str) -> list[str]:
        with self.lock:
            s = self._doc["senders"].get(sender_key)
            return list(s.get("ibans") or []) if isinstance(s, dict) else []

    def learn_ibans(self, sender_key: str, ibans: list[str]) -> None:
        if not sender_key or not ibans:
            return
        with self.lock:
            s = self._doc["senders"].get(sender_key)
            if not isinstance(s, dict):
                s = {}
            have = list(s.get("ibans") or [])
            s["ibans"] = have + [i for i in ibans if i not in have]
            s["at"] = _now()
            self._doc["senders"][sender_key] = s
            self._save()
