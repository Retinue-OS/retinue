#!/usr/bin/env python3
"""A scripted ACP agent for tests: JSON-RPC over stdio, one message a line.

What it does with a prompt is named by words in the prompt itself:
  "ASK"     request permission for a Bash call first; the reply says which
            option was chosen — a withdrawn question ("cancelled") waits
            for session/cancel and ends the prompt as cancelled
  "ASKWEB"  the same for WebSearch
  "CRASH"   exit in the middle of the turn
Sessions it "knows" are listed in FAKE_ACP_SESSIONS (comma-separated); a
resume of any other id is refused the way the Claude adapter refuses it.
`session/list` names those, the one `session/new` makes and one more
("a-thread-session") that no client of the ACP endpoint may see.
FAKE_ACP_LOG, when set, receives every request as a JSON line."""
import json
import os
import sys

KNOWN = {s for s in os.environ.get("FAKE_ACP_SESSIONS", "").split(",") if s}
LOG = os.environ.get("FAKE_ACP_LOG")
MODES = {"currentModeId": "auto", "availableModes": [
    {"id": "default", "name": "Manual"}, {"id": "acceptEdits", "name": "Accept edits"},
    {"id": "auto", "name": "Auto"}]}
next_request = 1000


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def update(sid, body):
    send({"jsonrpc": "2.0", "method": "session/update",
          "params": {"sessionId": sid, "update": body}})


def read():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    msg = json.loads(line)
    if LOG and "method" in msg:
        with open(LOG, "a") as fh:
            fh.write(json.dumps({"method": msg["method"], "params": msg.get("params"),
                                 "model": os.environ.get("ANTHROPIC_MODEL", ""),
                                 "thread": os.environ.get("RETINUE_THREAD_ID", "")}) + "\n")
    return msg


def ask(sid, tool, command):
    global next_request
    next_request += 1
    send({"jsonrpc": "2.0", "id": next_request, "method": "session/request_permission",
          "params": {"sessionId": sid, "toolCall": {
              "toolCallId": "t1", "name": tool, "title": command, "kind": "execute",
              "rawInput": {"command": command, "description": "what it is for"},
              "_meta": {"claudeCode": {"toolName": tool}}},
              "options": [{"optionId": "allow-once", "name": "Yes", "kind": "allow_once"},
                          {"optionId": "allow-with-updates", "name": "Always", "kind": "allow_always"},
                          {"optionId": "reject", "name": "No", "kind": "reject_once"}]}})
    while True:
        msg = read()
        if msg.get("id") == next_request:
            outcome = (msg.get("result") or {}).get("outcome") or {}
            return outcome.get("optionId") or outcome.get("outcome")


while True:
    msg = read()
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "new-session", "modes": MODES}})
    elif method == "session/resume":
        if params.get("sessionId") in KNOWN:
            send({"jsonrpc": "2.0", "id": mid,
                  "result": {"sessionId": params["sessionId"], "modes": MODES}})
        else:
            send({"jsonrpc": "2.0", "id": mid, "error": {
                "code": -32002, "message": "Resource not found",
                "data": {"sessionId": params.get("sessionId")}}})
    elif method == "session/load":
        # A load answers without naming the session or its mode.
        if params.get("sessionId") in KNOWN or params.get("sessionId") == "new-session":
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        else:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32002, "message": "Resource not found"}})
    elif method == "session/list":
        ids = sorted(KNOWN | {"new-session", "a-thread-session"})
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "sessions": [{"sessionId": i, "cwd": params.get("cwd"), "title": i} for i in ids]}})
    elif method in ("session/set_mode", "session/delete", "logout"):
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif method == "session/prompt":
        sid = params.get("sessionId")
        text = params["prompt"][0]["text"]
        update(sid, {"sessionUpdate": "agent_message_chunk",
                     "content": {"type": "text", "text": "Let me look. "}})
        update(sid, {"sessionUpdate": "tool_call", "toolCallId": "t0", "title": "Terminal"})
        update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": "t0", "title": "ls /tmp"})
        if "CRASH" in text:
            sys.exit(3)
        chosen = ""
        if "ASKWEB" in text:
            chosen = ask(sid, "WebSearch", "weather in Bern")
        elif "ASK" in text:
            chosen = ask(sid, "Bash", "rm -rf /tmp/x")
        if chosen == "cancelled":
            # A withdrawn question comes with session/cancel: the prompt ends.
            while read().get("method") != "session/cancel":
                pass
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "cancelled"}})
            continue
        reply = f"Done ({chosen})." if chosen else "Done."
        for piece in (reply[:3], reply[3:]):
            update(sid, {"sessionUpdate": "agent_message_chunk",
                         "content": {"type": "text", "text": piece}})
        update(sid, {"sessionUpdate": "usage_update", "used": 10, "size": 100,
                     "cost": {"amount": 0.5, "currency": "USD"}})
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn", "_meta": {"quota": {
            "model_usage": [{"model": "small", "token_count": {"outputTokens": 3}},
                            {"model": "big", "token_count": {"outputTokens": 40}}]}}}})
    elif mid is not None:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown"}})
