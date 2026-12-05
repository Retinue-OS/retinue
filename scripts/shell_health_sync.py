#!/usr/bin/env python3
"""The phone's health-data sync that goes with a dashboard message.

Inside the Ara Android app (RetinueShell/8) the dashboard asks the shell, as
a user message leaves, to sync Health Connect at once
(`healthSyncForMessage`), in parallel with Ara's turn; the message carries
the request's id (`shell_health_sync: {id}`). The gateway keeps one small
record per id here, and the page reports the sync's one final outcome to
`POST /shell-health-sync/<id>`. The turn that answers the message is handed
the id (RETINUE_SHELL_HEALTH_SYNC) and the directory
(RETINUE_SHELL_HEALTH_SYNC_DIR); scripts/health-sync-wait.py waits on the
record only when the turn actually needs the phone's data, so no other turn
is slowed down. docs/dashboard.md, "A sync with every message".

A record is `<dir>/<sha256(id)[:32]>.json` (the id is the page's, so it
never becomes a path component itself) holding {id, thread, message,
requested_at, state, updated_at} and, once final, `count`, `error` or
`reason`. `state` is `requested` until the first final outcome, which is
kept: the shell sends exactly one per id, and a second report cannot
rewrite it. Records older than RETAIN_SECONDS are pruned whenever one is
written. Every read-modify-write holds a lock (in-process, plus an flock on
`<dir>/.lock` across processes), so two concurrent reports cannot both see
`requested` and the later overwrite the first.

Shared by scripts/web-gateway.py (writes) and scripts/health-sync-wait.py
(reads); standard library only.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

# The id the page hands the shell: the contract's alphabet and length.
ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
FINAL_STATES = ("done", "error", "skipped")
# What the shell says in `skipped`. Anything else is kept as "other" rather
# than refused, so a newer shell's reason still settles the wait.
SKIP_REASONS = ("disabled", "no-permission", "unavailable", "no-backend-support",
                "bad-id", "interval")
RETAIN_SECONDS = 2 * 86400
MAX_TEXT = 200


def valid_id(value) -> bool:
    return isinstance(value, str) and bool(ID_RE.fullmatch(value))


def request_id(payload) -> str | None:
    """The sync id a message POST carries (`shell_health_sync: {id}`), or
    None for none or an invalid one. Never an error: the message itself is
    what matters, and an old page sends no such field."""
    if not isinstance(payload, dict):
        return None
    sync = payload.get("shell_health_sync")
    sid = sync.get("id") if isinstance(sync, dict) else None
    return sid if valid_id(sid) else None


def record_path(directory: Path, sid: str) -> Path:
    digest = hashlib.sha256(sid.encode("utf-8")).hexdigest()[:32]
    return Path(directory) / f"{digest}.json"


_THREAD_LOCK = threading.Lock()


@contextlib.contextmanager
def _locked(directory: Path):
    """Serialize the record store's read-modify-writes: a thread lock for
    the gateway's request threads, an flock for any other writer process."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with _THREAD_LOCK:
        with open(directory / ".lock", "a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load(directory: Path, sid: str) -> dict | None:
    if not valid_id(sid):
        return None
    try:
        doc = json.loads(record_path(directory, sid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("id") == sid else None


def prune(directory: Path, now: float | None = None) -> int:
    """Drop records older than RETAIN_SECONDS; returns how many went."""
    cutoff = (time.time() if now is None else now) - RETAIN_SECONDS
    gone = 0
    try:
        entries = list(Path(directory).iterdir())
    except OSError:
        return 0
    for p in entries:
        if not p.name.endswith(".json"):
            continue
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                gone += 1
        except OSError:
            pass
    return gone


def record_request(directory: Path, sid: str, thread: str, message: str) -> dict | None:
    """Record that message `message` of thread `thread` asked the phone for
    sync `sid`. An id already recorded is left as it is (a resent message
    keeps the record, and the outcome, of the first)."""
    if not valid_id(sid):
        return None
    with _locked(directory):
        existing = load(directory, sid)
        if existing is not None:
            return existing
        now = _now_iso()
        doc = {"id": sid, "thread": thread, "message": message,
               "requested_at": now, "state": "requested", "updated_at": now}
        _write(record_path(directory, sid), doc)
    prune(directory)
    return doc


def normalize_outcome(payload) -> dict | None:
    """The body of POST /shell-health-sync/<id> as stored: {state, count?,
    error?, reason?}; None for one that is not a final outcome."""
    if not isinstance(payload, dict):
        return None
    state = payload.get("state")
    if state not in FINAL_STATES:
        return None
    out: dict = {"state": state}
    if state == "done":
        count = payload.get("count")
        if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
            out["count"] = count
    elif state == "error":
        err = payload.get("error")
        out["error"] = " ".join(str(err).split())[:MAX_TEXT] if err else "unknown"
    else:
        reason = payload.get("reason")
        out["reason"] = reason if reason in SKIP_REASONS else "other"
    return out


def record_outcome(directory: Path, sid: str, outcome: dict) -> tuple[dict | None, bool]:
    """Store a final outcome on a known id. Returns (record, changed):
    (None, False) for an id never requested here. The first final outcome
    is kept, so a later one returns the record unchanged."""
    if not valid_id(sid):
        return None, False
    with _locked(directory):
        doc = load(directory, sid)
        if doc is None:
            return None, False
        if doc.get("state") in FINAL_STATES:
            return doc, False
        doc.update(outcome)
        doc["updated_at"] = _now_iso()
        _write(record_path(directory, sid), doc)
    return doc, True
