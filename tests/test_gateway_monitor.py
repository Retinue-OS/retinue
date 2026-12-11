#!/usr/bin/env python3
"""Checks for the messenger-gateway connection monitor.

Exercises the pure parts — health-verdict classification, the per-gateway
outage state machine, and the shared gateway discovery — with a fake notifier;
no gateway service and no HTTP is needed.

    python3 tests/test_gateway_monitor.py
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_monitor():
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(
        "gateway_monitor_under_test", SCRIPTS_DIR / "gateway-monitor.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gm = _load_monitor()


class FakeNotifier:
    """Records notification calls; can be told to fail (backend down)."""

    def __init__(self, fail=False):
        self.fail = fail
        self.opened = []    # (title, message)
        self.appended = []  # (thread_id, message)
        self.quiet_flags = []  # one per append, in order
        self.flagged = []   # (thread_id, flags)
        self.deleted = set()  # thread ids the user deleted (append answers DELETED)
        self.attempts = []  # every append asked for, delivered or not
        self._next_id = 0

    def open_thread(self, title, message, attention=None):
        if self.fail:
            return None
        self.opened.append((title, message))
        self._next_id += 1
        return f"thread{self._next_id}"

    def append(self, thread_id, message, attention=None, quiet=False):
        self.attempts.append(thread_id)
        if self.fail:
            return False
        if thread_id in self.deleted:
            return gm.conversation_notify.DELETED
        self.appended.append((thread_id, message))
        self.quiet_flags.append(quiet)
        return True

    def set_flags(self, thread_id, **flags):
        if self.fail:
            return None
        if thread_id in self.deleted:
            return gm.conversation_notify.DELETED
        self.flagged.append((thread_id, flags))
        return {"id": thread_id}


# ── classify_health ───────────────────────────────────────────────────────────

def test_classify_health():
    # Unreachable gateway → down.
    verdict, reason = gm.classify_health(None, None, error="connection refused")
    assert verdict == "down" and "unreachable" in reason
    # Non-200 → down.
    verdict, reason = gm.classify_health(500, None)
    assert verdict == "down" and "500" in reason
    # Deliberately unconfigured channel → skipped, never an alarm.
    assert gm.classify_health(200, {"configured": False})[0] == "unconfigured"
    # Broken link with a reported reason.
    verdict, reason = gm.classify_health(200, {"configured": True, "connected": False,
                                               "error": "device unlinked"})
    assert verdict == "down" and reason == "device unlinked"
    # Not working, and the gateway says it is not the link: held by its setup.
    verdict, reason = gm.classify_health(200, {"configured": True, "connected": False,
                                               "blocked": "policy", "error": "no policy file"})
    assert (verdict, reason) == ("blocked", "no policy file")
    # (A gateway that names nothing, or says null, is simply down.)
    assert gm.classify_health(200, {"connected": False, "blocked": None})[0] == "down"
    # Healthy link.
    assert gm.classify_health(200, {"configured": True, "connected": True})[0] == "up"
    assert gm.classify_health(200, {"connected": True, "blocked": "policy"})[0] == "up"
    # A gateway that doesn't report link state (older build) counts as up.
    assert gm.classify_health(200, {"status": "ok"})[0] == "up"


# ── MonitorEngine state machine ───────────────────────────────────────────────

def test_debounce_then_notify():
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600)
    e.step("signal", "Signal", "down", "receive failed", now=1000)
    assert n.opened == []  # one bad check is not an outage yet
    e.step("signal", "Signal", "down", "receive failed", now=1060)
    assert len(n.opened) == 1
    title, message = n.opened[0]
    assert "Signal" in title and "disconnected" in title
    assert "/gateways" in message
    assert e.state["signal"]["status"] == "down"
    assert e.state["signal"]["thread_id"] == "thread1"


def test_single_blip_never_notifies():
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600)
    e.step("whatsapp", "WhatsApp", "down", "blip", now=1000)
    e.step("whatsapp", "WhatsApp", "up", None, now=1060)
    e.step("whatsapp", "WhatsApp", "down", "blip", now=1120)
    e.step("whatsapp", "WhatsApp", "up", None, now=1180)
    assert n.opened == [] and n.appended == []
    assert e.state["whatsapp"]["status"] == "up"


def test_recovery_reports_in_same_thread():
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=1, remind_seconds=3600)
    e.step("telegram", "Telegram", "down", "session revoked", now=1000)
    assert len(n.opened) == 1
    e.step("telegram", "Telegram", "up", None, now=1060)
    assert len(n.appended) == 1
    thread_id, message = n.appended[0]
    assert thread_id == "thread1" and "connected again" in message
    # The all-clear is a record, not news: no push, and an archived thread
    # stays archived.
    assert n.quiet_flags == [True]
    # The alert is obsolete: archived for good, unless the user starred it.
    assert n.flagged == [("thread1", {"archived": True, "muted": True,
                                      "unless_starred": True})]
    assert e.state["telegram"]["status"] == "up"
    # The next outage opens a thread of its own.
    e.step("telegram", "Telegram", "down", "session revoked", now=2000)
    assert len(n.opened) == 2 and e.state["telegram"]["thread_id"] == "thread2"


def test_failed_archive_is_retried():
    """A healed outage's thread whose archive call failed is retried on the
    next ticks until it lands; a new outage meanwhile keeps the marker and
    its own thread stays out of it until it heals too."""
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=1, remind_seconds=3600)
    e.step("signal", "Signal", "down", "lost", now=1000)
    calls = []
    answers = iter([None, None])   # the first two archive calls fail

    def flaky(thread_id, **flags):
        calls.append(thread_id)
        result = next(answers, {"id": thread_id})
        if result is not None:
            n.flagged.append((thread_id, flags))
        return result

    n.set_flags = flaky
    e.step("signal", "Signal", "up", None, now=1060)
    assert calls == ["thread1"] and n.flagged == []
    assert e.state["signal"]["status"] == "up"
    assert e.state["signal"]["cleanup"] == ["thread1"]
    # A new outage meanwhile: the retry fails again, the marker survives and
    # names only the healed thread.
    e.step("signal", "Signal", "down", "lost", now=1120)
    assert e.state["signal"]["thread_id"] == "thread2"
    assert e.state["signal"]["cleanup"] == ["thread1"]
    assert calls == ["thread1", "thread1"] and n.flagged == []
    # The next tick archives the old thread; the open outage's is untouched.
    e.step("signal", "Signal", "down", "lost", now=1180)
    assert n.flagged == [("thread1", {"archived": True, "muted": True,
                                      "unless_starred": True})]
    assert "cleanup" not in e.state["signal"]
    # When the second outage heals, its own thread is archived.
    e.step("signal", "Signal", "up", None, now=1240)
    assert [tid for tid, _ in n.flagged] == ["thread1", "thread2"]
    assert "cleanup" not in e.state["signal"]


def test_gone_thread_ends_the_cleanup():
    """A thread the user deleted (or that is gone) needs no archiving."""
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=1, remind_seconds=3600)
    e.step("signal", "Signal", "down", "lost", now=1000)
    n.set_flags = lambda thread_id, **flags: gm.conversation_notify.DELETED
    e.step("signal", "Signal", "up", None, now=1060)
    assert "cleanup" not in e.state["signal"]


def test_blip_below_default_threshold_never_notifies():
    """At the default debounce a link that heals within a few minutes never
    reaches the user."""
    n = FakeNotifier()
    e = gm.MonitorEngine(n, remind_seconds=3600)
    assert gm.FAIL_THRESHOLD >= 5
    for i in range(gm.FAIL_THRESHOLD - 1):
        e.step("signal", "Signal", "down", "connection lost", now=1000 + 60 * i)
    e.step("signal", "Signal", "up", None, now=1000 + 60 * gm.FAIL_THRESHOLD)
    assert n.opened == [] and n.appended == [] and n.flagged == []


def test_reminder_cadence():
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=1, remind_seconds=3600)
    e.step("signal", "Signal", "down", "x", now=1000)
    # Still down but before the remind interval — no second message.
    e.step("signal", "Signal", "down", "x", now=1060)
    assert n.appended == []
    # Past the interval — one reminder, in the incident thread.
    e.step("signal", "Signal", "down", "x", now=1000 + 3700)
    assert len(n.appended) == 1
    assert n.appended[0][0] == "thread1" and "still disconnected" in n.appended[0][1]
    assert n.quiet_flags == [False]
    # And not again right away.
    e.step("signal", "Signal", "down", "x", now=1000 + 3760)
    assert len(n.appended) == 1


def test_notify_retries_after_backend_failure():
    n = FakeNotifier(fail=True)
    e = gm.MonitorEngine(n, fail_threshold=1, remind_seconds=3600)
    e.step("signal", "Signal", "down", "x", now=1000)
    assert e.state["signal"]["status"] == "down"
    assert not e.state["signal"].get("notified")
    n.fail = False  # backend comes back — next tick delivers the notice
    e.step("signal", "Signal", "down", "x", now=1060)
    assert len(n.opened) == 1
    assert e.state["signal"]["notified"] is True


def test_unconfigured_is_skipped():
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=1, remind_seconds=3600)
    e.step("telegram", "Telegram", "unconfigured", None, now=1000)
    assert n.opened == [] and "telegram" not in e.state


# ── Shared gateway discovery ──────────────────────────────────────────────────

def test_channel_gateway_discovery():
    import messenger_gateways
    for key in ("SIGNAL_GATEWAY_BASE_URL", "WHATSAPP_GATEWAY_BASE_URL",
                "TELEGRAM_GATEWAY_BASE_URL", "MAIL_GATEWAY_BASE_URL", "MESSENGER_GATEWAYS",
                "SIGNAL_GATEWAY_TOKEN"):
        os.environ.pop(key, None)
    os.environ["SIGNAL_GATEWAY_BASE_URL"] = "http://signal-gateway:8090"
    os.environ["SIGNAL_GATEWAY_TOKEN"] = "s3cret"
    os.environ["MESSENGER_GATEWAYS"] = json.dumps([
        {"base_url": "http://signal-gateway-personal:8090", "label": "Signal (personal)"},
        {"base_url": "http://mail-gateway-ari:8096", "label": "E-mail (Ari)",
         "channel": " Email "},
        {"base_url": "http://odd-gateway:1", "channel": 7},  # kept; its channel is not
        {"base_url": ""},           # skipped: no base_url
        "not-an-object",            # skipped: malformed
    ])
    registry = messenger_gateways.channel_gateways("[test]")
    assert set(registry) == {"signal-gateway", "signal-gateway-personal",
                             "mail-gateway-ari", "odd-gateway"}
    assert registry["signal-gateway"]["token"] == "s3cret"
    assert registry["signal-gateway-personal"]["label"] == "Signal (personal)"
    # Every entry carries its channel: a built-in its own, an extra what it
    # declares (normalized), and None when it declares nothing usable — the
    # registry does not guess one from the name.
    assert all("channel" in gw for gw in registry.values()), registry
    assert registry["signal-gateway"]["channel"] == "signal"
    assert registry["signal-gateway-personal"]["channel"] is None
    assert registry["mail-gateway-ari"]["channel"] == "email"
    assert registry["odd-gateway"]["channel"] is None
    # The slug is the service hostname, verbatim — the same name a gateway sees
    # in the Host header of a /send request, so approval links match registry
    # keys with no slug configuration.
    assert messenger_gateways.slug_from_base_url("http://whatsapp-gateway:8092") == "whatsapp-gateway"
    assert messenger_gateways.slug_from_base_url("http://signal-gateway-personal:8090") == "signal-gateway-personal"
    # resolve(): exact keys win; legacy shortened slugs from pre-upgrade links
    # ("signal", "signal-personal") still find their gateway; junk resolves to
    # (None, None) so e-mail account segments fall through untouched.
    assert messenger_gateways.resolve(registry, "signal-gateway")[0] == "signal-gateway"
    assert messenger_gateways.resolve(registry, "signal") == ("signal-gateway", registry["signal-gateway"])
    assert messenger_gateways.resolve(registry, "signal-personal")[0] == "signal-gateway-personal"
    assert messenger_gateways.resolve(registry, "nope") == (None, None)
    for key in ("SIGNAL_GATEWAY_BASE_URL", "SIGNAL_GATEWAY_TOKEN", "MESSENGER_GATEWAYS"):
        os.environ.pop(key, None)


def test_builtin_channels_filter():
    import messenger_gateways
    keys = ("SIGNAL_GATEWAY_BASE_URL", "WHATSAPP_GATEWAY_BASE_URL",
            "TELEGRAM_GATEWAY_BASE_URL", "MAIL_GATEWAY_BASE_URL", "MESSENGER_GATEWAYS",
            "MESSENGER_BUILTIN_CHANNELS")
    for key in keys:
        os.environ.pop(key, None)
    os.environ["SIGNAL_GATEWAY_BASE_URL"] = "http://signal-gateway:8090"
    os.environ["WHATSAPP_GATEWAY_BASE_URL"] = "http://whatsapp-gateway:8092"
    os.environ["TELEGRAM_GATEWAY_BASE_URL"] = "http://telegram-gateway:8093"
    try:
        # Unset: all three base URLs enrol, exactly today's behaviour.
        assert set(messenger_gateways.channel_gateways("[test]")) == {
            "signal-gateway", "whatsapp-gateway", "telegram-gateway",
        }
        # A deployment naming only the channels it actually runs drops the
        # rest, even though their *_GATEWAY_BASE_URL is still wired (as
        # docker-compose.yml always wires all three) — the case of a
        # container that was never started at all, not merely unpaired.
        os.environ["MESSENGER_BUILTIN_CHANNELS"] = "signal"
        assert set(messenger_gateways.channel_gateways("[test]")) == {"signal-gateway"}
        # Empty string: none of the built-ins enrol.
        os.environ["MESSENGER_BUILTIN_CHANNELS"] = ""
        assert messenger_gateways.channel_gateways("[test]") == {}
    finally:
        for key in keys:
            os.environ.pop(key, None)


def test_sms_enrols_only_with_its_base_url():
    """SMS is opt-in: the base compose never sets SMS_GATEWAY_BASE_URL, so an
    unset channel list must not drag a never-started sms-gateway into the
    monitor (which would report it as an outage on every boot)."""
    import messenger_gateways
    keys = ("SIGNAL_GATEWAY_BASE_URL", "WHATSAPP_GATEWAY_BASE_URL",
            "TELEGRAM_GATEWAY_BASE_URL", "SMS_GATEWAY_BASE_URL", "MAIL_GATEWAY_BASE_URL",
            "SMS_GATEWAY_TOKEN", "MESSENGER_GATEWAYS", "MESSENGER_BUILTIN_CHANNELS")
    for key in keys:
        os.environ.pop(key, None)
    os.environ["SIGNAL_GATEWAY_BASE_URL"] = "http://signal-gateway:8090"
    try:
        assert set(messenger_gateways.channel_gateways("[test]")) == {"signal-gateway"}
        os.environ["SMS_GATEWAY_BASE_URL"] = "http://sms-gateway:8095"
        os.environ["SMS_GATEWAY_TOKEN"] = "t"
        registry = messenger_gateways.channel_gateways("[test]")
        assert set(registry) == {"signal-gateway", "sms-gateway"}
        assert registry["sms-gateway"] == {
            "base_url": "http://sms-gateway:8095", "token": "t", "label": "SMS",
            "channel": "sms"}
        # An explicit channel list still has the final say.
        os.environ["MESSENGER_BUILTIN_CHANNELS"] = "signal"
        assert set(messenger_gateways.channel_gateways("[test]")) == {"signal-gateway"}
        os.environ["MESSENGER_BUILTIN_CHANNELS"] = "signal,sms"
        assert set(messenger_gateways.channel_gateways("[test]")) == {
            "signal-gateway", "sms-gateway"}
    finally:
        for key in keys:
            os.environ.pop(key, None)


def test_mail_enrols_only_with_its_base_url():
    """E-mail is a built-in channel whose gateway is the mail gateway: its
    variables are MAIL_*, its slug is the service name, and its entry says
    "email" because neither the slug nor the label does."""
    import messenger_gateways
    keys = ("SIGNAL_GATEWAY_BASE_URL", "WHATSAPP_GATEWAY_BASE_URL",
            "TELEGRAM_GATEWAY_BASE_URL", "SMS_GATEWAY_BASE_URL", "MAIL_GATEWAY_BASE_URL",
            "MAIL_GATEWAY_TOKEN", "EMAIL_GATEWAY_BASE_URL", "MESSENGER_GATEWAYS",
            "MESSENGER_BUILTIN_CHANNELS")
    for key in keys:
        os.environ.pop(key, None)
    try:
        assert "email" in messenger_gateways.BUILTIN_CHANNELS
        # Named after the channel is not how this one enrols.
        os.environ["EMAIL_GATEWAY_BASE_URL"] = "http://email-gateway:8096"
        assert messenger_gateways.channel_gateways("[test]") == {}
        os.environ["MAIL_GATEWAY_BASE_URL"] = "http://mail-gateway:8096/"
        os.environ["MAIL_GATEWAY_TOKEN"] = " m "
        registry = messenger_gateways.channel_gateways("[test]")
        assert registry == {"mail-gateway": {
            "base_url": "http://mail-gateway:8096", "token": "m", "label": "E-mail",
            "channel": "email"}}, registry
        # The channel list has the final say, by the channel's name.
        os.environ["MESSENGER_BUILTIN_CHANNELS"] = "signal"
        assert messenger_gateways.channel_gateways("[test]") == {}
        os.environ["MESSENGER_BUILTIN_CHANNELS"] = "signal,email"
        assert set(messenger_gateways.channel_gateways("[test]")) == {"mail-gateway"}
    finally:
        for key in keys:
            os.environ.pop(key, None)


def test_a_mail_gateway_not_opted_in_is_never_an_outage():
    """The mail gateway's opt-ins — MAIL_GATEWAY_TOKEN set, `email` in a
    pinned MESSENGER_BUILTIN_CHANNELS — leave a running container that
    mirrors nothing and says why on /health with configured: false. An
    upgrade that sets neither must not open a "disconnected" thread that
    blames the mail server, however long it idles."""
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=1, remind_seconds=1)
    for error in ("MAIL_GATEWAY_TOKEN is not set",
                  "the email channel is not in MESSENGER_BUILTIN_CHANNELS"):
        body = {"status": "ok", "configured": False, "connected": False,
                "mode": "inbox", "error": error}
        verdict, reason = gm.classify_health(200, body)
        assert (verdict, reason) == ("unconfigured", None), (verdict, reason)
        for now in (1000, 2000, 90000):
            e.step("mail-gateway", "E-mail", verdict, reason, now=now, channel="email")
    assert n.opened == [] and n.appended == [] and "mail-gateway" not in e.state


# ── Wording follows the channel ───────────────────────────────────────────────

_PAIRING_WORDS = ("re-pair", "QR", "phone", "messenger")


def test_mail_notices_never_talk_about_pairing():
    """A mail gateway is down because the IMAP server refused or is out of
    reach. Every notice for it must say that, and none may send the user to
    re-pair a phone or scan a code that does not exist."""
    notices = [
        gm.outage_message("E-mail", "IMAP login failed", since=1000, channel="email"),
        gm.reminder_message("E-mail", 1000, channel="email"),
        gm.recovery_message("E-mail", channel="email"),
    ]
    for text in notices:
        for word in _PAIRING_WORDS:
            assert word.lower() not in text.lower(), (word, text)
    assert "mail server" in notices[0] and "login" in notices[0], notices[0]
    assert "IMAP login failed" in notices[0]
    assert "/gateways)" in notices[0] and "/gateways)" in notices[1]
    # The channel is matched as the registry states it, case and all.
    assert gm.outage_message("E-mail", None, channel=" Email ") == \
        gm.outage_message("E-mail", None, channel="email")


_IMAP_WORDS = ("mail server", "login", "password", "provider", "lost its connection",
               "disconnected", "connected again")


def test_a_mail_gateway_waiting_for_its_setup_is_not_an_imap_outage():
    """The mail gateway's mirror does not start without the e-mail policy
    file, which the retinue side places. While it waits its mailbox is
    reachable: /health says ``connected: false`` with ``blocked: "policy"``
    and what to check. The notices must say that — in the gateway's words —
    and must not send the user to an app password or the provider's status
    page; the reminders carry the reason too."""
    reason = ("the mirror is waiting for the e-mail policy: there is no e-mail policy file "
              "at /inbound/policy/email-policy.nt yet — check the retinue container's "
              "start log")
    body = {"status": "ok", "configured": True, "connected": False, "mode": "inbox",
            "blocked": "policy", "error": reason}
    verdict, said = gm.classify_health(200, body)
    assert (verdict, said) == ("blocked", reason)
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600)
    e.step("mail-gateway", "E-mail", verdict, said, now=1000, channel="email")
    assert n.opened == []                       # debounced like any bad check
    e.step("mail-gateway", "E-mail", verdict, said, now=1060, channel="email")
    e.step("mail-gateway", "E-mail", verdict, said, now=1060 + 3700, channel="email")
    e.step("mail-gateway", "E-mail", "up", None, now=1060 + 3800, channel="email")
    (title, outage), = n.opened
    assert title == "E-mail gateway waiting for its setup", title
    texts = [title, outage] + [m for _t, m in n.appended]
    assert len(texts) == 4, texts
    for text in texts:
        for word in _IMAP_WORDS + _PAIRING_WORDS:
            assert word.lower() not in text.lower(), (word, text)
    # The notice and the reminder both say what the gateway reports, and
    # that the chats are missing mail meanwhile.
    assert reason in outage and reason in texts[2], texts
    assert "waiting for its setup" in outage and "still waiting for its setup" in texts[2]
    assert "NOT reaching the chats" in outage and "/gateways)" in outage
    assert "/gateways)" in texts[2] and texts[3].startswith("The E-mail gateway is running again")
    assert n.quiet_flags == [False, True]
    # A messenger that reported it would be worded as held too, not as unlinked.
    text = gm.outage_message("Signal", "waiting for X", channel="signal", blocked=True)
    assert "waiting for its setup" in text and "QR" not in text and "waiting for X" in text


def test_a_setup_wait_that_turns_into_an_outage_is_told_when_it_does():
    """One incident, two faults: the mail gateway waits for its policy file,
    the thread says "waiting for its setup — its connection is fine", and
    then the app password is revoked. That is news — the open thread is now
    wrong — and must not wait six hours for a reminder that names no reason."""
    waiting = "the mirror is waiting for the e-mail policy: there is no e-mail policy file"
    refused = "IMAP login failed for me@example.org: [AUTHENTICATIONFAILED]"
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=6 * 3600)
    for now in (1000, 1060):
        e.step("mail-gateway", "E-mail", "blocked", waiting, now=now, channel="email")
    assert [title for title, _m in n.opened] == ["E-mail gateway waiting for its setup"]
    # The login fails: seen once it may be a restart, seen twice it is told —
    # in the same thread, as an outage of the mailbox, with the reason, and
    # loud like the first notice.
    e.step("mail-gateway", "E-mail", "down", refused, now=1120, channel="email")
    assert n.appended == []
    e.step("mail-gateway", "E-mail", "down", refused, now=1180, channel="email")
    assert len(n.opened) == 1 and len(n.appended) == 1, n.appended
    thread, text = n.appended[0]
    assert thread == "thread1" and n.quiet_flags == [False]
    assert "has lost its connection" in text and refused in text and "mail server" in text
    assert "waiting for its setup" not in text and "/gateways)" in text
    # Told once: the next checks say nothing, and the reminder comes a whole
    # interval after the news, counted from when the outage turned.
    e.step("mail-gateway", "E-mail", "down", refused, now=1240, channel="email")
    e.step("mail-gateway", "E-mail", "down", refused, now=1180 + 6 * 3600 - 60, channel="email")
    assert len(n.appended) == 1
    e.step("mail-gateway", "E-mail", "down", refused, now=1180 + 6 * 3600, channel="email")
    assert len(n.appended) == 2 and "still disconnected" in n.appended[1][1]
    assert e.state["mail-gateway"]["since"] == 1120
    # And the other way round: the password is put right, the file is still
    # missing — the thread says so, and the recovery is worded by what was
    # last told.
    for now in (30000, 30060):
        e.step("mail-gateway", "E-mail", "blocked", waiting, now=now, channel="email")
    assert len(n.appended) == 3 and "waiting for its setup" in n.appended[2][1]
    assert waiting in n.appended[2][1] and "mail server" not in n.appended[2][1]
    e.step("mail-gateway", "E-mail", "up", None, now=30120, channel="email")
    assert "running again" in n.appended[3][1] and n.quiet_flags == [False, False, False, True]
    assert len(n.opened) == 1 and {t for t, _m in n.appended} == {"thread1"}

    # One odd check is no news (a gateway that restarts answers "unreachable"
    # once), and neither delays the reminder of what is still the case …
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600)
    for now in (1000, 1060):
        e.step("mail-gateway", "E-mail", "blocked", waiting, now=now, channel="email")
    e.step("mail-gateway", "E-mail", "down", "gateway unreachable: refused", now=1120,
           channel="email")
    e.step("mail-gateway", "E-mail", "blocked", waiting, now=1180, channel="email")
    assert n.appended == [] and "turning" not in e.state["mail-gateway"]
    e.step("mail-gateway", "E-mail", "blocked", waiting, now=1060 + 3600, channel="email")
    assert len(n.appended) == 1 and "still waiting for its setup" in n.appended[0][1]
    # … and a notice the backend did not take is tried again, not dropped.
    n.fail = True
    for now in (9000, 9060, 9120):
        e.step("mail-gateway", "E-mail", "down", refused, now=now, channel="email")
    assert len(n.appended) == 1 and e.state["mail-gateway"]["told"] == "blocked"
    n.fail = False
    e.step("mail-gateway", "E-mail", "down", refused, now=9180, channel="email")
    assert len(n.appended) == 2 and "has lost its connection" in n.appended[1][1]
    assert e.state["mail-gateway"]["told"] == "down"


def test_a_mail_gateway_at_fault_itself_is_neither_an_imap_outage_nor_a_setup_wait():
    """The mail mirror that cannot read or write mail (a broken reader, a
    corrupt index, a full disk) reports ``connected: false`` with ``blocked:
    "mirror"``: the mailbox answers and nothing is missing from the setup.
    The notices say that, with the gateway's reason — and send nobody to an
    app password or a start log."""
    reason = ("the mirror stopped on an internal error: the mail at 'INBOX' UID 7 could not "
              "be written (TypeError: a writer bug)")
    body = {"status": "ok", "configured": True, "connected": False, "mode": "inbox",
            "blocked": "mirror", "error": reason}
    verdict, said = gm.classify_health(200, body)
    assert (verdict, said) == ("faulty", reason)
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600)
    for now in (1000, 1060, 1060 + 3700):
        e.step("mail-gateway", "E-mail", verdict, said, now=now, channel="email")
    e.step("mail-gateway", "E-mail", "up", None, now=1060 + 3800, channel="email")
    (title, outage), = n.opened
    assert title == "E-mail gateway stopped on a fault of its own", title
    texts = [title, outage] + [m for _t, m in n.appended]
    assert len(texts) == 4, texts
    for text in texts:
        for word in _IMAP_WORDS + _PAIRING_WORDS + ("waiting for its setup",):
            assert word.lower() not in text.lower(), (word, text)
    assert reason in outage and reason in texts[2], texts
    assert "stopped on a fault of its own" in outage and "NOT reaching the chats" in outage
    assert "still stopped on a fault of its own" in texts[2] and "/gateways)" in texts[2]
    assert texts[3].startswith("The E-mail gateway is running again")
    # Any other word in ``blocked`` is a wait for the setup, as before.
    assert gm.classify_health(200, dict(body, blocked="policy"))[0] == "blocked"


def test_mail_the_gateway_cannot_read_is_a_notice_and_no_outage():
    """The mail gateway counts on /health the mail it could not read and
    shows as placeholders — and stays ``connected``: one such mail is the
    mail's own doing. But a reader that broke turns a tenth of the arriving
    mail into placeholders the same way, and nothing read the count: the
    monitor stayed green. A run of them is told — as a notice in a thread of
    its own, in words that report no outage, and not once a minute."""
    def health(standing, made, **why):
        return {"status": "ok", "configured": True, "connected": True, "mode": "inbox",
                "placeholders": {"standing": standing, "made": made,
                                 "why": {key.replace("_", " "): n for key, n in why.items()}}}

    body = health(7, 9, took_too_long_to_read=6, RecursionError=3)
    assert gm.classify_health(200, body) == ("up", None)
    assert gm.unread_mail(body) == {"standing": 7, "made": 9, "why": {
        "took too long to read": 6, "RecursionError": 3}, "lost": 0}
    # A gateway that says nothing of the kind, or nothing that can be read.
    for other in ({"connected": True}, None, {"placeholders": "many"},
                  {"placeholders": {"standing": "x"}}):
        assert gm.unread_mail(other) is None, other
    assert gm.unread_mail({"placeholders": {"standing": 2}}) == {
        "standing": 2, "made": 0, "why": {}, "lost": 0}

    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600, unread_step=5)

    def check(now, standing, made, **why):
        e.step("mail-gateway", "E-mail", "up", None, now=now, channel="email",
               unread=gm.unread_mail(health(standing, made, **why)))

    # A mail now and then is no news.
    check(1000, 0, 0)
    check(1060, 4, 4, RecursionError=4)
    assert n.opened == [] and e.state["mail-gateway"]["status"] == "up"
    # A run of them is: told once, with the count and the reasons.
    check(1120, 7, 9, took_too_long_to_read=6, RecursionError=3)
    (title, notice), = n.opened
    assert title == "E-mail gateway cannot read some mail", title
    assert "7 mail(s)" in notice and "9 made since" in notice
    assert "took too long to read (6); RecursionError (3)" in notice
    assert "Nothing is lost" in notice and "/gateways)" in notice
    # It is no outage, and is not worded as one — or as a messenger's.
    for word in _IMAP_WORDS + _PAIRING_WORDS + ("NOT reaching", "not running", "stopped"):
        assert word.lower() not in (title + notice).lower(), (word, notice)
    assert e.state["mail-gateway"]["status"] == "up"
    # Not again for the same mails, and not once a minute while they come:
    # the next word is a reminder interval later, in the same thread.
    check(1180, 7, 9)
    check(1240, 60, 62, took_too_long_to_read=62)
    assert len(n.opened) == 1 and n.appended == []
    check(1120 + 3600, 60, 62, took_too_long_to_read=62)
    assert len(n.opened) == 1 and len(n.appended) == 1
    thread, text = n.appended[0]
    assert thread == "thread1" and "60 mail(s)" in text and n.quiet_flags == [False]
    check(1120 + 7300, 63, 65)                  # three more: no news
    assert len(n.appended) == 1
    # They read again (the reader was fixed): the count goes down by itself,
    # and a later run is news again.
    check(20000, 1, 65)
    check(20060, 6, 70)
    assert len(n.appended) == 2 and "6 mail(s)" in n.appended[1][1]
    # An outage in between is the outage's thread; what was told of the
    # unread mail is not forgotten over it.
    for now in (30000, 30060):
        e.step("mail-gateway", "E-mail", "down", "IMAP login failed", now=now, channel="email")
    e.step("mail-gateway", "E-mail", "up", None, now=30120, channel="email",
           unread=gm.unread_mail(health(6, 70)))
    assert len(n.opened) == 2 and n.opened[1][0] == "E-mail gateway disconnected"
    assert e.state["mail-gateway"]["unread"]["told"] == 6 and len(n.appended) == 3
    # A notice the backend did not take is tried again.
    n.fail = True
    check(40000, 20, 90)
    assert e.state["mail-gateway"]["unread"]["told"] == 6
    n.fail = False
    check(40060, 20, 90)
    assert "20 mail(s)" in n.appended[-1][1] and e.state["mail-gateway"]["unread"]["told"] == 20
    # A gateway that reports none keeps no such state.
    e.step("signal", "Signal", "up", None, now=1000, channel="signal", unread=None)
    e.step("sms", "SMS", "up", None, now=1000, unread=gm.unread_mail(health(0, 0)))
    assert "unread" not in e.state["signal"] and "unread" not in e.state["sms"]

    # check_gateway hands on what /health says, beside the verdict.
    class Answer:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps(body).encode()
    real = gm.urllib.request.urlopen
    gm.urllib.request.urlopen = lambda request, timeout=None: Answer()
    try:
        assert gm.check_gateway({"base_url": "http://mail-gateway:8096"}) == (
            "up", None, gm.unread_mail(body), None)
    finally:
        gm.urllib.request.urlopen = real
    assert gm.check_gateway({"base_url": "http://127.0.0.1:9"})[0::2] == ("down", None)
    assert gm.check_gateway({"base_url": "http://127.0.0.1:9"})[3] is None


def test_mail_whose_records_were_lost_is_counted_with_the_unread():
    """The mail gateway counts on /health, beside its placeholders, the mail
    it had mirrored and whose records are gone from its ledger (restored
    from an older backup): it looks for each in the mailbox again, and until
    then the mail is in no chat. Nothing read that count. A run of them is
    told like a run of placeholders — as a notice, in words that report no
    outage — and counts with them."""
    def health(standing, lost):
        return {"status": "ok", "configured": True, "connected": True, "mode": "inbox",
                "placeholders": {"standing": standing, "made": standing, "why": {}},
                "lost": lost}

    assert gm.unread_mail(health(0, 7)) == {"standing": 0, "made": 0, "why": {}, "lost": 7}
    assert gm.unread_mail(dict(health(0, 0), lost="x")) is None
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600, unread_step=5)

    def check(now, standing, lost):
        e.step("mail-gateway", "E-mail", "up", None, now=now, channel="email",
               unread=gm.unread_mail(health(standing, lost)))

    check(1000, 0, 4)
    assert n.opened == []
    check(1060, 0, 40)
    (title, notice), = n.opened
    assert "40 mail(s) it had mirrored are missing from its records" in notice, notice
    assert "Message-ID" in notice and "/gateways)" in notice and "placeholders" not in notice
    for word in _IMAP_WORDS + _PAIRING_WORDS + ("NOT reaching", "not running", "stopped"):
        assert word.lower() not in (title + notice).lower(), (word, notice)
    assert e.state["mail-gateway"]["status"] == "up"
    assert e.state["mail-gateway"]["unread"]["told"] == 40
    # They are found again; placeholders and lost mail count together.
    check(1120, 0, 0)
    check(1120 + 3600, 3, 3)
    assert len(n.appended) == 1
    text = n.appended[0][1]
    assert "3 mail(s) could not be read" in text and "And 3 mail(s) it had mirrored" in text
    print("ok: mail whose records the gateway lost is counted with the mail it cannot read")


def test_sms_and_calendar_notices_never_talk_about_pairing():
    """Neither SMS (the user's own phone checks in) nor a calendar (a CalDAV
    login) has a code to scan; their notices say what to check instead. A
    CalDAV gateway declares no channel: the monitor reads its slug."""
    assert gm.calendar_channel("caldav-gateway", None) == "calendar"
    assert gm.calendar_channel("caldav-gateway-work", None) == "calendar"
    assert gm.calendar_channel("signal-gateway", None) is None
    assert gm.calendar_channel("mail-gateway", "email") == "email"
    for channel, must in (("sms", "SMS Gateway app"), ("calendar", "calendar server")):
        notices = [
            gm.outage_message("X", "down", since=1000, channel=channel),
            gm.reminder_message("X", 1000, channel=channel),
            gm.recovery_message("X", channel=channel),
        ]
        # SMS may name the phone: it is what to check, not what to re-pair.
        words = [w for w in _PAIRING_WORDS if not (channel == "sms" and w == "phone")]
        for text in notices:
            for word in words:
                assert word.lower() not in text.lower(), (channel, word, text)
        assert must in notices[0], notices[0]


def test_messenger_notices_keep_their_wording():
    for channel in (None, "signal", "telegram", "unknown"):
        outage = gm.outage_message("Signal", "unlinked", channel=channel)
        assert "messenger gateway" in outage and "pairing QR code" in outage, outage
        assert "Re-pair it on" in gm.reminder_message("Signal", 0, channel=channel)
        assert "messenger gateway is connected again" in gm.recovery_message("Signal", channel)


def test_engine_words_each_notice_by_channel():
    """The state machine hands the gateway's channel to every notice it posts."""
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=1, remind_seconds=3600)
    e.step("mail-gateway", "E-mail", "down", "server unreachable", now=1000, channel="email")
    e.step("mail-gateway", "E-mail", "down", "server unreachable", now=1000 + 3700,
           channel="email")
    e.step("mail-gateway", "E-mail", "up", None, now=1000 + 3800, channel="email")
    title, outage = n.opened[0]
    assert title == "E-mail gateway disconnected", title
    texts = [outage] + [m for _t, m in n.appended]
    assert len(texts) == 3, texts
    for text in texts:
        for word in _PAIRING_WORDS:
            assert word.lower() not in text.lower(), (word, text)
    assert "still disconnected" in texts[1] and "connected again" in texts[2]


def test_the_loop_passes_the_registry_channel():
    """main() is where the registry entry meets the engine: the channel the
    registry states must reach the notice, or the mail gateway would be
    worded as a messenger after all."""
    n = FakeNotifier()
    ticks = []

    class Stop(Exception):
        pass

    def sleep(_seconds):
        ticks.append(1)
        if len(ticks) >= gm.FAIL_THRESHOLD:
            raise Stop

    saved = (gm.messenger_gateways.channel_gateways, gm.check_gateway, gm.time.sleep,
             gm.ConversationNotifier, gm._load_state, gm._save_state)
    gm.messenger_gateways.channel_gateways = lambda _prefix: {
        "mail-gateway": {"base_url": "http://mail-gateway:8096", "token": "",
                         "label": "E-mail", "channel": "email"}}
    gm.check_gateway = lambda gw: ("down", "IMAP login refused", None, None)
    gm.time.sleep = sleep
    gm.ConversationNotifier = lambda **_kw: n
    gm._load_state = dict
    gm._save_state = lambda state: None
    try:
        try:
            gm.main()
        except Stop:
            pass
    finally:
        (gm.messenger_gateways.channel_gateways, gm.check_gateway, gm.time.sleep,
         gm.ConversationNotifier, gm._load_state, gm._save_state) = saved
    assert len(n.opened) == 1, n.opened
    assert "mail server" in n.opened[0][1] and "QR" not in n.opened[0][1], n.opened[0][1]


def test_sent_mail_missing_from_sent_is_a_notice_and_no_outage():
    """The mail gateway files the Sent copy of each mail it sent at its next
    turn at the mailbox. One that waits an hour or more is a mailbox that
    will not take it: the mail went out, the user's Sent folder does not
    show it, and nothing else would say so while the gateway is connected.
    Told once, reminded per interval, closed quietly when filed."""
    assert gm.sent_copies({"unfiled": {"n": 2, "since": 100}}) == {"n": 2, "since": 100.0}
    assert gm.sent_copies({"unfiled": {"n": 0, "since": None}}) == {"n": 0, "since": None}
    for other in (None, {}, {"unfiled": "x"}, {"unfiled": {"n": "x"}}):
        assert gm.sent_copies(other) is None, other

    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600)
    hour = gm.UNFILED_SECONDS

    def check(now, count, since):
        e.step("mail-gateway", "E-mail", "up", None, now=now, channel="email",
               unfiled={"n": count, "since": since})

    # A copy that waits for the next turn is the ordinary course.
    check(1000, 1, 900)
    check(1000 + hour / 2, 1, 900)
    assert n.opened == [] and e.state["mail-gateway"]["status"] == "up"
    # One that waits the hour is told — the mail went out, the copy did not.
    check(900 + hour, 2, 900)
    (title, notice), = n.opened
    assert "Sent folder" in title, title
    assert "2 mail(s)" in notice and "went out" in notice and "/gateways" in notice, notice
    # Not again before the reminder interval.
    check(900 + hour + 60, 2, 900)
    assert len(n.opened) == 1 and n.appended == []
    check(900 + hour + 3600, 1, 900)
    assert len(n.appended) == 1 and "1 mail(s)" in n.appended[0][1]
    # Filed: said quietly in the same thread, which is archived.
    check(900 + hour + 3700, 0, None)
    assert n.appended[-1][0] == "thread1" and n.quiet_flags[-1] is True
    assert "unfiled" not in e.state["mail-gateway"]
    check(900 + hour + 3760, 0, None)     # the next tick archives it
    assert ("thread1", {"archived": True, "muted": True, "unless_starred": True}) in n.flagged
    # A gateway that says nothing of it is left alone.
    e.step("signal", "Signal", "up", None, now=99999, channel="signal", unfiled=None)
    assert "unfiled" not in e.state["signal"]


def test_unfiled_notice_retried_in_its_own_thread():
    """A reminder the backend did not take is retried in the thread already
    open — never a second thread beside it."""
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600)
    late = gm.UNFILED_SECONDS

    def check(now):
        e.step("mail-gateway", "E-mail", "up", None, now=now, channel="email",
               unfiled={"n": 1, "since": 0.0})

    n.fail = True
    check(late)                       # backend down at the first notice
    assert n.opened == [] and not e.state["mail-gateway"]["unfiled"].get("thread_id")
    n.fail = False
    check(late + 60)                  # opened on the next tick
    assert len(n.opened) == 1
    n.fail = True
    check(late + 60 + 3600)           # the reminder fails
    assert e.state["mail-gateway"]["unfiled"]["thread_id"] == "thread1"
    n.fail = False
    check(late + 120 + 3600)
    assert len(n.opened) == 1 and n.appended[-1][0] == "thread1", (n.opened, n.appended)


# ── A notice the user deleted ─────────────────────────────────────────────────

def test_deleted_outage_thread_stops_its_reminders():
    """The user deleted the outage's thread: their answer on it. One reminder
    finds it gone; no further reminder is even tried, the recovery writes
    nothing there, and a later outage opens a thread of its own."""
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=1, remind_seconds=3600)
    e.step("signal", "Signal", "down", "x", now=1000)
    assert len(n.opened) == 1
    n.deleted.add("thread1")
    e.step("signal", "Signal", "down", "x", now=1000 + 3700)
    assert n.attempts == ["thread1"] and e.state["signal"]["deleted"] is True
    for k in range(2, 6):
        e.step("signal", "Signal", "down", "x", now=1000 + k * 3700)
    assert n.attempts == ["thread1"], n.attempts
    e.step("signal", "Signal", "up", None, now=30000)
    assert n.attempts == ["thread1"] and n.flagged == [], (n.attempts, n.flagged)
    e.step("signal", "Signal", "down", "y", now=31000)
    assert len(n.opened) == 2 and e.state["signal"]["thread_id"] == "thread2"
    assert not e.state["signal"].get("deleted")


def test_deleted_outage_thread_a_new_kind_opens_its_own():
    """A change of kind is news the deleted thread did not carry (as in
    claude-auth-monitor): it is told in a thread of its own, whose
    reminders go on."""
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600)
    e.step("telegram", "Telegram", "blocked", "waiting for setup", now=1000)
    e.step("telegram", "Telegram", "blocked", "waiting for setup", now=1060)
    assert len(n.opened) == 1
    n.deleted.add("thread1")
    e.step("telegram", "Telegram", "blocked", "waiting for setup", now=1060 + 3700)
    assert e.state["telegram"]["deleted"] is True
    e.step("telegram", "Telegram", "faulty", "login failed", now=5000)
    assert len(n.opened) == 1  # one sighting is no change yet
    e.step("telegram", "Telegram", "faulty", "login failed", now=5060)
    assert len(n.opened) == 2, n.opened
    st = e.state["telegram"]
    assert st["thread_id"] == "thread2" and st["told"] == "faulty" and not st.get("deleted")
    e.step("telegram", "Telegram", "faulty", "login failed", now=5060 + 3700)
    assert n.appended and n.appended[-1][0] == "thread2"


def test_deleted_unread_notice_stops_until_the_run_is_over():
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600, unread_step=5)

    def check(now, standing):
        body = {"connected": True, "placeholders": {"standing": standing, "made": standing}}
        e.step("mail-gateway", "E-mail", "up", None, now=now, channel="email",
               unread=gm.unread_mail(body))

    check(1000, 6)
    assert len(n.opened) == 1
    n.deleted.add("thread1")
    check(1000 + 3700, 12)       # would be a reminder: finds the thread gone
    check(1000 + 2 * 3700, 20)
    check(1000 + 3 * 3700, 30)
    assert n.attempts == ["thread1"], n.attempts
    assert len(n.opened) == 1
    check(20000, 0)              # the run is over…
    check(20060, 7)              # …so a new one is news, in a new thread
    assert len(n.opened) == 2, n.opened


def test_deleted_unread_notice_found_gone_by_a_later_run():
    """The user deletes the notice of one run, which then heals before any
    reminder found the thread gone. The next run is news the deleted thread
    did not carry: told in a thread of its own, not silenced as if it were
    the run the user dismissed."""
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600, unread_step=5)

    def check(now, standing):
        body = {"connected": True, "placeholders": {"standing": standing, "made": standing}}
        e.step("mail-gateway", "E-mail", "up", None, now=now, channel="email",
               unread=gm.unread_mail(body))

    check(1000, 6)
    n.deleted.add("thread1")
    check(2000, 0)               # the run is over, nothing said of it
    check(9000, 7)               # a new run: the old thread is found gone
    assert n.attempts == ["thread1"] and len(n.opened) == 2, (n.attempts, n.opened)
    seen = e.state["mail-gateway"]["unread"]
    assert seen["thread_id"] == "thread2" and not seen.get("deleted"), seen
    check(9000 + 3700, 13)       # and its reminders go on, in the new thread
    assert n.appended and n.appended[-1][0] == "thread2", n.appended


def test_deleted_unfiled_notice_stops_until_filed():
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600)
    hour = gm.UNFILED_SECONDS

    def check(now, count, since):
        e.step("mail-gateway", "E-mail", "up", None, now=now, channel="email",
               unfiled={"n": count, "since": since})

    check(900 + hour, 1, 900)
    assert len(n.opened) == 1
    n.deleted.add("thread1")
    check(900 + hour + 3700, 1, 900)
    check(900 + hour + 2 * 3700, 1, 900)
    assert n.attempts == ["thread1"], n.attempts
    check(900 + hour + 3 * 3700, 0, None)   # filed: no note to a gone thread
    assert n.attempts == ["thread1"] and n.flagged == [], (n.attempts, n.flagged)
    assert "unfiled" not in e.state["mail-gateway"]
    later = 900 + hour + 4 * 3700
    check(later + hour, 1, later)           # a new delay is news again
    assert len(n.opened) == 2, n.opened


def test_unfiled_notice_deleted_before_a_reminder_found_it_gone():
    """The user deletes the unfiled-mail notice after its last reminder, and
    the copies then reach Sent: the "filed again" note is the first call to
    find the thread gone. DELETED is truthy by contract (conversation_notify):
    handled, never retried. So the incident ends on that tick, the gone
    thread is tried once more by the archive (which counts it done), and a
    later delay is news, in a thread of its own."""
    assert gm.conversation_notify.DELETED, "truthy: a caller asking 'did it land?' is done"
    n = FakeNotifier()
    e = gm.MonitorEngine(n, fail_threshold=2, remind_seconds=3600)
    hour = gm.UNFILED_SECONDS

    def check(now, count, since):
        e.step("mail-gateway", "E-mail", "up", None, now=now, channel="email",
               unfiled={"n": count, "since": since})

    check(900 + hour, 1, 900)
    check(900 + hour + 3700, 1, 900)            # the last reminder lands
    assert len(n.opened) == 1 and n.attempts == ["thread1"]
    n.deleted.add("thread1")
    check(900 + hour + 4000, 0, None)           # filed: the note finds it gone
    assert n.attempts == ["thread1", "thread1"], n.attempts
    st = e.state["mail-gateway"]
    assert "unfiled" not in st and st.get("cleanup") == ["thread1"], st
    check(900 + hour + 4060, 0, None)           # the archive finds it gone: done
    assert "cleanup" not in e.state["mail-gateway"] and n.flagged == []
    for k in range(2, 5):
        check(900 + hour + 4000 + k * 3700, 0, None)
    assert n.attempts == ["thread1", "thread1"] and len(n.opened) == 1
    later = 900 + hour + 20000
    check(later + hour, 1, later)               # a new delay is news again
    assert len(n.opened) == 2 and e.state["mail-gateway"]["unfiled"]["thread_id"] == "thread2"


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failures = 0
    for test in tests:
        try:
            test()
            print(f"PASS {test.__name__}")
        except AssertionError as exc:
            failures += 1
            print(f"FAIL {test.__name__}: {exc}")
    print(f"{len(tests) - failures}/{len(tests)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
