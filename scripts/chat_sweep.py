#!/usr/bin/env python3
"""When the Conversations page's sorting runs by itself: the sweep schedule
(docs/chat-triage.md, "When it runs").

A **sweep** is the sorting pass over every Desk conversation whose sorting is
missing or stale, together with the turns of instructed senders whose
instruction is timed ``sweep`` (they wait for it). It runs on the Triage
press, after every urgent arrival turn, and on this schedule. This module is
the schedule alone, pure and tested without a gateway:

- ``parse_schedule(text)`` reads ``CHAT_SWEEP_SCHEDULE``;
- ``latest_slot(rules, now)`` is the newest slot at or before ``now`` (what a
  tick compares with the slot it handled last);
- ``next_slot(rules, after)`` is the first slot after ``after`` (what the page
  shows as the next sweep).

The format, one rule per ``;``::

    <days> <from>-<to>/<every>     slots from <from> to <to>, both included
    <days> <at>                    one slot

    days   mon tue wed thu fri sat sun, a range (mon-fri, fri-mon wraps),
           a list (mon,wed,fri), or daily
    times  HH or HH:MM in the display zone (RETINUE_DISPLAY_TZ); 24 only as
           the end of a window
    every  <n>h or <n>m

``off`` (also empty, ``none``, ``0``) is no schedule: only the press and
urgent turns sweep then. The default — hourly in the working day, every three
hours in the evening and at weekends, nothing at night — is
``DEFAULT_SCHEDULE``; its first slot of the day picks up the night.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from datetime import date, datetime, time as dtime, timedelta, tzinfo
from pathlib import Path

DEFAULT_SCHEDULE = "mon-fri 07-19/1h; mon-fri 19-22/3h; sat-sun 08-22/3h"

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_OFF = {"", "off", "none", "0", "false", "no"}
_TIME_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?$")
_EVERY_RE = re.compile(r"^(\d{1,4})(h|m)$")


class Rule:
    """One rule: the weekdays it applies on (0 = Monday) and its slots, as
    minutes after midnight."""

    __slots__ = ("days", "minutes")

    def __init__(self, days: frozenset[int], minutes: tuple[int, ...]):
        self.days = days
        self.minutes = minutes

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Rule(days={sorted(self.days)}, minutes={list(self.minutes)})"


def _days(spec: str) -> frozenset[int]:
    spec = spec.strip().lower()
    if spec in ("daily", "*", "mon-sun"):
        return frozenset(range(7))
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, _, b = part.partition("-")
            if a not in DAYS or b not in DAYS:
                raise ValueError(f"not a day range: {part!r}")
            i, j = DAYS.index(a), DAYS.index(b)
            while True:
                out.add(i)
                if i == j:
                    break
                i = (i + 1) % 7
        elif part in DAYS:
            out.add(DAYS.index(part))
        else:
            raise ValueError(f"not a day: {part!r} (mon … sun, a range, a list, or daily)")
    return frozenset(out)


def _minute(spec: str, *, end: bool = False) -> int:
    m = _TIME_RE.match(spec.strip())
    if not m:
        raise ValueError(f"not a time: {spec!r} (HH or HH:MM)")
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if minute > 59 or hour > 24 or (hour == 24 and (minute or not end)):
        raise ValueError(f"not a time of day: {spec!r}")
    return hour * 60 + minute


def parse_schedule(text: str | None) -> list[Rule]:
    """The rules ``text`` states; ``[]`` for ``off``. ValueError, naming
    the part that is wrong, for anything else that is not the format."""
    if text is None or text.strip().lower() in _OFF:
        return []
    rules: list[Rule] = []
    for raw in text.split(";"):
        raw = raw.strip()
        if not raw:
            continue
        parts = raw.split()
        if len(parts) != 2:
            raise ValueError(f"a rule is '<days> <from>-<to>/<every>' or '<days> <at>', "
                             f"not {raw!r}")
        days = _days(parts[0])
        window = parts[1].lower()
        if "/" in window or "-" in window:
            span, _, every = window.partition("/")
            if not every:
                raise ValueError(f"a window needs an interval: {raw!r} (e.g. 07-19/1h)")
            frm, sep, to = span.partition("-")
            if not sep:
                raise ValueError(f"a window is <from>-<to>: {raw!r}")
            start, stop = _minute(frm), _minute(to, end=True)
            if stop < start:
                raise ValueError(f"a window ends before it starts: {raw!r}")
            m = _EVERY_RE.match(every)
            if not m or int(m.group(1)) == 0:
                raise ValueError(f"not an interval: {every!r} (e.g. 1h, 30m)")
            step = int(m.group(1)) * (60 if m.group(2) == "h" else 1)
            minutes = tuple(t for t in range(start, stop + 1, step) if t < 24 * 60)
        else:
            minutes = (_minute(window),)
            if minutes[0] >= 24 * 60:
                raise ValueError(f"not a time of day: {window!r}")
        rules.append(Rule(days, minutes))
    if not rules:
        raise ValueError("no rule in the schedule")
    return rules


def slots_on(rules: list[Rule], day: date) -> list[int]:
    """The day's slots, as minutes after midnight, in order, each once."""
    wd = day.weekday()
    return sorted({t for r in rules if wd in r.days for t in r.minutes})


def _at(day: date, minute: int, tz: tzinfo) -> datetime:
    return datetime.combine(day, dtime(minute // 60, minute % 60), tzinfo=tz)


def latest_slot(rules: list[Rule], now: datetime) -> datetime | None:
    """The newest slot at or before ``now`` (aware; its zone is the
    schedule's), within the last eight days; None for none."""
    tz = now.tzinfo
    for back in range(0, 9):
        day = (now - timedelta(days=back)).date()
        for minute in reversed(slots_on(rules, day)):
            at = _at(day, minute, tz)
            if at <= now:
                return at
    return None


def next_slot(rules: list[Rule], after: datetime) -> datetime | None:
    """The first slot strictly after ``after`` (aware; its zone is the
    schedule's), within the next eight days; None for none."""
    tz = after.tzinfo
    for ahead in range(0, 9):
        day = (after + timedelta(days=ahead)).date()
        for minute in slots_on(rules, day):
            at = _at(day, minute, tz)
            if at > after:
                return at
    return None


def due(rules: list[Rule], now: datetime, handled: datetime | None) -> datetime | None:
    """The slot a tick at ``now`` should sweep for, or None: the newest slot
    that has come, if it is later than the one ``handled`` last. One slot,
    however many passed while the gateway was away — a sweep sorts all that
    is stale, so one is enough."""
    slot = latest_slot(rules, now)
    if slot is None:
        return None
    if handled is not None and slot <= handled:
        return None
    return slot


# ── Instructed arrivals that wait for the sweep ──────────────────────────────

def fingerprint(chat_id: str, entry: dict) -> str:
    """A stable key for an arrival that carries no message id: the chat and
    what the message is — sender, stamp, text, attachments. A retried POST
    of the same event gives the same key (its place in the chat's count
    would not: a message without an id is counted again). Two messages
    identical in all of that, to the second, are one."""
    what = {"chat": str(chat_id), "sender": entry.get("sender") or "",
            "ts": entry.get("ts") or "", "text": entry.get("text") or "",
            "attachments": list(entry.get("attachments") or [])}
    digest = hashlib.sha256(json.dumps(what, sort_keys=True, ensure_ascii=False)
                            .encode("utf-8")).hexdigest()
    return f"nomid-{digest[:24]}"


class DeferredTurns:
    """The instructed arrivals whose sender's instruction is timed ``sweep``
    (docs/contacts.md, "The instruction"): accepted on arrival, rung by
    nobody yet, and owed a turn at the next sweep. One JSON file, written
    atomically under one lock, so an arrival accepted before a restart is
    still owed its turn after it — the rail does not offer it again, and
    this file is the only place that remembers it.

    Per chat, a list of records ``{key, message_id, entry, files, seq,
    read_seq, quiet, at, attempts, told}``: what the arrival turn would have
    been started with, and what the ring that waits on it needs. ``key`` is
    the message id, or for a message without one a fingerprint of the
    message itself (``fingerprint``), so a retried POST of it is no second
    record."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self._doc = self._load()

    def _load(self) -> dict:
        try:
            doc = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            doc = {}
        chats = doc.get("chats") if isinstance(doc, dict) else None
        out: dict[str, list] = {}
        for chat_id, records in (chats or {}).items() if isinstance(chats, dict) else ():
            kept = [r for r in records or [] if isinstance(r, dict) and r.get("key")
                    and isinstance(r.get("entry"), dict)] if isinstance(records, list) else []
            if kept:
                out[str(chat_id)] = kept
        return {"chats": out}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._doc, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)

    def add(self, chat_id: str, record: dict) -> bool:
        """Owe one arrival its turn; False where it is owed already (a
        repeated offer of the same message). Raises OSError where the file
        cannot be written — the caller then works the arrival at once
        rather than lose it."""
        record = dict(record)
        if not record.get("key"):
            record["key"] = (str(record.get("message_id") or "")
                             or fingerprint(chat_id, record.get("entry") or {}))
        record.setdefault("attempts", 0)
        with self.lock:
            have = self._doc["chats"].setdefault(chat_id, [])
            if any(r["key"] == record["key"] for r in have):
                return False
            have.append(record)
            try:
                self._save()
            except OSError:
                have.remove(record)
                if not have:
                    self._doc["chats"].pop(chat_id, None)
                raise
            return True

    def pending(self) -> list[tuple[str, dict]]:
        """Every owed arrival as ``(chat id, record)``, oldest first per chat."""
        with self.lock:
            return [(cid, json.loads(json.dumps(r)))
                    for cid, records in self._doc["chats"].items() for r in records]

    def chats(self) -> set[str]:
        with self.lock:
            return set(self._doc["chats"])

    def has(self, chat_id: str, key: str) -> bool:
        with self.lock:
            return any(r["key"] == key for r in self._doc["chats"].get(chat_id) or [])

    def remove(self, chat_id: str, key: str) -> None:
        with self.lock:
            have = self._doc["chats"].get(chat_id) or []
            kept = [r for r in have if r["key"] != key]
            if len(kept) == len(have):
                return
            if kept:
                self._doc["chats"][chat_id] = kept
            else:
                self._doc["chats"].pop(chat_id, None)
            self._save()

    def update(self, chat_id: str, key: str, **fields) -> None:
        with self.lock:
            for r in self._doc["chats"].get(chat_id) or []:
                if r["key"] == key:
                    r.update(fields)
                    self._save()
                    return
