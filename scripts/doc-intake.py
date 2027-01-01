#!/usr/bin/env python3
"""Carry out the user's chip on a mailed document that waits
(docs/doc-intake.md).

When the sorting pass finds an invoice or a receipt the intake may not file
on its own, the chat's companion gets Ara's note with chips, each bound to
one mail. The user's tap starts a dashboard turn, which runs:

    doc-intake.py --chat <chat id> --mail <Message-ID> file      # this one
    doc-intake.py --chat <chat id> --mail <Message-ID> approve   # and future ones
    doc-intake.py --chat <chat id> --mail <Message-ID> ignore

`file` drops the mail's documents into the letterbox (the Archivist files
them, through its read-only reader); `approve` also approves the sender's
exact address, so their next verified documents are filed directly. The
gateway takes the call only with the proof of the turn the user started by
tapping that very chip (RETINUE_USER_TURN): it checks the turn runs in this
chat's companion and answers the chip's exact text — never an arrival turn,
a scheduled job, another session, or a user message that merely quotes one.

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
    ap.add_argument("--mail", required=True, metavar="MESSAGE_ID", help="the mail's Message-ID")
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("action", choices=("file", "approve", "ignore"))
    args = ap.parse_args(argv)
    if not TOKEN:
        print("error: CONVERSATION_BACKEND_TOKEN is not set", file=sys.stderr)
        return 2
    body = {"action": args.action, "mail": args.mail}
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
