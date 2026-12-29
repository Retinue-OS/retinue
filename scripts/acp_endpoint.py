#!/usr/bin/env python3
"""What an outside ACP client may do through the web gateway's /acp endpoint.

The endpoint (web-gateway.py, `_handle_acp_endpoint`; transport in acp_ws.py)
puts an ACP client on the user's machine — an editor, a script — in front of
an agent the gateway starts in the container. The client is the user's, but
it was written for an agent that runs *next to it*: it names its own working
directory, offers its own file system and terminals, hands over the MCP
servers it has configured, and may list and load every session the agent
knows. None of that fits an agent in a container that also holds the
dashboard threads' sessions and those of turns that worked on strangers'
mail. `Policy` sits between the two and makes it fit:

- **Where the session runs is the gateway's choice.** `cwd` is replaced,
  client MCP servers and Claude-specific session options are dropped, and the
  client's offer to serve files and terminals is withdrawn, so the agent
  works on the container's files, not the client's.
- **A client sees only sessions made through the endpoint.** Their ids are
  kept in a file; `session/list` is filtered to them, and any request naming
  another session is refused. A thread's session cannot be continued behind
  the thread's back, and an unattended turn's transcript cannot be read.
- **Only session methods pass.** Anything else a client may send — the
  agent's `logout` above all, which would sign the whole deployment out — is
  answered "method not found" here and never reaches the agent.
- **The permission mode is the deployment's.** Every session a client starts
  or loads is put into the gateway's mode before the client hears of it.

The object is pure: messages in, messages out, no sockets — so the rules are
tested without a connection (tests/test_acp_endpoint.py).

Design: docs/dashboard.md, "The ACP endpoint".
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Iterable

# Requests that start or attach a session: their parameters are rebuilt.
_CREATE = ("session/new",)
_ATTACH = ("session/load", "session/resume", "session/fork")
# Everything a client may send to the agent. `authenticate`, `logout` and
# extension methods (a leading underscore) are deliberately absent.
ALLOWED_METHODS = frozenset(_CREATE + _ATTACH + (
    "initialize", "session/list", "session/prompt", "session/cancel",
    "session/set_mode", "session/set_config_option", "session/set_title",
    "session/close", "session/delete"))
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602
OWNED_MAX = 500


# One lock per file, shared by every OwnedSessions on it: the gateway makes an
# instance per connection, and two connections must not interleave a
# read-modify-write of the same file (one would drop the other's id).
_PATH_LOCKS: dict[str, threading.Lock] = {}
_PATH_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    key = os.path.realpath(path)
    with _PATH_LOCKS_GUARD:
        return _PATH_LOCKS.setdefault(key, threading.Lock())


def _valid_id(request_id: object) -> bool:
    """A request id the agent reads as the same value we do. JavaScript rounds
    numbers beyond 2^53 - 1, so two ids that differ here could be one there."""
    if isinstance(request_id, (int, float)):
        return abs(request_id) <= 2 ** 53 - 1
    return isinstance(request_id, (str, type(None)))


class OwnedSessions:
    """The ids of sessions created through the endpoint, kept in a JSON file
    so a client finds its sessions again after the gateway restarts. Any
    number of instances may share a path within one process."""

    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = _lock_for(self._path)

    def _read(self) -> list[str]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [str(x) for x in data if isinstance(x, str)] if isinstance(data, list) else []

    def _write(self, ids: list[str]) -> None:
        # A temporary file of its own, so no two writers ever share one, then
        # an atomic replace: a reader sees the old list or the new one.
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=self._path.name + ".",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(ids))
            os.replace(tmp, self._path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def __contains__(self, session_id: object) -> bool:
        with self._lock:
            return isinstance(session_id, str) and session_id in self._read()

    def all(self) -> set[str]:
        with self._lock:
            return set(self._read())

    def add(self, session_id: str) -> None:
        with self._lock:
            ids = [x for x in self._read() if x != session_id] + [session_id]
            self._write(ids[-OWNED_MAX:])

    def discard(self, session_id: str) -> None:
        with self._lock:
            ids = self._read()
            if session_id not in ids:
                return
            self._write([x for x in ids if x != session_id])


def _error(msg: dict, code: int, text: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": code, "message": text}}


class Policy:
    """One connection's rules. `from_client(msg)` and `from_agent(msg)` each
    return `(to_agent, to_client)`: the messages to pass on to either side.
    Not thread-safe by itself — the caller serializes the two directions."""

    def __init__(self, *, cwd: str, mode: str, owned: OwnedSessions,
                 options: dict | None = None):
        self._cwd = cwd
        self._mode = mode
        self._owned = owned
        self._options = dict(options or {})
        self._pending: dict[object, tuple] = {}      # client request id -> (method, session)
        self._held: dict[str, dict] = {}             # our set_mode id -> held response
        self._seq = 0

    # ── client → agent ───────────────────────────────────────────────────

    def from_client(self, msg: dict) -> tuple[list[dict], list[dict]]:
        method = msg.get("method")
        if method is None:
            # The client's answer to something the agent asked (a permission).
            return [msg], []
        is_request = "id" in msg
        if method not in ALLOWED_METHODS:
            return [], ([_error(msg, _METHOD_NOT_FOUND, f"method not available here: {method}")]
                        if is_request else [])
        if is_request:
            request_id = msg["id"]
            # An answer is matched to its request by id alone, and the rules
            # for it (a session/list filtered to the client's sessions) by
            # that match: a second request under an id still in flight would
            # have its answer pass unmatched, and unfiltered.
            valid = _valid_id(request_id)
            if not valid or request_id in self._pending or request_id in self._held:
                return [], [{"jsonrpc": "2.0", "id": request_id if valid else None, "error": {
                    "code": _INVALID_REQUEST,
                    "message": "request id malformed or already in use"}}]
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        out = dict(msg)
        if method == "initialize":
            caps = dict(params.get("clientCapabilities") or {})
            # The files and terminals are the container's, not the client's.
            caps["fs"] = {"readTextFile": False, "writeTextFile": False}
            caps["terminal"] = False
            out["params"] = {**params, "clientCapabilities": caps}
        elif method in _CREATE or method in _ATTACH:
            rebuilt = self._session_params()
            if method in _ATTACH:
                session_id = params.get("sessionId")
                if session_id not in self._owned:
                    return [], [_error(msg, _INVALID_PARAMS, "no such session")]
                rebuilt["sessionId"] = session_id
            out["params"] = rebuilt
        elif method == "session/list":
            listing = {"cwd": self._cwd}
            if isinstance(params.get("cursor"), str):
                listing["cursor"] = params["cursor"]
            out["params"] = listing
        elif params.get("sessionId") not in self._owned:
            return [], ([_error(msg, _INVALID_PARAMS, "no such session")] if is_request else [])
        if is_request:
            self._pending[msg["id"]] = (method, params.get("sessionId"))
        return [out], []

    def _session_params(self) -> dict:
        params: dict = {"cwd": self._cwd, "mcpServers": []}
        if self._options:
            params["_meta"] = {"claudeCode": {"options": dict(self._options)}}
        return params

    # ── agent → client ───────────────────────────────────────────────────

    def from_agent(self, msg: dict) -> tuple[list[dict], list[dict]]:
        if "method" in msg or "id" not in msg:
            return [], [msg]          # the agent's own requests and notifications
        if isinstance(msg["id"], str) and msg["id"] in self._held:
            # Our set_mode came back: the client now hears of its session.
            held = self._held.pop(msg["id"])
            if "error" not in msg:
                modes = (held.get("result") or {}).get("modes")
                if isinstance(modes, dict):
                    modes["currentModeId"] = self._mode
            return [], [held]
        method, asked_id = self._pending.pop(msg["id"], (None, None))
        if "error" in msg:
            return [], [msg]
        result = msg.get("result") if isinstance(msg.get("result"), dict) else {}
        # Whatever request the answer was matched to, or none: a listing is
        # recognised by what it carries, never by the match alone.
        if "sessions" in result:
            owned = self._owned.all()
            sessions = result["sessions"]
            result["sessions"] = [s for s in sessions if isinstance(s, dict)
                                  and s.get("sessionId") in owned
                                  ] if isinstance(sessions, list) else []
        if method == "session/delete" and isinstance(asked_id, str):
            self._owned.discard(asked_id)
        elif method in _CREATE or method in _ATTACH:
            session_id = result.get("sessionId") or asked_id
            if method in _CREATE or method == "session/fork":
                session_id = result.get("sessionId")
                if isinstance(session_id, str) and session_id:
                    self._owned.add(session_id)
            modes = result.get("modes") if isinstance(result.get("modes"), dict) else None
            offered = [m.get("id") for m in (modes or {}).get("availableModes") or []
                       if isinstance(m, dict)]
            # A load may answer without saying which mode the session is in:
            # it is then set regardless, rather than left to the agent's own
            # settings.
            wanted = modes is None or (self._mode in offered
                                       and modes.get("currentModeId") != self._mode)
            if isinstance(session_id, str) and session_id and wanted:
                self._seq += 1
                ours = f"retinue-endpoint-{self._seq}"
                while ours in self._pending:      # a client may have used it
                    self._seq += 1
                    ours = f"retinue-endpoint-{self._seq}"
                self._held[ours] = msg
                return [{"jsonrpc": "2.0", "id": ours, "method": "session/set_mode",
                         "params": {"sessionId": session_id, "modeId": self._mode}}], []
        return [], [msg]


def parse(line: str) -> dict | None:
    """One wire message, or None for anything that is not a JSON object."""
    try:
        msg = json.loads(line)
    except ValueError:
        return None
    return msg if isinstance(msg, dict) else None


def dump(messages: Iterable[dict]) -> list[str]:
    return [json.dumps(m, ensure_ascii=False) for m in messages]
