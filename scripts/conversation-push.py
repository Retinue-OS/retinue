#!/usr/bin/env python3
"""Open a conversation tab in the Retinue dashboard from a retinue agent.

A "conversation tab" is a chat thread with Ara shown on the dashboard. Besides
threads the user starts, an agent can *initiate* one when it hits a decision it
should not make alone — e.g. an RSVP, an ambiguous e-mail, a calendar clash:

    conversation-push.py --title "Party RSVP" "You've got an invitation to Mara's birthday party on Saturday. Shall I confirm you'll attend and add it to your agenda, or politely decline? [[chip: Confirm | Yes, confirm and add it to my agenda.]] · [[chip: Decline | Please decline politely.]]"

Message text is rendered as Markdown in the dashboard; compose it per the
dashboard-composing skill (.claude/skills/dashboard-composing/SKILL.md): a
click-to-fill [[chip: Label | prefill]] for every offered option, linked
PR/issue labels, and no bare URLs — always [label](url).

Use --attach to hand the user a file to download from the thread (e.g. an
e-mail attachment forwarded into the dashboard):

    conversation-push.py --title "Invoice" --attach /tmp/BEL14603717.PDF \
        "Here's the Eier Meier invoice — CHF 57.00. PDF attached to download."

Use --thread to append to a thread that already exists, instead of opening a new
one — so a file lands in the conversation the user is already reading:

    conversation-push.py --thread 42ecb0113a3d48ac87be514cfaf99a7c \
        --attach /tmp/termine.ics "Here are the appointments as an .ics file."

Inside a dashboard thread's own turn, attach a file to the reply you are
writing instead — it lands at the end of that same message, not as a separate
one (no message text, no --thread: the gateway knows the turn):

    conversation-push.py --reply-attach /tmp/chart.png

This lists the file in the turn's manifest (RETINUE_REPLY_ATTACHMENTS_FILE, set
by the gateway for dashboard-thread turns only); the gateway stores it when the
turn ends. Outside such a turn the variable is unset and the call fails — use
--thread <id> --attach there. A reply may be text, files, or both.

Appending this way un-archives the thread, so news filed into an archived thread
is actually seen — unless the thread is *muted*, which is how "archive this and
keep it archived" is expressed. Set the flags (no message) with:

    conversation-push.py --thread 42ecb0113a3d48ac87be514cfaf99a7c --archive --mute

--star / --unstar set the user's own mark (the thread sorts first in its list);
only on the user's word. There is no way to delete a thread from here: that is
the user's act, on the dashboard. A thread the user deleted answers 410 to
every append, flag change or keyed open — reported below, exit status 0,
nothing written. It is their answer on the subject: do not reopen it in a new
thread on your own. A thread the user put in the Bin takes your messages for
six hours (THREAD_BIN_OPEN_HOURS) — the reply to what they asked before
binning it; after that every append, flag change or keyed open answers 409
`closed`, exit status 4, nothing written: news on its subject is a new thread.

Redact one of the user's own messages — on their request, typically the one in
which they dictated a password you then typed (shell-type.py --sensitive). The
replayed transcript shows each user message's id as [message id: …]:

    conversation-push.py --thread 42ecb0113a3d48ac87be514cfaf99a7c \
        --redact-message 3f2a9c1d0b7e

The text becomes "[deleted by request]", for good.

When the user asks Ara to end continuous conversation (the hands-free voice
loop), she switches it off from her side — in a dashboard turn the thread is
the one the user spoke in (RETINUE_THREAD_ID):

    conversation-push.py --end-continuous

Use --context to hand machine-usable context to the Ara sessions that will
later serve this thread, without showing it to the user — canonically the
exact reply command (reply token included) for a proposed messenger reply:

    conversation-push.py --title "WhatsApp von Mara" \
        --context 'Reply via: python3 /workspace/scripts/whatsapp-push.py --reply-to <token> "<text>"' \
        "Neue Nachricht von Mara: … Entwurf-Antwort: … Senden, anpassen oder verwerfen?"

The context is stored on the message and replayed in every later engage of the
thread, so the session acting on the user's approval replies by token instead
of re-resolving the sender's name (which can land on the wrong account).

The thread appears on the dashboard with an unread badge; when the user replies,
Ara picks up the thread (with full context) and carries out what they approve.

**Say how much it matters.** The dashboard's home screen is an attention list
(docs/attention-model.md): every thread carries an importance (0–5), an
optional deadline against a lead time, a sphere and tags, and the gateway
decides from those and the user's focus mode whether the thread rings now, waits
for the next digest, or is merely listed. Declare them, or the thread gets the
mid importance and no deadline — listed, never pushed:

    conversation-push.py --title "Quote for Müller AG" --importance 4 \
        --due 2026-09-04T17:00 --kind "customer request" --sphere customers \
        --tag admin "Draft ready for review; Müller expects it today by 17:00."

    --importance 0–5 · --due ISO date-time or YYYY-MM-DD (17:00 that day)
    --lead 2h|3d|2w (else the kind's default) · --sphere one of the deployment's
    spheres (attention-spheres.py lists them; an unknown one is refused) · --tag
    a further one (repeatable) · --kind "appointment"|"tax filing"|…
    --critical (rings in every mode; declare, never infer) · --actor NAME (parked
    on someone: listed under Waiting, not pushed)

Only the frontier tier may make something ring: from a model session below it,
--critical or an importance of 3.5+ is refused with exit 3 and the advice to
escalate (RETINUE_ESCALATE_FILE), or — where the session cannot escalate —
lowered so the thread waits for the digest (scripts/ring_guard.py).

The reply reports the decision (`attention.delivery`: push / hold / list /
waiting, with the reason and, for a hold, until when) — relay it honestly when
the user would otherwise assume they were notified.

A request that times out has not necessarily failed — the gateway may have
committed the write and lost only the response. Opening a thread is therefore
always keyed (with `--key`, or a throwaway key when none is given) and retried
once, so the retry is handed the thread the first attempt opened instead of
raising a second one. Treat a non-zero exit as "the user has not seen this":
alert, or leave the item for the next run — never re-push a shortened version.

This is the retinue-side client for the gateway's token-gated
`/internal/conversations` endpoint — analogous to signal-push.py for Signal.
The token keeps the endpoint reachable only from in-container agents, not from
the authenticated-but-public dashboard.

Configuration (environment):
    CONVERSATION_BACKEND_URL    default http://localhost:${WEB_GATEWAY_PORT}/internal/conversations
    CONVERSATION_BACKEND_TOKEN  shared secret gating the endpoint (set by the entrypoint)
"""
import argparse
import base64
import json
import mimetypes
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import attention_cli  # noqa: E402
import ring_guard  # noqa: E402

_PORT = os.environ.get("WEB_GATEWAY_PORT", "8080")
DEFAULT_URL = os.environ.get(
    "CONVERSATION_BACKEND_URL", f"http://localhost:{_PORT}/internal/conversations"
)
TOKEN = os.environ.get("CONVERSATION_BACKEND_TOKEN", "").strip()
DEFAULT_TIMEOUT = float(os.environ.get("CONVERSATION_BACKEND_TIMEOUT", "30"))
_THREAD_ID_RE = re.compile(r"[0-9a-f]{32}")


REPLY_MANIFEST_VAR = "RETINUE_REPLY_ATTACHMENTS_FILE"


def _reply_attach(args, defaults: dict) -> int:
    """List files for the current turn's reply in the gateway's manifest.

    No request is made: the gateway reads the manifest once the session ends
    and attaches the files to the reply it appends — so nothing is posted if
    the turn's reply is discarded (an escalated junior turn). Paths are made
    absolute here, since the gateway does not share this process's cwd, and
    checked here too, so a typo fails now rather than silently at turn end."""
    # Any option given besides the paths is refused rather than silently
    # dropped — judged against the parser's defaults, so an option added to
    # the parser later is covered without a list to keep in step.
    given = [f"--{dest.replace('_', '-')}" for dest, default in defaults.items()
             if dest not in ("reply_attach", "message")
             and getattr(args, dest, default) != default]
    if given or args.message.strip():
        what = ", ".join(given) if given else "message text"
        print(f"conversation-push: --reply-attach takes only file paths (got {what}); "
              "your reply's text is your answer itself", file=sys.stderr)
        return 2
    manifest = os.environ.get(REPLY_MANIFEST_VAR, "").strip()
    if not manifest:
        print(f"conversation-push: {REPLY_MANIFEST_VAR} is not set — this is not a "
              "dashboard thread turn; use --thread <id> --attach PATH instead",
              file=sys.stderr)
        return 2
    paths = []
    for spec in args.reply_attach:
        path = Path(spec).expanduser().resolve()
        if not path.is_file():
            print(f"conversation-push: attachment not found: {spec}", file=sys.stderr)
            return 2
        if "\n" in str(path) or "\r" in str(path):
            print(f"conversation-push: unsupported file name: {spec!r}", file=sys.stderr)
            return 2
        paths.append(str(path))
    with open(manifest, "a", encoding="utf-8") as fh:
        fh.write("".join(p + "\n" for p in paths))
    for p in paths:
        print(f"conversation-push: {p} will be attached to your reply")
    return 0


def _redact(args, defaults: dict) -> int:
    """Redact one of the user's messages in --thread, for good — e.g. the one
    in which they dictated a password Ara then typed (scripts/shell-type.py
    --sensitive). Only on the user's own request."""
    given = [f"--{dest.replace('_', '-')}" for dest, default in defaults.items()
             if dest not in ("redact_message", "thread", "url", "timeout")
             and getattr(args, dest, default) != default]
    if given:
        print(f"conversation-push: --redact-message takes only --thread "
              f"(got {', '.join(given)})", file=sys.stderr)
        return 2
    if not args.thread or not _THREAD_ID_RE.fullmatch(args.thread):
        print("conversation-push: --redact-message needs --thread <id>", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[0-9a-f]{12,32}", args.redact_message):
        print(f"conversation-push: not a message id: {args.redact_message}", file=sys.stderr)
        return 2
    if not TOKEN:
        print("conversation-push: CONVERSATION_BACKEND_TOKEN is not set", file=sys.stderr)
        return 2
    url = args.url or f"{DEFAULT_URL.rstrip('/')}/{args.thread}/redact"
    req = urllib.request.Request(
        url, data=json.dumps({"message_id": args.redact_message}).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "X-Conversation-Backend-Token": TOKEN}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=args.timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"conversation-push: HTTP {exc.code}: {detail}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError) as exc:
        print(f"conversation-push: request failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(body, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Open a dashboard conversation tab with the user."
    )
    parser.add_argument("message", nargs="?", default="",
                        help="the message/question to show the user")
    parser.add_argument("--title", help="short tab title (derived from the message if omitted); "
                        "with --thread and no message, renames that thread")
    parser.add_argument("--thread", metavar="ID",
                        help="append to this existing thread instead of opening a new one")
    parser.add_argument("--archive", dest="archived", action="store_true", default=None,
                        help="archive --thread (drop it from the active list)")
    parser.add_argument("--unarchive", dest="archived", action="store_false",
                        help="restore --thread to the active list")
    parser.add_argument("--mute", dest="muted", action="store_true", default=None,
                        help="mute --thread: keep it where it is when news is filed into it")
    parser.add_argument("--unmute", dest="muted", action="store_false",
                        help="unmute --thread")
    parser.add_argument("--star", dest="starred", action="store_true", default=None,
                        help="star --thread (it sorts first in its list) — only when "
                             "the user asks")
    parser.add_argument("--unstar", dest="starred", action="store_false",
                        help="clear --thread's star — only when the user asks")
    parser.add_argument("--end-continuous", dest="end_continuous", action="store_true",
                        help="end continuous conversation (the hands-free voice loop) in "
                             "--thread on every device showing it in the mode — for when "
                             "the user asks Ara to switch it off")
    parser.add_argument("--on-behalf-of", dest="on_behalf_of",
                        help="requester identity that owns the thread (defaults to the dashboard user)")
    parser.add_argument("--agent",
                        help="subagent name to show as the message sender (e.g. Coach), "
                             "when a relay answers on its behalf")
    parser.add_argument("--key", metavar="KEY",
                        help="idempotency key: opening a thread twice under the "
                             "same key reuses the first one instead of creating "
                             "a duplicate, so a re-run of this turn — an "
                             "escalation, a redelivered message — cannot open a "
                             "second thread. For a messenger message, pass the "
                             "thread_key the gateway handed you (in the forwarded "
                             "prompt, or on the drained record) VERBATIM; never "
                             "build one from the channel's own message id, which "
                             "is unique only within a chat and would collide "
                             "across chats and accounts. Otherwise pass any "
                             "identity that names this subject globally and the "
                             "same way every time. New threads only; ignored "
                             "with --thread. Omitting it still opens the thread "
                             "under a throwaway key, so a timed-out attempt "
                             "cannot be retried into a second thread — but that "
                             "key is fresh every run and dedupes nothing across "
                             "runs, which is what a real key is for.")
    parser.add_argument("--context", metavar="TEXT",
                        help="agent-only context stored with the message: replayed to every "
                             "later Ara session in this thread but never rendered to the "
                             "user. Canonical use: the exact reply command (reply token "
                             "included) for a proposed messenger reply, so the session "
                             "acting on the user's approval replies by token instead of "
                             "resolving the sender's name")
    parser.add_argument("--attach", action="append", default=[], metavar="PATH",
                        help="attach a file the user can download from the thread (repeatable)")
    att = parser.add_argument_group("attention", "how much this matters (docs/attention-model.md)")
    att.add_argument("--importance", type=float, metavar="0-5",
                     help="importance 0–5; 4+ is active without a deadline, 2–3 needs one to ring")
    att.add_argument("--due", metavar="WHEN",
                     help="deadline: ISO date-time, or YYYY-MM-DD for 17:00 that day")
    att.add_argument("--lead", metavar="SPAN",
                     help="lead time before the deadline in which it becomes urgent: 90m, 2h, 3d, 2w "
                          "(default: the kind's)")
    att.add_argument("--sphere", metavar="NAME",
                     help="the main sphere, one of the deployment's (attention-spheres.py lists them; an "
                          "unknown one is refused); further ones with --tag — every sphere counts for a mode alike")
    att.add_argument("--tag", action="append", default=[], metavar="NAME",
                     help="a further sphere this also belongs to, from the same list (repeatable)")
    att.add_argument("--kind", metavar="LABEL",
                     help="the kind of item, which supplies the lead-time default: "
                          "\"customer request\", \"invitation\", \"appointment\", \"tax filing\", …")
    att.add_argument("--critical", action="store_true",
                     help="declared critical: rings in every mode, Off included")
    att.add_argument("--actor", metavar="NAME",
                     help="who the thread waits on when not the user (listed under Waiting, not pushed)")
    att.add_argument("--project", metavar="URI",
                     help="the project this thread is about (its URI in the life store): the "
                          "home screen shows the thread in the project's place rather than both, "
                          "and Ara's turns in the thread know the project. New threads only.")
    att.add_argument("--project-title", dest="project_title", metavar="TEXT",
                     help="the project's title, shown with --project")
    parser.add_argument("--redact-message", dest="redact_message", metavar="MSG_ID",
                        help="with --thread: replace one of the user's messages with "
                             "'[deleted by request]' (the id the transcript shows as "
                             "[message id: …]); only on the user's request")
    parser.add_argument("--reply-attach", dest="reply_attach", action="append",
                        default=[], metavar="PATH",
                        help="attach a file to your own reply in the dashboard thread "
                             "this turn answers (repeatable); only inside such a turn, "
                             "and not combinable with any other option")
    parser.add_argument("--url", default=None, help=f"endpoint URL (default {DEFAULT_URL})")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="HTTP timeout in seconds")
    args = parser.parse_args()

    if args.reply_attach:
        return _reply_attach(args, vars(parser.parse_args([])))

    if args.redact_message:
        return _redact(args, vars(parser.parse_args([])))

    message = args.message.strip()
    # --thread with --title and no message is a rename: a flags-only call.
    rename = bool(args.thread and args.title and not message and not args.attach)
    flags_only = (args.archived is not None or args.muted is not None
                  or args.starred is not None or args.end_continuous or rename)
    if not args.thread and args.end_continuous and not args.url:
        # A dashboard turn knows its own thread: the one the user just spoke in.
        args.thread = os.environ.get("RETINUE_THREAD_ID") or None
    if not message and not args.attach and not flags_only:
        print("conversation-push: empty message", file=sys.stderr)
        return 2
    if not TOKEN:
        print("conversation-push: CONVERSATION_BACKEND_TOKEN is not set", file=sys.stderr)
        return 2

    if args.thread and not _THREAD_ID_RE.fullmatch(args.thread):
        print(f"conversation-push: not a thread id: {args.thread}", file=sys.stderr)
        return 2
    if args.thread and args.title and not rename:
        print("conversation-push: --title with --thread renames the thread and cannot be "
              "combined with a message", file=sys.stderr)
        return 2
    # The project link is set when a thread opens; an append would drop it
    # without a word, and the agent would believe the thread linked.
    if (args.thread or flags_only) and (args.project or args.project_title):
        print("conversation-push: --project applies only to a new thread", file=sys.stderr)
        return 2
    if flags_only and not args.thread:
        print("conversation-push: --archive/--mute/--star/--end-continuous need --thread",
              file=sys.stderr)
        return 2
    # Flag changes are their own request; mixing them with a message would make
    # the ordering (does the append wake the thread before or after the mute?)
    # implicit. Send the flags first, then the message.
    if flags_only and (message or args.attach):
        print("conversation-push: --archive/--mute/--star/--end-continuous cannot be combined "
              "with a message",
              file=sys.stderr)
        return 2
    # Context rides with a message; on a flags-only call there is no message
    # to carry it.
    if flags_only and args.context:
        print("conversation-push: --context cannot be combined with --archive/--mute",
              file=sys.stderr)
        return 2

    url = args.url or DEFAULT_URL
    if args.thread and not args.url:
        suffix = "flags" if flags_only else "messages"
        url = f"{DEFAULT_URL.rstrip('/')}/{args.thread}/{suffix}"

    payload: dict = {}
    if flags_only:
        if args.archived is not None:
            payload["archived"] = args.archived
        if args.muted is not None:
            payload["muted"] = args.muted
        if args.starred is not None:
            payload["starred"] = args.starred
        if args.end_continuous:
            payload["continuous_off"] = True
        if rename:
            payload["title"] = args.title
    else:
        payload["message"] = message
        if args.agent:
            payload["agent"] = args.agent
        if args.context:
            payload["context"] = args.context
        # Only a new thread can be deduplicated; appending to a named thread is
        # already addressed by its id. Without a caller-supplied key, open under
        # a throwaway one anyway: it cannot dedupe a later run (it is generated
        # fresh each time), but it makes *this* run's retry-after-timeout land
        # in the thread the first attempt opened.
        if not args.thread:
            payload["key"] = args.key or f"auto:{uuid.uuid4().hex}"
            payload["key_ephemeral"] = not args.key
    if args.title and not flags_only:
        payload["title"] = args.title
    if args.project and not args.thread and not flags_only:
        payload["project"] = args.project
        if args.project_title:
            payload["project_title"] = args.project_title
    attention = {}
    if args.importance is not None and not 0 <= args.importance <= 5:
        print("conversation-push: --importance must be between 0 and 5", file=sys.stderr)
        return 2
    # Only the frontier tier may make something ring (scripts/ring_guard.py).
    stop, args.importance, args.critical = ring_guard.check(
        "conversation-push", args.importance, args.critical)
    if stop is not None:
        return stop
    if args.importance is not None:
        attention["importance"] = args.importance
    if args.due:
        attention["due"] = args.due
    if args.lead:
        attention["lead"] = args.lead
    if args.sphere or args.tag:
        problem = attention_cli.unknown_spheres("conversation-push", args.sphere, args.tag, url)
        if problem:
            print(problem, file=sys.stderr)
            return 2
    if args.sphere:
        attention["sphere"] = args.sphere
    if args.tag:
        attention["tags"] = args.tag
    if args.kind:
        attention["kind"] = args.kind
    if args.critical:
        attention["critical"] = True
    if args.actor:
        attention["actor"] = args.actor
    if attention:
        if flags_only:
            print("conversation-push: attention flags cannot be combined with --archive/--mute",
                  file=sys.stderr)
            return 2
        payload["attention"] = attention
    if args.on_behalf_of:
        payload["on-behalf-of"] = args.on_behalf_of
    if args.attach:
        attachments = []
        for spec in args.attach:
            path = Path(spec)
            if not path.is_file():
                print(f"conversation-push: attachment not found: {spec}", file=sys.stderr)
                return 2
            attachments.append({
                "filename": path.name,
                "content_type": mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                "data": base64.b64encode(path.read_bytes()).decode("ascii"),
            })
        payload["attachments"] = attachments

    data = json.dumps(payload).encode("utf-8")

    def post() -> dict:
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "X-Conversation-Backend-Token": TOKEN,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=args.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    # A timed-out request is not a failed one: the gateway may have committed
    # the write and lost only the response. An agent that reads that as
    # "rejected" retries with less and less content, and the user ends up with
    # several threads of which the last is the poorest — so retry here instead,
    # where a repeat is provably harmless. A keyed open is folded into the
    # thread the first attempt raised, and a flags-only call is idempotent by
    # nature. A bare append has neither guarantee: it reports the ambiguity
    # rather than risking the same message twice.
    idempotent = bool(payload.get("key")) or flags_only
    retried = False
    while True:
        try:
            body = post()
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            if exc.code == 410:
                # Not a failure to retry or alert about: the user deleted the
                # thread, which is their decision on everything it was about.
                print(detail)
                print("conversation-push: the user deleted this thread — nothing was "
                      "written. That is their answer on the subject: do not reopen "
                      "it in a new thread.", file=sys.stderr)
                return 0
            if exc.code == 409 and '"closed": true' in detail:
                # The user binned the thread a while ago (issue #505): nothing
                # was written. Not their answer on the subject, as a delete
                # is — but anything new is a thread of its own.
                print(detail)
                print("conversation-push: the user binned this thread — nothing was "
                      "written. Open a new thread (without --thread) if this is news "
                      "they should see.", file=sys.stderr)
                return 4
            print(f"conversation-push: HTTP {exc.code}: {detail}", file=sys.stderr)
            return 1
        except (urllib.error.URLError, OSError) as exc:
            if idempotent and not retried:
                retried = True
                print(f"conversation-push: request failed ({exc}); retrying once — "
                      "the first attempt may have landed", file=sys.stderr)
                continue
            print(f"conversation-push: request failed: {exc}", file=sys.stderr)
            if not idempotent:
                print("conversation-push: the message may still have been posted — "
                      "check the thread before sending it again", file=sys.stderr)
            return 1

    print(json.dumps(body, ensure_ascii=False))
    if body.get("deduplicated"):
        if retried and payload.get("key_ephemeral"):
            print("conversation-push: the timed-out attempt had landed after all — "
                  "reusing its thread, nothing was posted twice", file=sys.stderr)
        else:
            print("conversation-push: this key already opened a thread — reusing it, "
                  "nothing was posted", file=sys.stderr)
    decision = body.get("attention") or {}
    if decision.get("delivery") and decision["delivery"] != "push":
        until = decision.get("until")
        print("conversation-push: attention — "
              f"{decision['delivery']}" + (f" until {until}" if until else "")
              + f" ({decision.get('level', '')}): {decision.get('reason', '')}. "
              "The user has NOT been notified; the thread is on their list.",
              file=sys.stderr)
    if body.get("push_subscribers") == 0:
        print("conversation-push: warning — no device is subscribed to push; "
              "this thread will only be seen if the dashboard is opened",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
