#!/usr/bin/env python3
"""Checks for the CalDAV gateway's read-only mode (CALDAV_ICS_URL): a calendar
read from an iCal address, such as Google Calendar's secret address, and new
events handed out as .ics files instead of written.

The feed is never downloaded: _download_ics is replaced by the sample below.
Reading it needs icalendar and recurring_ical_events (dependencies of caldav,
in the gateway's image); without them those checks are skipped and the .ics
writing is still checked as text.

    python3 tests/test_caldav_ics.py
"""
import datetime
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"

FEED = b"""BEGIN:VCALENDAR\r
VERSION:2.0\r
PRODID:-//Google Inc//Google Calendar 70.9054//EN\r
X-WR-CALNAME:Reto\r
BEGIN:VEVENT\r
UID:weekly@google.com\r
DTSTART:20261201T090000Z\r
DTEND:20261201T093000Z\r
RRULE:FREQ=WEEKLY;COUNT=10\r
SUMMARY:Stand-up\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:dentist@google.com\r
DTSTART:20261210T140000Z\r
DTEND:20261210T143000Z\r
SUMMARY:Dentist\r
LOCATION:Bahnhofstrasse 1\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:holiday@google.com\r
DTSTART;VALUE=DATE:20261224\r
DTEND;VALUE=DATE:20261227\r
SUMMARY:Holidays\r
END:VEVENT\r
END:VCALENDAR\r
"""


def _load(tmp):
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    for key in ("CALDAV_SERVER_URL", "CALDAV_USERNAME", "CALDAV_PASSWORD", "CALDAV_GATEWAY_TOKEN"):
        os.environ.pop(key, None)
    os.environ["CALDAV_ICS_URL"] = "https://calendar.example.org/private-abc/basic.ics"
    os.environ["CALDAV_PENDING_SENDS_DIR"] = str(tmp)
    # The strictest policy: a read-only calendar's .ics is never held back.
    os.environ["CALDAV_SEND_POLICY"] = json.dumps([{"account": "*", "category": "verify"}])
    spec = importlib.util.spec_from_file_location("caldav_gateway_ics_under_test", SCRIPTS_DIR / "caldav-gateway.py")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        # Read at import: gone again, so no other test loads a read-only gateway.
        os.environ.pop("CALDAV_ICS_URL", None)
    module._download_ics = lambda: FEED
    return module


def _can_read(gw) -> bool:
    if gw.icalendar is None:
        print("skip: icalendar / recurring_ical_events not installed")
        return False
    return True


def test_health_and_calendars():
    with tempfile.TemporaryDirectory() as tmp:
        gw = _load(tmp)
        assert gw._ics_mode()
        snap = gw._health_snapshot()
        assert snap["configured"] is True and snap["read_only"] is True and snap["needs_repair"] is False
        if not _can_read(gw):
            return
        cals = gw._calendars_snapshot()
        assert cals["calendars"] == [{"id": "ics", "url": "", "name": "Reto"}], cals
        assert cals["write_target"] is None and cals["read_only"] is True
        gw._probe_once()
        assert gw._health_snapshot()["connected"] is True
    print("ok: health and calendars of a read-only calendar")


def test_reads_expand_recurring_events():
    with tempfile.TemporaryDirectory() as tmp:
        gw = _load(tmp)
        if not _can_read(gw):
            return
        utc = datetime.timezone.utc
        events = gw._list_events_on_server(datetime.datetime(2026, 12, 7, tzinfo=utc),
                                           datetime.datetime(2026, 12, 26, tzinfo=utc))
        summaries = [e["summary"] for e in events]
        assert summaries.count("Stand-up") == 3, summaries  # 8th, 15th, 22nd
        assert "Dentist" in summaries and "Holidays" in summaries
        dentist = next(e for e in events if e["summary"] == "Dentist")
        assert dentist["location"] == "Bahnhofstrasse 1" and dentist["calendar"] == "Reto"
        assert events == sorted(events, key=gw._event_sort_key)
        assert gw._find_event_by_uid("dentist@google.com")["summary"] == "Dentist"
        assert gw._find_event_by_uid("weekly@google.com")["recurring"] is True
        assert gw._find_event_by_uid("nope") is None
        try:
            gw._list_events_on_server(datetime.datetime(2026, 12, 7, tzinfo=utc),
                                      datetime.datetime(2026, 12, 8, tzinfo=utc), "Work")
        except gw.BadRequest:
            pass
        else:
            raise AssertionError("a calendar the feed does not hold is a bad request")
    print("ok: reads from the feed, recurring events expanded")


def test_the_event_file():
    with tempfile.TemporaryDirectory() as tmp:
        gw = _load(tmp)
        desc = "Line one; with, commas\nLine two " + "ä" * 60
        uid, text = gw._ics_event("Zahnarzt", "2026-12-10T15:00:00+01:00", "2026-12-10T15:30:00+01:00", False, desc)
        assert text.endswith("\r\n") and "\r\nBEGIN:VEVENT\r\n" in text
        assert "DTSTART:20261210T140000Z" in text and "DTEND:20261210T143000Z" in text
        assert f"UID:{uid}" in text
        for line in text.split("\r\n"):
            assert len(line.encode("utf-8")) <= 75, line
        _, day = gw._ics_event("Holidays", "2026-12-24", "2026-12-27", True, "")
        assert "DTSTART;VALUE=DATE:20261224" in day and "DTEND;VALUE=DATE:20261227" in day
        assert gw._ics_filename("Zahnarzt / Kontrolle", "2026-12-10T15:00:00+01:00") == "2026-12-10-Zahnarzt-Kontrolle.ics"
        if gw.icalendar is not None:
            parsed = gw.icalendar.Calendar.from_ical(text)
            ev = next(iter(parsed.walk("VEVENT")))
            assert str(ev["DESCRIPTION"]) == desc
            assert ev["DTSTART"].dt == datetime.datetime(2026, 12, 10, 14, tzinfo=datetime.timezone.utc)
    print("ok: the .ics file of a new event")


def test_create_event_hands_out_the_file():
    """Over HTTP, through caldav-push.py: the event comes back as a file, saved
    where the script says, with no approval queued."""
    with tempfile.TemporaryDirectory() as tmp:
        gw = _load(tmp)
        server = ThreadingHTTPServer(("127.0.0.1", 0), gw._PushHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            out_dir = Path(tmp) / "events"
            env = dict(os.environ, CALDAV_GATEWAY_TOKEN="")
            run = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "caldav-push.py"), "Dentist",
                 "--start", "2026-12-10T15:00:00", "--end", "2026-12-10T15:30:00", "--tz", "Europe/Zurich",
                 "--ics-dir", str(out_dir), "--url", f"http://127.0.0.1:{server.server_port}/create-event"],
                capture_output=True, text=True, env=env, timeout=30)
            assert run.returncode == 0, run.stderr
            files = list(out_dir.glob("*.ics"))
            assert [f.name for f in files] == ["2026-12-10-Dentist.ics"], files
            assert "DTSTART:20261210T140000Z" in files[0].read_text()
            assert str(files[0]) in run.stdout and "--reply-attach" in run.stdout, run.stdout
            assert gw._list_pending_sends_store() == [], "nothing queued for approval"
        finally:
            server.shutdown()
    print("ok: /create-event hands out the .ics, caldav-push.py saves it")


def main():
    test_health_and_calendars()
    test_reads_expand_recurring_events()
    test_the_event_file()
    test_create_event_hands_out_the_file()
    print("\nAll read-only calendar checks passed.")


if __name__ == "__main__":
    main()
