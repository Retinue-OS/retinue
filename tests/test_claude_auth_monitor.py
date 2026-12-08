#!/usr/bin/env python3
"""Checks for the Claude sign-in monitor (scripts/claude-auth-monitor.py).

Drives the incident state machine with synthetic credential_status() verdicts
and a fake notifier — no files, no HTTP, no Claude session.

    python3 tests/test_claude_auth_monitor.py
"""
import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"

sys.path.insert(0, str(SCRIPTS_DIR))
spec = importlib.util.spec_from_file_location(
    "claude_auth_monitor_under_test", SCRIPTS_DIR / "claude-auth-monitor.py")
cam = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cam)


class FakeNotifier:
    def __init__(self, fail=False):
        self.fail = fail
        self.deleted = set()  # thread ids the user deleted (append answers DELETED)
        self.opened = []    # (title, message)
        self.appended = []  # (thread_id, message)
        self.quiet_flags = []  # one per append, in order
        self.attentions = []  # (title or thread_id, attention) per open/append

    def open_thread(self, title, message, attention=None):
        if self.fail:
            return None
        self.opened.append((title, message))
        self.attentions.append((title, attention))
        return f"thread-{len(self.opened)}"

    def append(self, thread_id, message, attention=None, quiet=False):
        if self.fail:
            return False
        if thread_id in self.deleted:
            return cam.conversation_notify.DELETED
        self.appended.append((thread_id, message))
        self.quiet_flags.append(quiet)
        self.attentions.append((thread_id, attention))
        return True


OK = {"state": "ok", "reason": "Signed in."}
EXPIRING = {"state": "expiring", "reason": "The sign-in expires in about 2.0 day(s)."}
BROKEN = {"state": "needs_login", "reason": "A fresh sign-in is required."}
STALE = {"state": "stale", "reason": "The access token has not been refreshed."}


def _engine(notifier=None, **kwargs):
    return cam.AuthMonitorEngine(notifier or FakeNotifier(), state={},
                                 fail_threshold=2, remind_broken=6 * 3600,
                                 remind_warn=24 * 3600, **kwargs)


def test_levels():
    assert cam.level_of(OK) == "ok"
    assert cam.level_of(EXPIRING) == "warn"
    assert cam.level_of(STALE) == "warn"
    assert cam.level_of(BROKEN) == "broken"


def test_single_blip_never_notifies():
    n = FakeNotifier()
    e = _engine(n)
    e.step(BROKEN, now=0)
    e.step(OK, now=60)
    assert n.opened == [] and n.appended == []


def test_debounce_then_notify_broken():
    n = FakeNotifier()
    e = _engine(n)
    e.step(BROKEN, now=0)
    assert n.opened == []
    e.step(BROKEN, now=300)
    assert len(n.opened) == 1
    title, message = n.opened[0]
    assert title == "Claude sign-in broken"
    assert "/claude-auth" in message and "fresh sign-in is required" in message
    # No bare URL: the link is a Markdown label (dashboard renders Markdown).
    assert "](" in message


def test_warning_uses_own_title_and_cadence():
    n = FakeNotifier()
    e = _engine(n)
    e.step(EXPIRING, now=0)
    e.step(EXPIRING, now=300)
    assert n.opened[0][0] == "Claude sign-in expires soon"
    # Below the warn reminder cadence: silent.
    e.step(EXPIRING, now=6 * 3600)
    assert n.appended == []
    # Past it: one reminder in the same thread.
    e.step(EXPIRING, now=25 * 3600)
    assert len(n.appended) == 1 and n.appended[0][0] == "thread-1"


def test_escalation_appends_immediately():
    n = FakeNotifier()
    e = _engine(n)
    e.step(EXPIRING, now=0)
    e.step(EXPIRING, now=300)
    # The predicted outage arrives: same thread, immediate message, and the
    # broken cadence takes over.
    e.step(BROKEN, now=600)
    assert len(n.opened) == 1
    assert len(n.appended) == 1 and "escalated" in n.appended[0][1]
    e.step(BROKEN, now=600 + 7 * 3600)
    assert len(n.appended) == 2 and "Reminder" in n.appended[1][1]
    assert n.quiet_flags == [False, False]


def test_escalation_after_the_warning_was_deleted_opens_a_fresh_thread():
    # The user deleted the "expires soon" notice — their answer on the
    # warning. The outage it predicted is news all the same: it must not
    # vanish into the deleted thread.
    n = FakeNotifier()
    e = _engine(n)
    e.step(EXPIRING, now=0)
    e.step(EXPIRING, now=300)
    assert [t for t, _ in n.opened] == ["Claude sign-in expires soon"]
    n.deleted.add("thread-1")
    e.step(BROKEN, now=600)
    assert [t for t, _ in n.opened] == ["Claude sign-in expires soon", "Claude sign-in broken"]
    assert e.state["thread_id"] == "thread-2" and e.state["level"] == "broken"
    # …and the broken cadence goes on in the new thread.
    e.step(BROKEN, now=600 + 7 * 3600)
    assert n.appended and n.appended[-1][0] == "thread-2"


def test_reminders_into_a_deleted_thread_stay_quiet():
    # Same severity, same subject: a deleted notice stays dismissed.
    n = FakeNotifier()
    e = _engine(n)
    e.step(BROKEN, now=0)
    e.step(BROKEN, now=300)
    n.deleted.add("thread-1")
    e.step(BROKEN, now=300 + 7 * 3600)
    assert len(n.opened) == 1 and n.appended == []


def test_recovery_reports_in_same_thread_and_resets():
    n = FakeNotifier()
    e = _engine(n)
    e.step(BROKEN, now=0)
    e.step(BROKEN, now=300)
    e.step(OK, now=600)
    assert len(n.appended) == 1 and "healthy again" in n.appended[0][1]
    # The all-clear is a record, not news: it must not wake an archived
    # thread or push the user who just fixed it.
    assert n.quiet_flags == [True]
    # A later incident is a new thread with fresh debounce.
    e.step(BROKEN, now=1000)
    assert len(n.opened) == 1
    e.step(BROKEN, now=1300)
    assert len(n.opened) == 2


def test_notify_retries_after_backend_failure():
    n = FakeNotifier(fail=True)
    e = _engine(n)
    e.step(BROKEN, now=0)
    e.step(BROKEN, now=300)
    assert n.opened == []
    n.fail = False
    e.step(BROKEN, now=600)
    assert len(n.opened) == 1


def test_recovery_without_notification_is_silent():
    n = FakeNotifier(fail=True)
    e = _engine(n)
    e.step(BROKEN, now=0)
    e.step(BROKEN, now=300)   # notification could not be delivered
    n.fail = False
    e.step(OK, now=600)       # nothing was ever posted — no recovery message
    assert n.opened == [] and n.appended == []


# ── Two sign-ins: main and the remote gateway's ──────────────────────────────

def test_main_copy_is_unchanged_by_default():
    # The engine without a sign-in name is the main one: same titles and
    # critical attention as the single-sign-in monitor had.
    n = FakeNotifier()
    e = _engine(n)
    e.step(BROKEN, now=0)
    e.step(BROKEN, now=300)
    assert n.opened[0][0] == "Claude sign-in broken"
    assert n.attentions[0][1] == cam.BROKEN_ATTENTION
    assert cam.BROKEN_ATTENTION.get("critical") is True


def test_remote_signin_has_own_copy_and_is_never_critical():
    n = FakeNotifier()
    e = _engine(n, signin="remote")
    e.step(BROKEN, now=0)
    e.step(BROKEN, now=300)
    title, message = n.opened[0]
    assert title != "Claude sign-in broken" and "Remote sessions" in title
    assert "Claude app" in message
    assert "dashboard and the agents are not affected" in message
    assert "/claude-auth" in message and "](" in message
    attention = n.attentions[0][1]
    assert not attention.get("critical")
    assert attention["importance"] < cam.BROKEN_ATTENTION["importance"]
    # Escalation from a warning keeps the remote attention too.
    n2 = FakeNotifier()
    e2 = _engine(n2, signin="remote")
    e2.step(EXPIRING, now=0)
    e2.step(EXPIRING, now=300)
    assert "Remote sessions" in n2.opened[0][0]
    assert n2.attentions[0][1]["importance"] < cam.WARN_ATTENTION["importance"]
    e2.step(BROKEN, now=600)
    assert n2.attentions[-1][1] == cam.REMOTE_BROKEN_ATTENTION
    assert "Claude app" in n2.appended[-1][1]
    e2.step(OK, now=900)
    assert "remote" in n2.appended[-1][1] and "healthy again" in n2.appended[-1][1]


def test_remote_attention_stays_below_the_ring_guard():
    # Only the frontier tier may make anything ring (importance 3.5+ or
    # critical); the remote sign-in's notices never claim that.
    for attention in (cam.REMOTE_BROKEN_ATTENTION, cam.REMOTE_WARN_ATTENTION):
        assert attention["importance"] < 3.5 and not attention.get("critical")


def test_unknown_signin_is_refused():
    try:
        _engine(signin="other")
    except KeyError:
        return
    raise AssertionError("an unknown sign-in must not get an engine")


def test_flat_state_migrates_to_main_with_open_incident():
    # A broken-sign-in incident open across the upgrade: the flat file of the
    # single-sign-in monitor becomes the main entry, and the next tick neither
    # opens a second thread nor re-announces it.
    flat = {"level": "broken", "streak": 3, "since": 0, "thread_id": "thread-7",
            "notified": True, "last_notice": 300}
    state = cam.migrate_state(dict(flat))
    assert state == {"signins": {"main": flat}}
    assert "remote" not in state["signins"]
    n = FakeNotifier()
    engines = cam.build_engines(n, state, ["main", "remote"], fail_threshold=2,
                                remind_broken=6 * 3600, remind_warn=24 * 3600)
    engines["main"].step(BROKEN, now=600)
    engines["remote"].step(OK, now=600)
    assert n.opened == [] and n.appended == []
    # …and recovery still lands in the old thread, quietly.
    engines["main"].step(OK, now=900)
    assert n.appended == [("thread-7", cam.recovery_message("main"))]
    assert n.quiet_flags == [True]
    # The engines write through to the state that is saved.
    assert state["signins"]["main"] == {"level": "ok"}
    assert state["signins"]["remote"] == {"level": "ok"}


def test_migrate_state_shapes():
    assert cam.migrate_state({}) == {"signins": {}}
    assert cam.migrate_state(None) == {"signins": {}}
    assert cam.migrate_state([1, 2]) == {"signins": {}}
    current = {"signins": {"main": {"level": "ok"}, "remote": {"level": "warn"}}}
    assert cam.migrate_state(current) == current
    # A corrupt entry is dropped, not passed to an engine.
    assert cam.migrate_state({"signins": {"main": "x"}}) == {"signins": {}}


def test_signins_are_watched_independently():
    n = FakeNotifier()
    state = cam.migrate_state({})
    engines = cam.build_engines(n, state, ["main", "remote"], fail_threshold=2,
                                remind_broken=6 * 3600, remind_warn=24 * 3600)
    for now in (0, 300):
        engines["main"].step(OK, now=now)
        engines["remote"].step(BROKEN, now=now)
    assert len(n.opened) == 1 and "Remote sessions" in n.opened[0][0]
    assert state["signins"]["main"] == {"level": "ok"}
    assert state["signins"]["remote"]["thread_id"] == "thread-1"
    # Main breaking later gets a thread of its own.
    for now in (600, 900):
        engines["main"].step(BROKEN, now=now)
        engines["remote"].step(BROKEN, now=now)
    assert [t for t, _ in n.opened] == [n.opened[0][0], "Claude sign-in broken"]
    assert state["signins"]["main"]["thread_id"] == "thread-2"


def test_never_signed_in_remote_is_setup_not_an_outage():
    """Enabling the remote gateway before its first login is setup still to
    do: no incident, no reminders — until a sign-in exists and then breaks."""
    n = FakeNotifier()
    state = cam.migrate_state({})
    engines = cam.build_engines(n, state, ["main", "remote"], fail_threshold=2,
                                remind_broken=6 * 3600, remind_warn=24 * 3600)
    never = dict(BROKEN, credentials_present=False, backup_present=False,
                 backup_rejected=False)
    signed_in_main = dict(OK, credentials_present=True, backup_present=True)
    statuses = {"main": signed_in_main, "remote": never}
    paths = {"main": "main", "remote": "remote"}
    for now in range(0, 7 * 24 * 3600, 3600):
        cam.tick(engines, paths, status_of=lambda p: statuses[p], now=now)
    assert n.opened == [] and n.appended == [], (n.opened, n.appended)
    # Main missing entirely is still broken — nothing works without it.
    statuses["main"] = dict(never)
    for now in (0, 300):
        cam.tick(engines, paths, status_of=lambda p: statuses[p], now=now)
    assert [t for t, _ in n.opened] == ["Claude sign-in broken"]
    # Once the remote sign-in existed (a backup is left), losing it is broken.
    statuses["remote"] = dict(BROKEN, credentials_present=False, backup_present=True,
                              backup_rejected=True)
    for now in (600, 900):
        cam.tick(engines, paths, status_of=lambda p: statuses[p], now=now)
    assert [t for t, _ in n.opened] == ["Claude sign-in broken",
                                        "Remote sessions: Claude sign-in broken"]
    assert not cam.not_set_up("main", never)


def test_lost_remote_signin_is_an_outage_not_setup():
    """A remote sign-in that existed and then lost both its credential and
    its backup block (deleted or corrupted) is an outage, not first setup:
    any trace of the past sign-in — a file left (even unreadable), the
    sign-in stamp, or monitor state from earlier rounds — counts."""
    import tempfile
    lost = dict(BROKEN, credentials_present=False, backup_present=False,
                backup_rejected=False)
    with tempfile.TemporaryDirectory() as tmp:
        cred = Path(tmp) / ".credentials.json"
        assert cam.not_set_up("remote", lost, cred_file=cred, entry={})
        # Corrupted credential file: present but no valid OAuth block.
        cred.write_text("{not json", encoding="utf-8")
        assert not cam.not_set_up("remote", lost, cred_file=cred, entry={})
        cred.unlink()
        # Only a corrupted backup left.
        bak = cred.with_name(cred.name + ".bak")
        bak.write_text("{}", encoding="utf-8")
        assert not cam.not_set_up("remote", lost, cred_file=cred, entry={})
        bak.unlink()
        # Both files gone, but the sign-in stamp survives.
        cam.claude_auth.note_signin(cred)
        assert not cam.not_set_up("remote", lost, cred_file=cred, entry={})
        cam.claude_auth.signin_stamp(cred).unlink()
        assert cam.not_set_up("remote", lost, cred_file=cred, entry={})
        # No file traces at all, but the monitor watched it before.
        assert not cam.not_set_up("remote", lost, cred_file=cred, entry={"level": "ok"})

        # End to end: watched while ok, then both files vanish → incident.
        n = FakeNotifier()
        state = cam.migrate_state({})
        engines = cam.build_engines(n, state, ["remote"], fail_threshold=2,
                                    remind_broken=6 * 3600, remind_warn=24 * 3600)
        paths = {"remote": cred}
        status = {"s": dict(OK, credentials_present=True, backup_present=True)}
        cam.tick(engines, paths, status_of=lambda p: status["s"], now=0)
        status["s"] = lost
        for now in (300, 600):
            cam.tick(engines, paths, status_of=lambda p: status["s"], now=now)
        assert [t for t, _ in n.opened] == ["Remote sessions: Claude sign-in broken"], n.opened


def _with_env(env: dict, fn):
    import os
    keys = ("ANTHROPIC_BASE_URL", "RETINUE_GATEWAY_USES_CLAUDE_OAUTH",
            "CLAUDE_REMOTE_GATEWAY_URL", "CLAUDE_REMOTE_GATEWAY_ENABLED")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        for k in keys:
            os.environ.pop(k, None)
        os.environ.update(env)
        return fn()
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_watched_signins_follow_the_deployment():
    # OAuth deployment without the remote gateway: main only.
    assert list(_with_env({}, cam.watched_signins)) == ["main"]
    # Gateway deployment (no OAuth for main) without the remote gateway:
    # nothing — the daemon exits.
    gw = {"ANTHROPIC_BASE_URL": "http://litellm:4000"}
    assert _with_env(gw, cam.watched_signins) == {}
    # Gateway deployment with the remote gateway: the remote sign-in is
    # watched even though main is not — the early exit must not fire.
    both = dict(gw, CLAUDE_REMOTE_GATEWAY_ENABLED="true")
    watched = _with_env(both, cam.watched_signins)
    assert list(watched) == ["remote"]
    assert watched["remote"].name == ".credentials.json"
    assert list(_with_env({"CLAUDE_REMOTE_GATEWAY_ENABLED": "true"},
                          cam.watched_signins)) == ["main", "remote"]


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for test in tests:
        try:
            test()
            print(f"PASS {test.__name__}")
        except Exception as exc:  # noqa: BLE001 - report and continue
            failed += 1
            print(f"FAIL {test.__name__}: {exc!r}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
