#!/usr/bin/env python3
"""Claude Code sign-in monitor.

The OAuth sign-in that authenticates every Claude Code process in this
deployment dies in two ways: predictably (the refresh token has a fixed
expiry, recorded in the credentials file) and abruptly (a concurrent session
rotates the tokens and the losing side clears the file; when the entrypoint's
backup is then rejected too, the system is unauthenticated). Both used to be
discovered only when someone noticed the agents had gone quiet — days of
silent outage, then an SSH session to re-login from a console. This daemon
closes both gaps:

  * Every CLAUDE_AUTH_MONITOR_INTERVAL seconds (default 300) it classifies the
    credential files via claude_auth.credential_status() — plain file reads,
    no Claude session, no credits, and deliberately **no token refresh of its
    own** (an out-of-band refresh would race the live session's rotation and
    cause the very clobbering it is meant to prevent).
  * A sign-in that is about to expire (default: within CLAUDE_AUTH_WARN_DAYS
    of the refresh token's recorded expiry) opens a dashboard conversation —
    which Web-Pushes the user's devices — pointing at the /claude-auth page,
    where they can re-login from the browser *before* anything breaks.
  * A broken sign-in (credentials gone and the backup already rejected, or
    the refresh token expired) does the same at a higher cadence, since every
    scheduled job and dashboard turn is failing while it lasts.
  * Recovery (a re-login through the page, the console, or `claude` itself)
    is recorded in the same thread *quietly*: no push, no unread badge, and
    an archived thread stays archived. The user who just re-logged in knows
    already; the message is for whoever reads the thread later.

A deployment holds one or two sign-ins (claude_auth.signins()): ``main``,
the shared one every framework process uses, and — when the Claude Code
remote gateway is configured — ``remote``, that gateway's own second login.
Each is watched on its own, with its own incident, thread and copy: a broken
``main`` stops every agent and is critical; a broken ``remote`` only takes
the remote sessions in the Claude app down (the dashboard and the agents keep
working), so it is announced at a lower importance and never rings as
critical.

Deployments that authenticate through a Claude-compatible gateway instead of
OAuth (ANTHROPIC_BASE_URL set, RETINUE_GATEWAY_USES_CLAUDE_OAUTH unset) have
no ``main`` sign-in to monitor; without the remote gateway either, the daemon
detects that and exits, like the messenger gateway monitor does with no
gateways. CLAUDE_AUTH_MONITOR=0 disables it explicitly.

State (per sign-in: current level, open thread id, notification timestamps)
persists in CLAUDE_AUTH_MONITOR_STATE_DIR (default
/root/.retinue/claude-auth-monitor, on the persistent /root volume) so a
container restart — including the restart a re-login itself triggers —
neither re-notifies a known incident nor forgets the thread that carries it.
The file is ``{"signins": {"main": {...}, "remote": {...}}}``; the flat
single-sign-in file of earlier versions is read as the ``main`` entry.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_auth  # noqa: E402
import conversation_notify  # noqa: E402
from conversation_notify import ConversationNotifier  # noqa: E402

LOG = "[claude-auth-monitor]"
# How the sign-in threads present themselves to the dashboard's attention
# model (docs/attention-model.md). A broken sign-in stops every agent, so it
# is declared critical — it rings in every mode, Off included. The advance
# warning is a system alert of high importance that rings where the system
# sphere is admitted and otherwise waits for the next digest.
BROKEN_ATTENTION = {"importance": 5, "sphere": "system", "kind": "system alert", "critical": True}
WARN_ATTENTION = {"importance": 4, "sphere": "system", "kind": "system alert", "lead": "1d"}
# The remote gateway's sign-in: only the remote sessions in the Claude app
# depend on it, so even its outage is never critical, and it stays below the
# ring threshold the dashboard reserves for what stops the whole system.
REMOTE_BROKEN_ATTENTION = {"importance": 3, "sphere": "system", "kind": "system alert"}
REMOTE_WARN_ATTENTION = {"importance": 2, "sphere": "system", "kind": "system alert", "lead": "1d"}


INTERVAL = float(os.environ.get("CLAUDE_AUTH_MONITOR_INTERVAL", "") or "300")
# Consecutive non-ok checks before the user is notified. Claude's own token
# refresh replaces the file atomically, but a rotation-then-restore episode
# passes through transient bad states — two ticks of debounce outlast those.
FAIL_THRESHOLD = int(os.environ.get("CLAUDE_AUTH_MONITOR_FAILURES", "") or "2")
# Reminder cadence while the incident lasts: hours for a broken sign-in
# (everything is failing), a day for a merely expiring one (still working).
REMIND_BROKEN = float(os.environ.get("CLAUDE_AUTH_MONITOR_REMIND_SECONDS", "") or str(6 * 3600))
REMIND_WARN = float(os.environ.get("CLAUDE_AUTH_MONITOR_WARN_REMIND_SECONDS", "") or str(24 * 3600))

STATE_DIR = Path(os.environ.get("CLAUDE_AUTH_MONITOR_STATE_DIR", "")
                 or "/root/.retinue/claude-auth-monitor")
STATE_PATH = STATE_DIR / "state.json"

# Where user-facing links point — same fallback chain as gateway-monitor.py,
# so no new deployment config is needed.
PUBLIC_BASE_URL = os.environ.get("CLAUDE_AUTH_PUBLIC_BASE_URL", "").rstrip("/") \
    or os.environ.get("GATEWAY_MONITOR_PUBLIC_BASE_URL", "").rstrip("/") \
    or os.environ.get("SEND_APPROVAL_BASE_URL", "").rstrip("/") \
    or os.environ.get("CONVERSATION_BASE_URL", "").rstrip("/")


def signin_link(label: str = "the Claude sign-in page") -> str:
    """The re-login target as a Markdown link — never a bare URL or path
    (dashboard conversations render Markdown; see the dashboard-composing
    skill)."""
    return f"[{label}]({PUBLIC_BASE_URL + '/claude-auth' if PUBLIC_BASE_URL else '/claude-auth'})"


def level_of(status: dict) -> str:
    """Reduce a credential_status() dict to ok | warn | broken."""
    state = status.get("state")
    if state == "needs_login":
        return "broken"
    if state in ("expiring", "stale"):
        return "warn"
    return "ok"


# Per sign-in copy. ``subject`` names the sign-in inside a sentence,
# ``impact`` says what a broken one stops, ``after`` what happens once it is
# renewed.
SIGNIN_COPY = {
    claude_auth.MAIN_SIGNIN: {
        "title_broken": "Claude sign-in broken",
        "title_warn": "Claude sign-in expires soon",
        "subject": "the Claude sign-in",
        "of": "the Claude sign-in of the agent system",
        "impact": ("scheduled jobs, dashboard conversations and every agent "
                   "session cannot authenticate until it is renewed"),
        "still_broken": "the agents cannot work",
        "escalated": "the agents cannot authenticate",
        "after": "The agent session restarts itself afterwards.",
        "link": "the Claude sign-in page",
        "broken_attention": BROKEN_ATTENTION,
        "warn_attention": WARN_ATTENTION,
    },
    claude_auth.REMOTE_SIGNIN: {
        "title_broken": "Remote sessions: Claude sign-in broken",
        "title_warn": "Remote sessions: Claude sign-in expires soon",
        "subject": "the remote sessions' Claude sign-in",
        "of": "the Claude sign-in of the remote gateway",
        "impact": ("remote sessions in the Claude app cannot connect until it "
                   "is renewed. The dashboard and the agents are not affected"),
        "still_broken": "remote sessions in the Claude app cannot connect",
        "escalated": "remote sessions in the Claude app cannot connect",
        "after": "Use the remote sessions card there, not the main sign-in.",
        "link": "the Claude sign-in page",
        "broken_attention": REMOTE_BROKEN_ATTENTION,
        "warn_attention": REMOTE_WARN_ATTENTION,
    },
}


def _copy(signin: str) -> dict:
    return SIGNIN_COPY[signin]


def broken_message(reason: str, signin: str = claude_auth.MAIN_SIGNIN) -> str:
    c = _copy(signin)
    return (
        f"{c['of'][0].upper() + c['of'][1:]} is broken — {c['impact']}.\n\n"
        f"{reason}\n\n"
        f"Open {signin_link(c['link'])} to sign in again from this browser (no "
        f"console needed). {c['after']}"
    )


def warn_message(reason: str, signin: str = claude_auth.MAIN_SIGNIN) -> str:
    c = _copy(signin)
    return (
        f"Heads-up: {c['of']} needs attention soon. Everything still works "
        "right now.\n\n"
        f"{reason}\n\n"
        f"Open {signin_link(c['link'])} to renew the sign-in from this browser "
        "at a convenient moment — that avoids the outage entirely."
    )


def reminder_message(level: str, reason: str, since: float, now: float,
                     signin: str = claude_auth.MAIN_SIGNIN) -> str:
    c = _copy(signin)
    hours = max(1, int((now - since) // 3600))
    if level == "broken":
        return (f"Reminder: {c['subject']} is still broken (for about "
                f"{hours} hour(s)); {c['still_broken']}. {reason}\n\n"
                f"Renew it on {signin_link(c['link'])}.")
    return (f"Reminder: {c['subject']} still needs renewal. {reason}\n\n"
            f"Renew it on {signin_link(c['link'])}.")


def change_message(level: str, reason: str, signin: str = claude_auth.MAIN_SIGNIN) -> str:
    c = _copy(signin)
    if level == "broken":
        return (f"The situation escalated: {c['subject']} is now broken and "
                f"{c['escalated']}. {reason}\n\n"
                f"Renew it on {signin_link(c['link'])}.")
    return (f"Update on {c['subject']}: {reason}\n\n"
            f"Renew it on {signin_link(c['link'])}.")


def recovery_message(signin: str = claude_auth.MAIN_SIGNIN) -> str:
    c = _copy(signin)
    return f"{c['subject'][0].upper() + c['subject'][1:]} is healthy again. No further action needed."


class AuthMonitorEngine:
    """Folds one credential_status() verdict per tick into persistent state
    and performs any due notification via the injected notifier. Kept free of
    I/O beyond the notifier, so tests drive it with synthetic statuses.

    One engine watches one sign-in (``signin``, default ``main``), which picks
    its titles, copy and attention; ``state`` is that sign-in's own entry.

    State:
      level       "ok" | "warn" | "broken"   (last *reported* level)
      streak      consecutive non-ok ticks while still officially ok
      since       when the incident began (first non-ok tick of the streak)
      thread_id   dashboard conversation carrying this incident
      notified    the first notice actually reached the backend
      last_notice timestamp of the last message posted for this incident
    """

    def __init__(self, notifier, state: dict | None = None,
                 fail_threshold: int = FAIL_THRESHOLD,
                 remind_broken: float = REMIND_BROKEN,
                 remind_warn: float = REMIND_WARN,
                 signin: str = claude_auth.MAIN_SIGNIN):
        self.signin = signin
        self.copy = _copy(signin)  # KeyError for an unknown sign-in
        self.notifier = notifier
        self.state = state if state is not None else {}
        self.fail_threshold = fail_threshold
        self.remind_broken = remind_broken
        self.remind_warn = remind_warn

    def _open(self, entry: dict, level: str, reason: str, now: float) -> None:
        """Open the incident's thread at `level`."""
        title = self.copy["title_broken" if level == "broken" else "title_warn"]
        message = (broken_message(reason, self.signin) if level == "broken"
                   else warn_message(reason, self.signin))
        thread_id = self.notifier.open_thread(title, message, attention=self._attention(level))
        if thread_id:
            entry.update(thread_id=thread_id, notified=True,
                         last_notice=now, level=level)
        # else: backend unreachable — retry on the next tick

    def _attention(self, level: str) -> dict:
        return self.copy["broken_attention" if level == "broken" else "warn_attention"]

    def step(self, status: dict, now: float | None = None) -> None:
        now = time.time() if now is None else now
        level = level_of(status)
        reason = str(status.get("reason") or "")
        entry = self.state

        if level == "ok":
            if entry.get("level") in ("warn", "broken"):
                if entry.get("notified") and entry.get("thread_id"):
                    self.notifier.append(entry["thread_id"], recovery_message(self.signin),
                                         quiet=True)
                print(f"{LOG} {self.signin} sign-in recovered", flush=True)
            entry.clear()
            entry["level"] = "ok"
            return

        entry["streak"] = int(entry.get("streak", 0)) + 1
        entry.setdefault("since", now)
        if entry.get("level") not in ("warn", "broken"):
            if entry["streak"] < self.fail_threshold:
                return
            print(f"{LOG} {self.signin} sign-in {level.upper()}: {reason}", flush=True)

        if not entry.get("notified"):
            self._open(entry, level, reason, now)
            return

        if level != entry.get("level"):
            # warn → broken (the predicted outage arrived) or broken → warn
            # (partial recovery): say so right away, in the same thread.
            sent = self.notifier.append(entry["thread_id"],
                                        change_message(level, reason, self.signin),
                                        attention=self._attention(level))
            if sent == conversation_notify.DELETED:
                # The user deleted the earlier notice — their answer on that
                # one. A change of severity is news it did not carry (a
                # warning dismissed must not silence the outage it
                # predicted), so it opens a thread of its own.
                self._open(entry, level, reason, now)
            elif sent:
                entry.update(level=level, last_notice=now)
            return

        remind_after = self.remind_broken if level == "broken" else self.remind_warn
        if now - float(entry.get("last_notice", 0)) >= remind_after:
            if self.notifier.append(entry["thread_id"],
                                    reminder_message(level, reason, entry.get("since", now), now,
                                                     self.signin)):
                entry["last_notice"] = now


def migrate_state(data) -> dict:
    """Bring a loaded state file into the per-sign-in shape
    ``{"signins": {name: entry}}``.

    The flat file of the single-sign-in monitor (its keys were the entry's
    own: level, streak, thread_id, …) becomes the ``main`` entry unchanged,
    so an incident open across the upgrade keeps its thread and is neither
    re-announced nor forgotten. It is never read as the ``remote`` entry: that
    sign-in did not exist when the flat file was written.
    """
    if not isinstance(data, dict):
        return {"signins": {}}
    signins = data.get("signins")
    if isinstance(signins, dict):
        return {"signins": {k: v for k, v in signins.items() if isinstance(v, dict)}}
    return {"signins": {claude_auth.MAIN_SIGNIN: data} if data else {}}


def watched_signins() -> dict:
    """The sign-ins to watch, name → credential file: every configured one
    whose credential file is actually in use (``main`` only with OAuth;
    ``remote`` whenever the remote gateway is configured)."""
    return {name: path for name, path in claude_auth.signins().items()
            if claude_auth.signin_uses_oauth(name)}


def not_set_up(signin: str, status: dict, cred_file=None, entry: dict | None = None) -> bool:
    """Whether a sign-in was never made: the remote gateway's, before its
    first login on /claude-auth. That is setup still to do, not an outage:
    the gateway idles and says "no sign-in" on its card, and the monitor
    stays quiet about it. (The main sign-in is exempt: without it nothing
    works, so its absence is always broken.)

    Any trace of a past sign-in counts as set up, so a sign-in that existed
    and was then lost or corrupted is an outage, not setup: a valid
    credential or backup block, the credential file, its backup or its
    sign-in stamp (note_signin) existing at all — even unreadable — or
    monitor state for it (``entry``: written only once it was watched)."""
    if signin != claude_auth.REMOTE_SIGNIN:
        return False
    if status.get("credentials_present") or status.get("backup_present"):
        return False
    if entry:
        return False
    if cred_file is not None:
        cred_file = Path(cred_file)
        traces = (cred_file, cred_file.with_name(cred_file.name + ".bak"),
                  claude_auth.signin_stamp(cred_file))
        if any(path.exists() for path in traces):
            return False
    return True


def tick(engines: dict, signins: dict, status_of=None, now: float | None = None) -> None:
    """One monitor round over every watched sign-in. A sign-in that was never
    made is skipped (see not_set_up), its state left as it was."""
    status_of = status_of or (lambda path: claude_auth.credential_status(cred_file=path))
    for name, engine in engines.items():
        try:
            status = status_of(signins[name])
            if not_set_up(name, status, cred_file=signins[name], entry=engine.state):
                continue
            engine.step(status, now)
        except Exception as exc:  # noqa: BLE001 - one bad tick must not kill the daemon
            print(f"{LOG} {name} tick failed: {exc}\n{traceback.format_exc()}", flush=True)


def build_engines(notifier, state: dict, signins, **kwargs) -> dict:
    """One engine per sign-in, each on its own entry of ``state["signins"]``
    (created when missing), so saving ``state`` saves them all."""
    entries = state.setdefault("signins", {})
    return {name: AuthMonitorEngine(notifier, state=entries.setdefault(name, {}),
                                    signin=name, **kwargs)
            for name in signins}


def _load_state() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return migrate_state(data)


def _save_state(state: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        tmp.replace(STATE_PATH)
    except OSError as exc:
        print(f"{LOG} could not persist state: {exc}", flush=True)


def main() -> None:
    if os.environ.get("CLAUDE_AUTH_MONITOR", "").strip() == "0":
        print(f"{LOG} disabled via CLAUDE_AUTH_MONITOR=0, exiting", flush=True)
        return
    signins = watched_signins()
    if not signins:
        print(f"{LOG} deployment authenticates via a Claude-compatible gateway, "
              f"not OAuth, and runs no remote gateway — nothing to monitor, "
              f"exiting", flush=True)
        return
    if not conversation_notify.DEFAULT_BACKEND_TOKEN:
        print(f"{LOG} CONVERSATION_BACKEND_TOKEN is not set — notifications "
              f"cannot be delivered; monitoring runs log-only", flush=True)
    watching = ", ".join(f"{name} ({path})" for name, path in signins.items())
    print(f"{LOG} watching {watching} every {INTERVAL:.0f}s "
          f"(warn {claude_auth.WARN_DAYS:g} day(s) before sign-in expiry)", flush=True)

    state = _load_state()
    engines = build_engines(ConversationNotifier(log_prefix=LOG), state, signins)
    while True:
        tick(engines, signins)
        _save_state(state)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
