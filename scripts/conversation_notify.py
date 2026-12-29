#!/usr/bin/env python3
"""Posting to the dashboard-conversation backend from monitor daemons.

The one notification channel that reaches the user without spending Claude
credits and without a working Claude login: the web gateway's token-gated
``/internal/conversations`` endpoint (the same one conversation-push.py uses),
which fans every agent→user turn out as a Web Push notification.

Shared by gateway-monitor.py and claude-auth-monitor.py so the two daemons
cannot drift; callers construct it with defaults read from the environment
(CONVERSATION_BACKEND_URL / CONVERSATION_BACKEND_TOKEN, exported by the
entrypoint to every forked service).
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

_PORT = os.environ.get("WEB_GATEWAY_PORT", "8080")
DEFAULT_BACKEND_URL = os.environ.get(
    "CONVERSATION_BACKEND_URL", f"http://localhost:{_PORT}/internal/conversations"
).rstrip("/")
DEFAULT_BACKEND_TOKEN = os.environ.get("CONVERSATION_BACKEND_TOKEN", "").strip()


# What append() answers when the thread is one the user deleted: truthy, so a
# caller that only asks "did it land?" treats it as handled (no retry on every
# tick), and distinct, so a caller with news the deleted thread did not carry
# can open a thread of its own.
DELETED = "deleted"


class ConversationNotifier:
    """Posts to the dashboard-conversation backend (Web Push fans out there)."""

    def __init__(self, base_url: str = DEFAULT_BACKEND_URL,
                 token: str = DEFAULT_BACKEND_TOKEN, timeout: float = 30.0,
                 log_prefix: str = "[monitor]"):
        self.base_url = base_url
        self.token = token
        self.timeout = timeout
        self.log_prefix = log_prefix

    def _post(self, url: str, payload: dict, missing: dict | None = None) -> dict | None:
        # missing: what a 404 (no such thread) answers; None (a failure) unless
        # the caller says the thread being gone settles its request.
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={
            "Content-Type": "application/json",
            "X-Conversation-Backend-Token": self.token,
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 410:
                # The user deleted the thread: their answer on it, not a
                # failure to retry on every tick. Nothing was written.
                print(f"{self.log_prefix} the user deleted that thread; nothing written",
                      flush=True)
                return {"deleted": True}
            if exc.code == 409:
                try:
                    closed = json.loads(exc.read().decode("utf-8") or "{}").get("closed") is True
                except (ValueError, OSError):
                    closed = False
                if closed:
                    # The user binned the thread (issue #505): like a deleted
                    # one, it takes no more news — the caller opens anew.
                    print(f"{self.log_prefix} the user binned that thread; nothing written",
                          flush=True)
                    return {"deleted": True}
            if exc.code == 404 and missing is not None:
                print(f"{self.log_prefix} that thread is gone; nothing written", flush=True)
                return dict(missing)
            print(f"{self.log_prefix} conversation post failed: {exc}", flush=True)
            return None
        except Exception as exc:  # noqa: BLE001 - callers retry on the next tick
            print(f"{self.log_prefix} conversation post failed: {exc}", flush=True)
            return None

    def open_thread(self, title: str, message: str,
                    attention: dict | None = None) -> str | None:
        """Open a thread; ``attention`` declares how much it matters to the
        dashboard's attention model (importance, sphere, kind, critical — see
        conversation-push.py). Monitors are system alerts: without a
        declaration the model would list the thread and never push it."""
        payload = {"title": title, "message": message}
        if attention:
            payload["attention"] = dict(attention)
        body = self._post(self.base_url, payload)
        return (body or {}).get("id")

    def append(self, thread_id: str, message: str,
               attention: dict | None = None, quiet: bool = False) -> bool | str:
        # quiet: a record, not a request for attention — no unread badge, no
        # Web Push, and the thread stays archived if the user put it there.
        payload: dict = {"message": message}
        if attention:
            payload["attention"] = dict(attention)
        if quiet:
            payload["quiet"] = True
        body = self._post(f"{self.base_url}/{thread_id}/messages", payload)
        if body is not None and body.get("deleted") is True:
            return DELETED
        return body is not None

    def set_flags(self, thread_id: str, **flags) -> dict | str | None:
        """Set a thread's flags (archived, muted, …, and ``unless_starred``:
        leave a thread the user starred where it is). Returns the thread's
        summary, DELETED when the user deleted it or it is gone (404: there
        is nothing left to flag), None when the backend is unreachable or
        refused — the caller retries."""
        body = self._post(f"{self.base_url}/{thread_id}/flags", dict(flags),
                          missing={"deleted": True})
        if body is not None and body.get("deleted") is True:
            return DELETED
        return body
