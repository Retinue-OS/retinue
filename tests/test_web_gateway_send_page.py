#!/usr/bin/env python3
"""Checks for the channel-send status/approval page rendering.

Covers the UX contract of the send status page (issue #116 follow-up): a
"sending" entry renders a spinner and client-side polling (no full-page
meta-refresh), success renders the green check and auto-advance, and the
next-request button appears only when a next request actually exists — on the
approval page's Skip too.

Also covers what a pending *calendar* event renders as: the approval card has
to say which event would be written — and what is already in the calendar on
those days — since a card showing an empty message box asks the user to approve
something they cannot see.

    python3 tests/test_web_gateway_send_page.py
"""
import contextlib
import html.parser
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
# The pages' script is a file of the dashboard's own (their
# Content-Security-Policy runs no inline script); the page carries what it
# needs to know in its markup.
SENDS_JS = (REPO_ROOT / "webapp" / "gateway" / "sends.js").read_text(encoding="utf-8")
SENDS_SCRIPT_TAG = '<script src="/gateway/sends.js"></script>'


def _load_gateway(tmp: Path):
    os.environ["CONVERSATIONS_DIR"] = str(tmp / "convs")
    os.environ["CONVERSATION_DIR"] = str(tmp / "convlog")
    os.environ["CHAMBERS_DIR"] = str(tmp / "chambers")
    os.environ["WEB_GATEWAY_STATE"] = str(tmp / "state.json")
    (tmp / "chambers").mkdir(parents=True, exist_ok=True)
    if "markdown_it" not in sys.modules:
        try:
            import markdown_it  # noqa: F401
        except ImportError:
            stub = types.ModuleType("markdown_it")
            stub.MarkdownIt = object
            sys.modules["markdown_it"] = stub
    sys.path.insert(0, str(SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(
        "web_gateway_send_page_under_test", SCRIPTS_DIR / "web-gateway.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@contextlib.contextmanager
def _display_zone(name):
    """Pin RETINUE_DISPLAY_TZ for one test, then put back what was there.

    Without it these assertions only hold where the host happens to run on UTC:
    _display_tz() falls back to TZ, so a developer (or runner) in
    Europe/Zurich would see 14:15+02:00 render as 14:15 and the test fail for
    no fault of the code.
    """
    previous = os.environ.get("RETINUE_DISPLAY_TZ")
    os.environ["RETINUE_DISPLAY_TZ"] = name
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("RETINUE_DISPLAY_TZ", None)
        else:
            os.environ["RETINUE_DISPLAY_TZ"] = previous


def _status_row(page: str) -> dict:
    """The attributes of the status page's #st-row, which the script reads."""
    found = {}

    class _Parser(html.parser.HTMLParser):
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if attrs.get("id") == "st-row":
                found.update(attrs)

    _Parser().feed(page)
    assert found, "no #st-row on the page"
    return found


def _detail(status, **extra):
    return {"status": status, "recipient": "+15551112222", "category": "verify",
            "message": "hello", **extra}


def test_sending_page_polls_with_spinner():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(_detail("sending"), "whatsapp-gateway", "a" * 32, None)
        assert 'class="spin"' in out                      # rotating symbol
        assert "/sends/whatsapp-gateway/" + "a" * 32 + "/status" in out  # client-side poll
        # No unconditional full-page refresh — only the no-JS fallback.
        assert out.count('http-equiv="refresh"') == 1 and "<noscript>" in out
        row = _status_row(out)
        assert row["data-status"] == "sending"
        assert row["data-poll"] == "/sends/whatsapp-gateway/" + "a" * 32 + "/status"
        assert SENDS_SCRIPT_TAG in out
        assert "if (status === 'sending') { setTimeout(poll, 1200); }" in SENDS_JS
        # No next request → the next button stays hidden and there is no next URL.
        assert "data-next" not in row
        assert 'id="st-next"' in out and "display:none" in out


def test_sending_page_with_next_shows_button():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(_detail("sending"), "whatsapp-gateway", "a" * 32,
                                           "/sends/signal-gateway/bbb")
        assert _status_row(out)["data-next"] == "/sends/signal-gateway/bbb"
        assert 'id="st-next" href="/sends/signal-gateway/bbb"' in out
        assert 'style=""' in out  # button visible


def test_approved_page_shows_check_and_advances():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(_detail("approved"), "whatsapp-gateway", "a" * 32, None)
        assert 'class="check"' in out and "✓" in out       # green check
        assert _status_row(out)["data-status"] == "approved" and SENDS_SCRIPT_TAG in out
        # Brief pause, then close/advance.
        assert "else if (status === 'approved') { setTimeout(advance, 1500); }" in SENDS_JS
        # With nothing left, back to the page the link was tapped on: the
        # latest history entry that is not a /sends page.
        assert "return { entry: entries[i], url: u };" in SENDS_JS
        assert "window.navigation.traverseTo(o.entry.key)" in SENDS_JS
        assert ("if (u.origin !== location.origin || /^\\/sends(\\/|$)/.test(u.pathname)) continue;"
                in SENDS_JS)
        # Opened on its own: close, else the dashboard — never the /sends list.
        assert "window.close()" in SENDS_JS and "location.replace('/')" in SENDS_JS
        assert "'/sends'" not in SENDS_JS


def test_error_page_shows_gateway_error():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(
            _detail("error", error="usync query timed out"), "whatsapp-gateway", "a" * 32, None)
        assert 'class="cross"' in out
        assert "usync query timed out" in out


def test_retracted_page_says_the_agent_took_it_back():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(_detail("retracted"), "whatsapp-gateway", "a" * 32, None)
        assert 'class="cross"' in out
        # The visible note, not a gateway error.
        assert ('<p id="st-note" class="meta">The agent retracted this message '
                "before approval; nothing was sent.</p>") in out
        event = wg._render_channel_send_html(_event("retracted"), "caldav-gateway", "a" * 32, None)
        assert "retracted this event before approval" in event


def test_approval_page_skip_only_with_next():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        without = wg._render_channel_send_html(_detail("pending"), "whatsapp-gateway", "a" * 32, None)
        # No skip anchor is rendered (the lockButtons script may still name the
        # id defensively — only the element matters).
        assert 'id="btn-skip"' not in without
        with_next = wg._render_channel_send_html(_detail("pending"), "whatsapp-gateway", "a" * 32,
                                                 "/sends/signal-gateway/bbb")
        assert 'id="btn-skip"' in with_next and "/sends/signal-gateway/bbb" in with_next


def _event(status, **extra):
    """A pending calendar event as the caldav-gateway stores it: no "message"
    anywhere, the event itself in its own fields."""
    return {"status": status, "kind": "event", "to": "default", "category": "verify",
            "subject": "Dentist", "summary": "Dentist",
            "start": "2026-09-03T14:00:00", "end": "2026-09-03T14:30:00",
            "all_day": False, "description": "Bring the insurance card",
            "calendar_id": None, **extra}


def test_event_approval_page_shows_the_event():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(_event("pending"), "caldav-gateway", "a" * 32, None)
        # What is being approved: title, when, target calendar, notes.
        assert "<h1>Approve Caldav-Gateway Event</h1>" in out   # not "Send"
        assert "<th>Event</th><td>Dentist</td>" in out
        assert "<th>When</th><td>Thu 03 Sep 2026, 14:00 \u2013 14:30</td>" in out
        assert "the gateway's configured calendar" in out
        assert "Bring the insurance card" in out
        # Never the empty message box the messenger renderer would leave.
        assert '<pre class="msg-body"></pre>' not in out


def test_event_without_description_says_so():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(_event("pending", description=""),
                                           "caldav-gateway", "a" * 32, None)
        assert "No description." in out
        assert '<pre class="msg-body"></pre>' not in out


def test_all_day_event_reads_as_a_span_of_days():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        # DTEND is exclusive (RFC 5545), so this covers the 10th and the 11th —
        # the card must not promise a day the calendar will not carry.
        out = wg._render_channel_send_html(
            _event("pending", start="2026-09-10", end="2026-09-12", all_day=True),
            "caldav-gateway", "a" * 32, None)
        assert "Thu 10 Sep 2026 \u2013 Fri 11 Sep 2026 (all day)" in out
        one_day = wg._render_channel_send_html(
            _event("pending", start="2026-09-10", end="2026-09-11", all_day=True),
            "caldav-gateway", "a" * 32, None)
        assert "<th>When</th><td>Thu 10 Sep 2026 (all day)</td>" in one_day


def _agenda_event(start, end, summary, **extra):
    return {"start": start, "end": end, "summary": summary, "all_day": False,
            "uid": summary, "calendar": "Personal", **extra}


def test_agenda_lists_the_day_and_flags_the_clash():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        agenda = {"events": [
            dict(_agenda_event("2026-09-03T09:00:00", "2026-09-03T09:15:00", "Standup"),
                 overlaps=False),
            dict(_agenda_event("2026-09-03T14:15:00", "2026-09-03T15:00:00", "Call with Mara",
                               location="Zoom"), overlaps=True),
        ], "error": None, "truncated": False}
        out = wg._render_channel_send_html(_event("pending"), "caldav-gateway", "a" * 32, None,
                                           agenda)
        assert "Already in the calendar" in out
        assert "Standup" in out and "Call with Mara" in out
        assert "@ Zoom" in out and "[Personal]" in out
        # The clash marker sits on the overlapping event only.
        assert out.count('<span class="clash">overlaps</span>') == 1
        assert out.index("Call with Mara") < out.index('<span class="clash">')
        assert ".clash{" in out  # the marker's style rides along


def test_agenda_says_when_the_days_are_empty_or_unreadable():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        empty = wg._render_channel_send_html(_event("pending"), "caldav-gateway", "a" * 32, None,
                                             {"events": [], "error": None, "truncated": False})
        assert "Nothing else on these days." in empty
        broken = wg._render_channel_send_html(_event("pending"), "caldav-gateway", "a" * 32, None,
                                              {"events": [], "error": "timed out",
                                               "truncated": False})
        assert "could not be loaded" in broken and "timed out" in broken
        # A failed read never costs the user the decision itself.
        assert 'id="btn-approve"' in broken and 'id="btn-reject"' in broken


def test_overlap_rules():
    with tempfile.TemporaryDirectory() as tmp, _display_zone("UTC"):
        wg = _load_gateway(Path(tmp))
        proposed = wg._event_interval({"start": "2026-09-03T14:00:00", "end": "2026-09-03T14:30:00"})
        def clashes(start, end, **extra):
            return wg._events_overlap(proposed, wg._event_interval(
                {"start": start, "end": end, **extra}))
        assert clashes("2026-09-03T14:15:00", "2026-09-03T15:00:00")      # starts inside
        assert clashes("2026-09-03T13:00:00", "2026-09-03T18:00:00")      # contains it
        assert clashes("2026-09-03T14:10:00", "2026-09-03T14:20:00")      # inside it
        assert not clashes("2026-09-03T13:00:00", "2026-09-03T14:00:00")  # ends as it starts
        assert not clashes("2026-09-03T14:30:00", "2026-09-03T15:00:00")  # starts as it ends
        # An offset is converted into the display zone, not dropped: with no
        # zone configured that is UTC, so 14:15+02:00 is 12:15 and misses the
        # proposed 14:00-14:30 entirely, while 16:15+02:00 lands inside it.
        assert not clashes("2026-09-03T14:15:00+02:00", "2026-09-03T15:00:00+02:00")
        assert clashes("2026-09-03T16:15:00+02:00", "2026-09-03T17:00:00+02:00")
        # An all-day event covers the whole day, an unparsable one nothing.
        assert clashes("2026-09-03", "2026-09-04", all_day=True)
        assert not clashes("whenever", "whenever")


def test_offsets_are_read_in_the_configured_display_zone():
    """The bug this guards: 16:00+00:00 and 16:00+02:00 rendering alike.

    An event stored in UTC is two hours off the Zurich wall clock its owner
    reads. Rendering both as a bare "16:00" made a mis-zoned calendar entry
    look correct on its own approval page, and hid the clash between the two.
    """
    with tempfile.TemporaryDirectory() as tmp, _display_zone("Europe/Zurich"):
        wg = _load_gateway(Path(tmp))
        if True:
            in_utc = wg._format_event_when("2026-09-18T16:00:00+00:00",
                                           "2026-09-18T16:45:00+00:00", False)
            local = wg._format_event_when("2026-09-18T16:00:00+02:00",
                                          "2026-09-18T16:45:00+02:00", False)
            assert in_utc != local
            assert "18:00" in in_utc and "Europe/Zurich" in in_utc
            assert "16:00" in local and "Europe/Zurich" in local
            # Same day on both ends: neither the date nor the zone is repeated
            # after the dash, and the zone is named, not abbreviated.
            assert local == "Fri 18 Sep 2026, 16:00 – 16:45 Europe/Zurich"
            # Winter time reads the same way; CET vs CEST is the system's job.
            winter = wg._format_event_when("2026-12-03T10:00:00+01:00",
                                           "2026-12-03T11:00:00+01:00", False)
            assert winter == "Thu 03 Dec 2026, 10:00 – 11:00 Europe/Zurich"
            # A naive time has no offset to convert from and names no zone.
            naive = wg._format_event_when("2026-09-18T16:00:00",
                                          "2026-09-18T16:45:00", False)
            assert naive == "Fri 18 Sep 2026, 16:00 – 16:45"
            # Converting across midnight still reads as two days.
            crossing = wg._format_event_when("2026-09-18T23:30:00+00:00",
                                             "2026-09-19T00:15:00+00:00", False)
            assert "Sat 19 Sep 2026, 01:30" in crossing
            # The two now genuinely clash: 16:00 UTC is 18:00 Zurich.
            proposed = wg._event_interval({"start": "2026-09-18T18:00:00",
                                           "end": "2026-09-18T18:45:00"})
            assert wg._events_overlap(proposed, wg._event_interval(
                {"start": "2026-09-18T16:00:00+00:00", "end": "2026-09-18T16:45:00+00:00"}))
            # An all-day entry is that zone's whole day, and still comparable
            # with an offset-carrying one.
            assert wg._events_overlap(
                wg._event_interval({"start": "2026-09-18", "end": "2026-09-19", "all_day": True}),
                wg._event_interval({"start": "2026-09-18T16:00:00+00:00",
                                    "end": "2026-09-18T16:45:00+00:00"}))


def test_an_unknown_display_zone_falls_back_to_utc():
    """A typo in the setting must not take the approval page down."""
    with tempfile.TemporaryDirectory() as tmp, _display_zone("Europe/Nowhere"):
        wg = _load_gateway(Path(tmp))
        assert wg._format_event_when("2026-09-18T16:00:00+02:00",
                                     "2026-09-18T16:45:00+02:00", False).startswith(
                                         "Fri 18 Sep 2026, 14:00")


def test_a_span_across_the_dst_fold_is_not_backwards():
    """Converting into the display zone and then comparing bare wall clocks
    loses what the conversion established: across the autumn fold 02:30+02:00
    and 02:15+01:00 are 45 minutes apart, in that order, while their local
    clocks read 02:30 then 02:15. Treated as backwards, the card silently
    dropped the end of a perfectly valid span."""
    with tempfile.TemporaryDirectory() as tmp, _display_zone("Europe/Zurich"):
        wg = _load_gateway(Path(tmp))
        start, end = "2026-10-25T02:30:00+02:00", "2026-10-25T02:15:00+01:00"
        assert not wg._ends_before_it_starts(start, end, False)
        assert "02:15" in wg._format_event_when(start, end, False)
        # A genuinely backwards pair is still caught.
        assert wg._ends_before_it_starts("2026-10-25T02:30:00+02:00",
                                         "2026-10-25T02:00:00+02:00", False)


def test_agenda_window_follows_the_rendered_day():
    """The window must name the days the card shows. A pending 00:30+02:00 is
    rendered on the previous day where the display zone is UTC, so asking the
    gateway for the raw date would fetch a day the user never sees and leave
    the day whose clashes they are being asked about unfetched."""
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        event = {"start": "2026-09-18T00:30:00+02:00", "end": "2026-09-18T01:30:00+02:00"}
        with _display_zone("UTC"):
            assert "Thu 17 Sep 2026, 22:30" in wg._format_event_when(
                event["start"], event["end"], False)
            assert wg._agenda_window(event) == ("2026-09-17", "2026-09-17")
        with _display_zone("Europe/Zurich"):
            assert wg._agenda_window(event) == ("2026-09-18", "2026-09-18")
        # Midnight still belongs to the day before — in the rendered zone.
        with _display_zone("UTC"):
            assert wg._agenda_window({"start": "2026-09-18T20:00:00+00:00",
                                      "end": "2026-09-19T00:00:00+00:00"}) == ("2026-09-18",
                                                                               "2026-09-18")
        # A date names the same day everywhere: an all-day window is unmoved.
        with _display_zone("Pacific/Kiritimati"):
            assert wg._agenda_window({"start": "2026-09-10", "end": "2026-09-12",
                                      "all_day": True}) == ("2026-09-10", "2026-09-11")


def test_agenda_window_covers_only_the_days_the_event_touches():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        assert wg._agenda_window({"start": "2026-09-03T14:00:00",
                                  "end": "2026-09-03T14:30:00"}) == ("2026-09-03", "2026-09-03")
        # Ending exactly at midnight belongs to the start day alone — the read
        # window's bare end date is inclusive, so naming the 4th would list a
        # day the event never touches.
        assert wg._agenda_window({"start": "2026-09-03T23:00:00",
                                  "end": "2026-09-04T00:00:00"}) == ("2026-09-03", "2026-09-03")
        # A minute past midnight really does reach into the next day.
        assert wg._agenda_window({"start": "2026-09-03T23:00:00",
                                  "end": "2026-09-04T00:01:00"}) == ("2026-09-03", "2026-09-04")
        # All-day DTEND is exclusive.
        assert wg._agenda_window({"start": "2026-09-10", "end": "2026-09-12",
                                  "all_day": True}) == ("2026-09-10", "2026-09-11")
        # An end before the start never yields a window running backwards.
        assert wg._agenda_window({"start": "2026-09-10T14:00:00",
                                  "end": "2026-09-09T14:00:00"}) == ("2026-09-10", "2026-09-10")


def test_agenda_read_is_bounded_in_time_and_size():
    """urlopen's timeout bounds each socket read, not the exchange: a gateway
    that accepts the connection and never finishes the body must cost a note on
    the card, not a page that never renders."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Dripping(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "100000")
            self.end_headers()
            for _ in range(40):          # a trickle, each write well inside the timeout
                try:
                    self.wfile.write(b" " * 8)
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.2)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Dripping)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            wg = _load_gateway(Path(tmp))
            started = time.monotonic()
            body, error = wg._fetch_json_bounded(
                f"http://127.0.0.1:{srv.server_port}/events", {}, 1.0, wg._AGENDA_MAX_BYTES)
            elapsed = time.monotonic() - started
            assert body is None and error and "1s" in error
            assert elapsed < 3, f"the caller waited {elapsed:.1f}s for a 1s deadline"
            # An oversized body is refused rather than read into memory.
            _body, big = wg._fetch_json_bounded(
                f"http://127.0.0.1:{srv.server_port}/events", {}, 1.0, 4)
            assert big
    finally:
        srv.shutdown()


def test_agenda_read_asks_the_gateway_for_the_right_window():
    """The read goes to the calendar gateway's own /events endpoint, over the
    days the pending event covers, and tags each answer with its overlap."""
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen["path"] = self.path
            seen["auth"] = self.headers.get("Authorization")
            body = _json.dumps({"events": [
                _agenda_event("2026-09-03T09:00:00", "2026-09-03T09:15:00", "Standup"),
                _agenda_event("2026-09-03T14:15:00", "2026-09-03T15:00:00", "Call"),
            ], "truncated": False}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            wg = _load_gateway(Path(tmp))
            gw = {"base_url": f"http://127.0.0.1:{srv.server_port}", "token": "t0ken"}
            agenda = wg._calendar_agenda(gw, _event("pending"))
            assert "/events?" in seen["path"]
            assert "start=2026-09-03" in seen["path"] and "end=2026-09-03" in seen["path"]
            # Explicitly account-wide: without it the endpoint narrows to
            # CALDAV_CALENDAR_ID wherever a deployment configures one.
            assert "calendar_id=%2A" in seen["path"] or "calendar_id=*" in seen["path"]
            assert seen["auth"] == "Bearer t0ken"
            assert [e["overlaps"] for e in agenda["events"]] == [False, True]
            assert agenda["error"] is None
            # An unreachable gateway is reported, not raised.
            dead = wg._calendar_agenda({"base_url": "http://127.0.0.1:1", "token": ""},
                                       _event("pending"))
            assert dead["error"] and dead["events"] == []
    finally:
        srv.shutdown()


def test_named_calendar_is_shown():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(
            _event("pending", calendar_id="reminders", calendar_target="reminders"),
            "caldav-gateway", "a" * 32, None)
        assert "<th>Calendar</th><td>reminders</td>" in out
        # A request without its own target still lands in the gateway's
        # configured calendar, which the card names rather than claiming the
        # server's default.
        configured = wg._render_channel_send_html(
            _event("pending", calendar_target="Work"), "caldav-gateway", "a" * 32, None)
        assert "<th>Calendar</th><td>Work</td>" in configured
        unset = wg._render_channel_send_html(_event("pending", calendar_target=""),
                                             "caldav-gateway", "a" * 32, None)
        assert "the gateway's configured calendar" in unset


def test_a_span_never_runs_backwards():
    """Nothing validates end > start before an event is queued, so the card
    must not describe a range that cannot exist."""
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        same = wg._render_channel_send_html(
            _event("pending", start="2026-09-10", end="2026-09-10", all_day=True),
            "caldav-gateway", "a" * 32, None)
        assert "<th>When</th><td>Thu 10 Sep 2026 (all day)</td>" in same
        assert "Wed 09 Sep 2026" not in same
        backwards = wg._render_channel_send_html(
            _event("pending", start="2026-09-10T14:00:00", end="2026-09-09T14:00:00"),
            "caldav-gateway", "a" * 32, None)
        assert "<th>When</th><td>Thu 10 Sep 2026, 14:00</td>" in backwards


def test_event_status_page_talks_about_the_calendar():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(_event("approved"), "caldav-gateway", "a" * 32, None)
        assert "Added to the calendar." in out
        assert "Sent." not in out
        err = wg._render_channel_send_html(_event("error", error="calendar is read-only"),
                                           "caldav-gateway", "a" * 32, None)
        assert "could not create the event: calendar is read-only" in err


def test_unparsable_times_fall_back_to_the_raw_value():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(_event("pending", start="whenever", end="whenever"),
                                           "caldav-gateway", "a" * 32, None)
        assert "whenever" in out


def test_index_row_names_the_event_time():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_sends_index_html([
            {"account": "caldav-gateway", "request_id": "a" * 32, "subject": "Dentist",
             "to": "default", "category": "verify", "kind": "event",
             "start": "2026-09-03T14:00:00", "end": "2026-09-03T14:30:00", "all_day": False},
        ])
        assert "Thu 03 Sep 2026, 14:00 \u2013 14:30" in out
        assert "Dentist" in out


def test_messenger_page_is_unchanged():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        out = wg._render_channel_send_html(_detail("pending"), "whatsapp-gateway", "a" * 32, None)
        assert "<h1>Approve Whatsapp-Gateway Send</h1>" in out
        assert "<th>To</th><td>+15551112222</td>" in out
        assert '<pre class="msg-body">hello</pre>' in out
        assert "<th>Event</th>" not in out


def test_email_outcome_page_ends_like_a_messenger_send():
    """An approved e-mail lands on the same status page an approved messenger
    send does: green check, then on to the next request or the window closes."""
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        result = {"approved": "42", "sent": True, "from": "Agent <agent@example.org>",
                  "to": ["a@example.com", "b@example.com"], "subject": "Lunch"}
        out = wg._render_email_send_outcome_html(result, "ari", "42", None)
        assert "<h1>E-mail send</h1>" in out
        assert "<th>Recipients</th><td>a@example.com, b@example.com</td>" in out
        assert "<th>Subject</th><td>Lunch</td>" in out
        assert 'class="check"' in out and '<p id="st-note" class="meta">Sent.</p>' in out
        row = _status_row(out)
        assert row["data-status"] == "approved"
        assert "data-next" not in row and "data-poll" not in row
        # The messenger's approved page runs the very same script, from the
        # same kind of row.
        messenger = wg._render_channel_send_html(_detail("approved"), "whatsapp-gateway",
                                                 "a" * 32, None)
        assert out.count(SENDS_SCRIPT_TAG) == 1 and messenger.count(SENDS_SCRIPT_TAG) == 1
        assert _status_row(messenger)["data-status"] == "approved"
        with_next = wg._render_email_send_outcome_html(result, "ari", "42",
                                                       "/sends/signal-gateway/bbb")
        assert _status_row(with_next)["data-next"] == "/sends/signal-gateway/bbb"


def test_empty_list_after_a_decision_goes_back():
    """Deny lands on /sends/next; with nothing left it goes back where the
    approval link was tapped, the way an Allow does — the plain list does not."""
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        after = wg._render_sends_index_html([], leave=True)
        assert "No pending send requests." in after          # the no-script view
        assert "<body data-sends-leave>" in after and SENDS_SCRIPT_TAG in after
        assert "if (document.body.hasAttribute('data-sends-leave')) {\n    leave();" in SENDS_JS
        plain = wg._render_sends_index_html([])
        assert "<script" not in plain and "data-sends-leave" not in plain
        # The status page runs the very same way out.
        status = wg._render_channel_send_html(_detail("approved"), "whatsapp-gateway",
                                              "a" * 32, None)
        assert SENDS_SCRIPT_TAG in status
        assert "if (nextUrl) { location = nextUrl; return; }\n    leave();" in SENDS_JS


def _write_thread(tmp: Path, cid: str, title: str) -> None:
    import json as _json
    convs = tmp / "convs"
    convs.mkdir(parents=True, exist_ok=True)
    (convs / f"{cid}.json").write_text(_json.dumps({"id": cid, "title": title, "messages": []}))


def test_approval_page_links_back_to_the_asking_thread():
    """The way back to the thread that queued the send: the browser's own Back
    when that thread is where the tab came from, else a link to it — and both
    hand over the place in the thread the approval link was tapped at."""
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        cid = "c" * 32
        _write_thread(Path(tmp), cid, "Party <RSVP>")
        out = wg._render_channel_send_html(_detail("pending", thread=cid),
                                           "whatsapp-gateway", "a" * 32, None)
        link = (f'<a href="/conversations.html#conversation-{cid}" id="back-thread" '
                f'data-thread="{cid}">‹ Back to Party &lt;RSVP&gt;</a>')
        assert f"<nav>{link}{wg._NAV_HOME}" in out
        assert SENDS_SCRIPT_TAG in out
        # The script: Back when the latest non-/sends entry is this thread,
        # else the plain link; the place is handed over in the shelf's restore
        # format, by the return after a decision too.
        assert "var back = document.getElementById('back-thread');" in SENDS_JS
        assert "if (!o || threadOf(o.url) !== backId) return;" in SENDS_JS
        assert "primeReturn(backId);" in SENDS_JS
        assert "var SHELF_RESTORE_KEY = 'retinue.shelf.restore';" in SENDS_JS
        assert "{ key: 'thread:' + id, location: r.location, at: Date.now() }" in SENDS_JS
        assert "primeReturn(threadOf(o.url));" in SENDS_JS
        # No script in the page itself (the Content-Security-Policy).
        assert "<script>" not in out
        # E-mail approval, and the status page after the decision, alike.
        email = wg._render_send_single_html({"request_id": "42", "thread": cid}, "ari", None)
        assert link in email
        status = wg._render_channel_send_html(_detail("error", thread=cid, error="x"),
                                              "whatsapp-gateway", "a" * 32, None)
        assert link in status


def test_no_backlink_without_a_live_thread():
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp))
        none = wg._render_channel_send_html(_detail("pending"), "whatsapp-gateway", "a" * 32, None)
        gone = wg._render_channel_send_html(_detail("pending", thread="d" * 32),
                                            "whatsapp-gateway", "a" * 32, None)
        bogus = wg._render_channel_send_html(_detail("pending", thread="../x"),
                                             "whatsapp-gateway", "a" * 32, None)
        for out in (none, gone, bogus):
            assert 'id="back-thread"' not in out
            assert f'<nav>{wg._NAV_HOME}<a href="/sends">' in out


def test_thread_notes_where_an_approval_link_was_tapped():
    src = (REPO_ROOT / "webapp" / "components" / "conversation.js").read_text(encoding="utf-8")
    assert "const SENDS_RETURN_KEY = 'retinue.sends.return';" in src
    assert "var SENDS_RETURN_KEY = 'retinue.sends.return';" in SENDS_JS
    assert "if (link) this._noteSendsReturn(link);" in src
    assert "location: this.shelfLocation()," in src
    # The note is for that visit only: used up by the way back, and lapsing
    # when left behind.
    assert "if (Date.now() - (r.at || 0) < SENDS_RETURN_TTL_MS) return r;" in SENDS_JS
    assert "try { sessionStorage.removeItem(SENDS_RETURN_KEY); }" in SENDS_JS


# The return note's life, run for real (node): sends.js is loaded into a stub
# page with a sessionStorage, a history and a clock the harness controls.
_RETURN_HARNESS = r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const SRC = fs.readFileSync(process.argv[2], 'utf8');
const ID = 'c'.repeat(32), OTHER = 'd'.repeat(32);
const NOTE = 'retinue.sends.return', RESTORE = 'retinue.shelf.restore';
const MIN = 60 * 1000, NOW = 1700000000000;
const ORIGIN = 'https://dash.example';
const PLACE = { anchor: 'm7', offset: 12 };

// One page load of a /sends page. opts: note (the stored return note), leave
// (the empty list after a decision), backId (the page's #back-thread), from
// (the thread the tab came from, null for none). Returns what the page did.
function load(opts) {
  const store = new Map();
  if (opts.note) store.set(NOTE, JSON.stringify(opts.note));
  const sessionStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)); },
    removeItem: (k) => { store.delete(k); },
  };
  const out = { store, traversed: [], prevented: false, back: null };
  let click = null;
  if (opts.backId) {
    out.back = {
      href: '/conversations.html#conversation-' + opts.backId,
      getAttribute: (n) => (n === 'data-thread' ? opts.backId : null),
      addEventListener: (type, fn) => { if (type === 'click') click = fn; },
    };
  }
  const entries = [];
  if (opts.from) {
    entries.push({ key: 'k-thread', url: ORIGIN + '/conversations.html#conversation-' + opts.from });
  }
  entries.push({ key: 'k-send', url: ORIGIN + '/sends/acct/1' });
  const navigation = {
    currentEntry: { index: entries.length - 1 },
    entries: () => entries,
    traverseTo: (key) => { out.traversed.push(key); return { committed: Promise.resolve() }; },
  };
  class FakeDate extends Date { static now() { return NOW; } }
  const window = { navigation, close() {} };
  const context = {
    window, sessionStorage, navigation, URL, JSON, Date: FakeDate,
    location: { origin: ORIGIN, href: ORIGIN + '/sends/acct/1', replace() {} },
    document: {
      body: { hasAttribute: (n) => n === 'data-sends-leave' && !!opts.leave },
      getElementById: (id) => (id === 'back-thread' ? out.back : null),
    },
    setTimeout: () => 0, fetch: () => new Promise(() => {}),
  };
  vm.runInNewContext(SRC, context);
  out.click = () => click({
    defaultPrevented: false, button: 0,
    preventDefault() { out.prevented = true; },
  });
  out.restore = () => JSON.parse(store.get(RESTORE) || 'null');
  return out;
}
const note = (ageMs, id = ID) => ({
  id, location: PLACE, href: '/?x=1#conversation-' + id, at: NOW - ageMs,
});
let passed = 0;
function check(name, fn) { fn(); passed++; }

check('Back link, live note, thread is where the tab came from', () => {
  const p = load({ note: note(5 * MIN), backId: ID, from: ID });
  assert.equal(p.back.href, '/?x=1#conversation-' + ID);
  assert.ok(p.store.has(NOTE), 'reading the note does not use it up');
  p.click();
  assert.deepEqual(p.restore(), { key: 'thread:' + ID, location: PLACE, at: NOW });
  assert.ok(!p.store.has(NOTE), 'the way back uses the note up');
  assert.deepEqual(p.traversed, ['k-thread']);
  assert.ok(p.prevented);
});

check('Back link, live note, opened on its own: the plain link, place handed over', () => {
  const p = load({ note: note(5 * MIN), backId: ID, from: null });
  p.click();
  assert.deepEqual(p.restore(), { key: 'thread:' + ID, location: PLACE, at: NOW });
  assert.ok(!p.store.has(NOTE));
  assert.deepEqual(p.traversed, []);
  assert.ok(!p.prevented);
});

check('the note lives up to 30 minutes, not at 30', () => {
  const live = load({ note: note(30 * MIN - 1), backId: ID, from: ID });
  live.click();
  assert.ok(live.restore());
  const gone = load({ note: note(30 * MIN), backId: ID, from: ID });
  assert.equal(gone.back.href, '/conversations.html#conversation-' + ID,
    'an expired note does not move the link');
  assert.ok(!gone.store.has(NOTE), 'an expired note is cleared when read');
  gone.click();
  assert.equal(gone.restore(), null, 'no place handed over');
  assert.deepEqual(gone.traversed, ['k-thread'], 'Back still goes back');
});

check('a note of another thread is left alone', () => {
  const p = load({ note: note(MIN, OTHER), backId: ID, from: ID });
  p.click();
  assert.equal(p.restore(), null);
  assert.ok(p.store.has(NOTE));
});

check('the automatic return hands the place over and uses the note up', () => {
  const p = load({ note: note(5 * MIN), leave: true, from: ID });
  assert.deepEqual(p.restore(), { key: 'thread:' + ID, location: PLACE, at: NOW });
  assert.ok(!p.store.has(NOTE));
  assert.deepEqual(p.traversed, ['k-thread']);
});

check('the automatic return with an expired note just goes back', () => {
  const p = load({ note: note(31 * MIN), leave: true, from: ID });
  assert.equal(p.restore(), null);
  assert.ok(!p.store.has(NOTE));
  assert.deepEqual(p.traversed, ['k-thread']);
});

console.log(`${passed} return-note checks passed`);
"""


def test_return_note_lapses_and_is_used_up():
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the return-note behaviour test needs it")
        return
    with tempfile.TemporaryDirectory() as tmp:
        harness = Path(tmp) / "harness.mjs"
        harness.write_text(_RETURN_HARNESS, encoding="utf-8")
        proc = subprocess.run(
            [node, str(harness), str(REPO_ROOT / "webapp" / "gateway" / "sends.js")],
            capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr or proc.stdout


def test_a_hanging_imap_scan_does_not_hold_the_sends_pages():
    """The legacy e-mail queue is read over IMAP; a mail server that hangs
    used to hold every /sends page (list, approval page, status poll) with
    it. A scan that is slower than the wait is answered with its account's
    last scan, and finishes in the background for the next view."""
    import threading
    import time as _time
    with tempfile.TemporaryDirectory() as tmp:
        gw = _load_gateway(Path(tmp))
        release = threading.Event()
        calls = []

        def slow_scan(cfg):
            calls.append(1)
            if not release.wait(5):
                raise AssertionError("never released")
            return [{"request_id": "7", "subject": "draft", "to": "a@b.example"}]

        saved = (gw.ec.list_pending_sends, gw.ec.policy_accounts, gw._ec_config,
                 gw._CHANNEL_GATEWAYS)
        gw.ec.list_pending_sends = slow_scan
        gw.ec.policy_accounts = lambda: [None, "work"]
        gw._ec_config = lambda account: account
        gw._CHANNEL_GATEWAYS = {}
        try:
            start = _time.monotonic()
            assert gw._legacy_pending([None, "work"], wait=0.3) == []
            took = _time.monotonic() - start
            # Both accounts scanned at once: one shared wait, not one each.
            assert took < 0.6, took
            assert len(calls) == 2, calls
            # A view while the scans still run starts no second scan.
            assert gw._legacy_pending([None, "work"], wait=0.05) == []
            assert len(calls) == 2, calls
            release.set()
            for _ in range(50):
                if not gw._legacy_pending_running:
                    break
                _time.sleep(0.02)
            # The finished scans are what the next view shows.
            gw.ec.list_pending_sends = lambda cfg: [
                {"request_id": "7", "subject": "draft", "to": "a@b.example"}]
            got = gw._all_pending()
            assert sorted(p["account"] for p in got) == ["default", "work"], got
        finally:
            release.set()
            (gw.ec.list_pending_sends, gw.ec.policy_accounts, gw._ec_config,
             gw._CHANNEL_GATEWAYS) = saved


def test_a_decided_request_leaves_a_stale_scan():
    """A request the user approved or denied a moment ago is left out of the
    list even while the account's last (or a running) scan still holds it:
    "next" after a Deny must not lead straight back to the gone draft."""
    with tempfile.TemporaryDirectory() as tmp:
        gw = _load_gateway(Path(tmp))
        saved = (gw.ec.list_pending_sends, gw._ec_config)
        gw.ec.list_pending_sends = lambda cfg: [
            {"request_id": "7", "subject": "a"}, {"request_id": "8", "subject": "b"}]
        gw._ec_config = lambda account: account
        try:
            assert [p["request_id"] for p in gw._legacy_pending([None], wait=2)] == ["7", "8"]
            gw._forget_legacy_pending("default", "7")
            assert [p["request_id"] for p in gw._legacy_pending([None], wait=2)] == ["8"]
            assert [p["request_id"] for p in gw._legacy_pending(["work"], wait=2)] == ["7", "8"]
        finally:
            gw.ec.list_pending_sends, gw._ec_config = saved


def main() -> int:
    tests = [test_sending_page_polls_with_spinner,
             test_sending_page_with_next_shows_button,
             test_approved_page_shows_check_and_advances,
             test_error_page_shows_gateway_error,
             test_retracted_page_says_the_agent_took_it_back,
             test_approval_page_skip_only_with_next,
             test_event_approval_page_shows_the_event,
             test_event_without_description_says_so,
             test_all_day_event_reads_as_a_span_of_days,
             test_named_calendar_is_shown,
             test_event_status_page_talks_about_the_calendar,
             test_agenda_lists_the_day_and_flags_the_clash,
             test_agenda_says_when_the_days_are_empty_or_unreadable,
             test_overlap_rules,
             test_offsets_are_read_in_the_configured_display_zone,
             test_an_unknown_display_zone_falls_back_to_utc,
             test_a_span_across_the_dst_fold_is_not_backwards,
             test_agenda_window_follows_the_rendered_day,
             test_a_span_never_runs_backwards,
             test_agenda_window_covers_only_the_days_the_event_touches,
             test_agenda_read_is_bounded_in_time_and_size,
             test_agenda_read_asks_the_gateway_for_the_right_window,
             test_unparsable_times_fall_back_to_the_raw_value,
             test_index_row_names_the_event_time,
             test_messenger_page_is_unchanged,
             test_email_outcome_page_ends_like_a_messenger_send,
             test_empty_list_after_a_decision_goes_back,
             test_approval_page_links_back_to_the_asking_thread,
             test_no_backlink_without_a_live_thread,
             test_thread_notes_where_an_approval_link_was_tapped,
             test_return_note_lapses_and_is_used_up,
             test_a_hanging_imap_scan_does_not_hold_the_sends_pages,
             test_a_decided_request_leaves_a_stale_scan]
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
