#!/usr/bin/env python3
"""Carry out the user's chip on a mailed document that waits
(docs/doc-intake.md).

When the sorting pass finds an invoice or a receipt on a mail from a sender
the user has not approved — or an approved sender's document names an IBAN
their earlier ones never did — the chat's companion gets Ara's note with
chips. The user's tap starts a dashboard turn, which runs this:

    doc-intake.py --chat "email:~me@example.org:<root-id>" file
    doc-intake.py --chat "email:~me@example.org:<root-id>" file --approve [--chamber <chamber>]
    doc-intake.py --chat "email:~me@example.org:<root-id>" ignore

`file` drops the waiting documents into the letterbox (the Archivist files
them, through its read-only reader); `--approve` also marks the sender's
contact (`kb:fileDocuments`), creating one in `--chamber` where there is
none, so their next documents are filed directly. The gateway takes the call
only with the proof of a turn the user started (RETINUE_USER_TURN): never from
an arrival turn, a scheduled job or any other session.

Configuration (environment): CHAT_DRAFT_BACKEND_URL,
CONVERSATION_BACKEND_TOKEN, RETINUE_USER_TURN, RETINUE_ARRIVAL_TURN — as
scripts/chat-flags.py.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

_PORT = os.environ.get("WEB_GATEWAY_PORT", "8080")
DEFAULT_URL = os.environ.get("CHAT_DRAFT_BACKEND_URL", f"http://localhost:{_PORT}/internal/chats")
TOKEN = os.environ.get("CONVERSATION_BACKEND_TOKEN", "").strip()
USER_TURN = os.environ.get("RETINUE_USER_TURN", "").strip()
ARRIVAL_TURN = os.environ.get("RETINUE_ARRIVAL_TURN", "").strip()
TIMEOUT = float(os.environ.get("CONVERSATION_BACKEND_TIMEOUT", "60"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="File or ignore a mailed document that waits.")
    ap.add_argument("--chat", required=True, metavar="ID", help="the mail chat's id")
    ap.add_argument("--url", default=DEFAULT_URL)
    sub = ap.add_subparsers(dest="action", required=True)
    f = sub.add_parser("file", help="drop the waiting documents into the letterbox")
    f.add_argument("--approve", action="store_true",
                   help="and file this sender's documents directly from now on")
    f.add_argument("--chamber", help="where to file a new contact for the sender (with --approve)")
    sub.add_parser("ignore", help="file nothing")
    args = ap.parse_args(argv)
    if not TOKEN:
        print("error: CONVERSATION_BACKEND_TOKEN is not set", file=sys.stderr)
        return 2
    body = {"action": args.action}
    if args.action == "file":
        body["approve"] = bool(args.approve)
        if args.chamber:
            body["chamber"] = args.chamber
    headers = {"Content-Type": "application/json", "X-Conversation-Backend-Token": TOKEN}
    if USER_TURN:
        headers["X-User-Turn"] = USER_TURN
    if ARRIVAL_TURN:
        headers["X-Arrival-Turn"] = ARRIVAL_TURN
    url = f"{args.url.rstrip('/')}/{urllib.parse.quote(args.chat, safe='')}/intake"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers,
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            print(resp.read().decode("utf-8", "replace"))
            return 0
    except urllib.error.HTTPError as exc:
        print(exc.read().decode("utf-8", "replace"), file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
