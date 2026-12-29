#!/usr/bin/env python3
"""The user's rules for the Conversations page: "everything from X goes to
the Shelf / the Bin" (docs/chat-rules.md).

A rule is the user's standing word about a sender, a domain, a contact or a
subject. Ara sets one when the user tells her to ("bin everything from
newsletter@example.org", "shelve every mail with 'your weekly digest' in the
subject"); the user sets one on the Conversations page as well. It is not a
contact instruction: a rule costs no model turn at all — a matching message
goes straight to its place on arrival, rings nothing and is judged by
nobody.

    chat-rules.py list
    chat-rules.py preview --sender newsletter@example.org --target bin
    chat-rules.py add     --sender newsletter@example.org --target bin --apply
    chat-rules.py add     --domain example.org --target shelf
    chat-rules.py add     --contact <id> [--messengers] --target bin
    chat-rules.py add     --subject "weekly digest" --target shelf [--include-protected]
    chat-rules.py add     --sender billing@example.org --subject "reminder" --target shelf
    chat-rules.py remove  r-0123456789ab
    chat-rules.py restore r-0123456789ab

**Preview first.** ``preview`` says how many chats the rule would move now,
with a few examples, and — for a subject or domain rule — how many of those
are chats with people (protected: a one-to-one messenger chat, one the user
wrote in, one with somebody in the address book). Tell the user, and add
``--include-protected`` only when they said those go too. ``add --apply``
moves the matching chats now; without it the rule only acts on what arrives
from now on.

``restore`` brings back to the Desk every chat the rule moved that is still
where it put it. ``remove`` drops the rule and moves nothing back.

**Only on the user's word.** Adding, removing and restoring are the user's
acts: the gateway takes them only from a dashboard thread's turn the user
started (RETINUE_USER_TURN, sent here as ``X-User-Turn``), and refuses an
arrival turn's (RETINUE_ARRIVAL_TURN) and any other session's. ``list`` and
``preview`` read only.

This is the retinue-side client for the gateway's token-gated
``/internal/chats/rules``.

Configuration (environment):
    CHAT_RULES_BACKEND_URL      default http://localhost:${WEB_GATEWAY_PORT}/internal/chats/rules
    CONVERSATION_BACKEND_TOKEN  shared secret gating the endpoint
    RETINUE_USER_TURN           a dashboard thread turn's proof (set by the web gateway)
    RETINUE_ARRIVAL_TURN        an arrival turn's token (set for that turn only; refused)
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

_PORT = os.environ.get("WEB_GATEWAY_PORT", "8080")
DEFAULT_URL = os.environ.get(
    "CHAT_RULES_BACKEND_URL", f"http://localhost:{_PORT}/internal/chats/rules")
TOKEN = os.environ.get("CONVERSATION_BACKEND_TOKEN", "").strip()
ARRIVAL_TURN = os.environ.get("RETINUE_ARRIVAL_TURN", "").strip()
USER_TURN = os.environ.get("RETINUE_USER_TURN", "").strip()
DEFAULT_TIMEOUT = float(os.environ.get("CONVERSATION_BACKEND_TIMEOUT", "60"))


def _request(url: str, body: dict | None, timeout: float) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json", "X-Conversation-Backend-Token": TOKEN}
    if ARRIVAL_TURN:
        headers["X-Arrival-Turn"] = ARRIVAL_TURN
    if USER_TURN:
        headers["X-User-Turn"] = USER_TURN
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"error": raw}


def _rule_body(args) -> dict:
    match: dict = {}
    if args.sender:
        match["sender"] = args.sender
    if args.domain:
        match["domain"] = args.domain
    if args.contact:
        match["contact"] = args.contact
        match["messengers"] = bool(args.messengers)
    if args.subject:
        match["subject"] = args.subject
    body = {"match": match, "target": args.target,
            "include_protected": bool(args.include_protected)}
    if getattr(args, "note", None):
        body["note"] = args.note
    return body


def main() -> int:
    parser = argparse.ArgumentParser(description="The user's rules: everything from X "
                                                 "goes to the Shelf or the Bin.")
    parser.add_argument("--url", default=None, help=f"endpoint (default {DEFAULT_URL})")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="every rule, with how many chats it moved")
    for name, help_text in (("preview", "what a rule would move now (changes nothing)"),
                            ("add", "set a rule — only on the user's word")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--sender", help="an e-mail address or a messenger handle")
        p.add_argument("--domain", help="example.org: every address there and below (mail)")
        p.add_argument("--contact", help="an address-book id: all their e-mail addresses")
        p.add_argument("--messengers", action="store_true",
                       help="with --contact: their messenger chats too")
        p.add_argument("--subject", help="a phrase in a mail's subject (case-insensitive)")
        p.add_argument("--target", required=True, choices=("shelf", "bin"))
        p.add_argument("--include-protected", action="store_true",
                       help="a subject or domain rule also takes chats with people "
                            "(only when the user said so)")
        if name == "add":
            p.add_argument("--apply", action="store_true",
                           help="move the chats it matches now, not only what arrives")
            p.add_argument("--note", help="why, in the user's words")
    for name in ("remove", "restore"):
        p = sub.add_parser(name, help=("drop a rule (moves nothing back)" if name == "remove"
                                       else "bring back to the Desk what the rule moved"))
        p.add_argument("id", help="the rule's id (r-…), from list")
    args = parser.parse_args()

    if not TOKEN:
        print("chat-rules: CONVERSATION_BACKEND_TOKEN is not set", file=sys.stderr)
        return 2
    base = (args.url or DEFAULT_URL).rstrip("/")
    if args.cmd == "list":
        status, answer = _request(base, None, args.timeout)
    elif args.cmd in ("preview", "add"):
        body = _rule_body(args)
        if args.cmd == "add":
            if args.apply:
                body["apply"] = True
            status, answer = _request(base, body, args.timeout)
        else:
            status, answer = _request(base + "/preview", body, args.timeout)
    else:
        action = "delete" if args.cmd == "remove" else "restore"
        status, answer = _request(f"{base}/{urllib.parse.quote(args.id, safe='')}/{action}",
                                  {}, args.timeout)
    if status != 200:
        print(f"chat-rules: HTTP {status}: {answer.get('error') or json.dumps(answer)}",
              file=sys.stderr)
        return 1
    print(json.dumps(answer, ensure_ascii=False, indent=1))
    if args.cmd == "preview" and answer.get("protected_count"):
        print(f"chat-rules: {answer['protected_count']} of the matching chats are with people "
              "(protected); they are left alone unless --include-protected — ask the user.",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
