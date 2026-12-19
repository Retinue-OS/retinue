#!/usr/bin/env python3
"""The sweep's schedule and its durable queue (scripts/chat_sweep.py,
docs/chat-triage.md "When it runs"), without a gateway:

- the format: rules, day ranges and lists (wrapping), windows with an
  interval, single slots, `off`; every malformed rule refused, naming it;
- the default: hourly 07–19 on weekdays, every three hours in the evening
  and at weekends, nothing at night — its first slot picks up the night;
- latest/next/due: one slot per tick however many passed, none twice;
- DeferredTurns: an instructed arrival waiting for the sweep survives a
  restart, a repeat is no second record, a removal is durable.

Standalone, no third-party deps:

    python3 tests/test_chat_sweep.py
"""
import importlib.util
import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "chat_sweep.py"


def _load():
    spec = importlib.util.spec_from_file_location("chat_sweep", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cs = _load()
TZ = ZoneInfo("Europe/Zurich")
# 2026-12-14 is a Monday.
MON = datetime(2026, 12, 14, tzinfo=TZ)


def at(day_offset, hh, mm=0):
    return (MON + timedelta(days=day_offset)).replace(hour=hh, minute=mm)


def hours(rules, day_offset):
    return [m / 60 for m in cs.slots_on(rules, (MON + timedelta(days=day_offset)).date())]


def test_default_schedule():
    rules = cs.parse_schedule(cs.DEFAULT_SCHEDULE)
    # Weekdays: hourly 07–19, then 22 (19–22 every 3 h: 19 once, 22).
    assert hours(rules, 0) == [7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 22], hours(rules, 0)
    assert hours(rules, 4) == hours(rules, 0), "Friday is a weekday"
    # Weekends: 08–22 every 3 h.
    assert hours(rules, 5) == [8, 11, 14, 17, 20], hours(rules, 5)
    assert hours(rules, 6) == hours(rules, 5)
    # Nothing at night: the first slot after Monday 22:00 is Tuesday 07:00,
    # which picks up the night; Friday night's is Saturday 08:00.
    assert cs.next_slot(rules, at(0, 22)) == at(1, 7)
    assert cs.next_slot(rules, at(0, 23, 30)) == at(1, 7)
    assert cs.next_slot(rules, at(4, 22, 1)) == at(5, 8)
    assert cs.next_slot(rules, at(6, 20)) == at(7, 7), "Sunday evening → Monday 07:00"
    assert cs.latest_slot(rules, at(1, 3)) == at(0, 22), "at 3 a.m. the last slot was 22:00"


def test_format():
    r = cs.parse_schedule("daily 09:30")
    assert all(cs.slots_on(r, (MON + timedelta(days=d)).date()) == [9 * 60 + 30] for d in range(7))
    r = cs.parse_schedule("mon,wed,fri 08-12/2h; sat 10")
    assert hours(r, 0) == [8, 10, 12] and hours(r, 1) == [] and hours(r, 2) == [8, 10, 12]
    assert hours(r, 5) == [10] and hours(r, 6) == []
    r = cs.parse_schedule("fri-mon 20-24/2h")
    assert hours(r, 4) == [20, 22] and hours(r, 0) == [20, 22] and hours(r, 2) == [], \
        "a day range wraps; 24 ends a window and is no slot"
    r = cs.parse_schedule("tue 07:00-08:00/30m")
    assert hours(r, 1) == [7, 7.5, 8]
    # Overlapping rules: each slot once.
    r = cs.parse_schedule("mon 07-09/1h; mon 08")
    assert hours(r, 0) == [7, 8, 9]
    for off in ("off", "OFF", "", "  ", "none", "0", None):
        assert cs.parse_schedule(off) == [], off
    assert cs.next_slot([], at(0, 9)) is None and cs.latest_slot([], at(0, 9)) is None


def test_refusals():
    for bad in ("mon", "monday 07-19/1h", "mon 07-19", "mon 19-07/1h", "mon 07-19/0h",
                "mon 07-19/1d", "mon 25", "mon 24", "mon 07:60", "mon-xyz 07", "mon 07 08",
                "mon 07-/1h", "mon 7-24:30/1h", ";"):
        try:
            cs.parse_schedule(bad)
        except ValueError as exc:
            assert str(exc), bad
        else:
            raise AssertionError(f"accepted {bad!r}")


def test_due_one_slot_per_tick():
    rules = cs.parse_schedule(cs.DEFAULT_SCHEDULE)
    # Never handled: the newest slot is due.
    assert cs.due(rules, at(0, 9, 10), None) == at(0, 9)
    # Handled: not again within the hour; the next one when it comes.
    assert cs.due(rules, at(0, 9, 59), at(0, 9)) is None
    assert cs.due(rules, at(0, 10), at(0, 9)) == at(0, 10)
    # Away for hours: one sweep, for the newest slot, not one per slot missed.
    assert cs.due(rules, at(0, 15, 20), at(0, 9)) == at(0, 15)
    # At night nothing is due after the 22:00 slot was handled.
    assert cs.due(rules, at(1, 2), at(0, 22)) is None
    assert cs.due(rules, at(1, 7, 0), at(0, 22)) == at(1, 7)


def test_deferred_turns_survive_a_restart():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sweep-deferred.json"
        q = cs.DeferredTurns(path)
        rec = {"message_id": "m1", "entry": {"sender": "a@example.org", "text": "hi"},
               "seq": 3, "read_seq": 1, "ring": True}
        assert q.add("email:x", rec) is True
        assert q.add("email:x", dict(rec)) is False, "a repeated offer is no second record"
        noid = {"entry": {"sender": "+41790000000", "ts": "2026-12-18T10:00:00Z",
                          "text": "no id"}}
        assert q.add("signal:+41790000000", noid) is True
        # A retried POST of a message without an id is no second record
        # either: keyed by a fingerprint of the message, not minted afresh.
        assert q.add("signal:+41790000000", dict(noid)) is False, "a retry without an id"
        assert len(q.pending()) == 2
        other = {"entry": dict(noid["entry"], text="another")}
        assert cs.fingerprint("signal:+41790000000", other["entry"]) != \
            cs.fingerprint("signal:+41790000000", noid["entry"])
        again = cs.DeferredTurns(path)
        pending = again.pending()
        assert [c for c, _ in pending] == ["email:x", "signal:+41790000000"], pending
        assert pending[0][1]["key"] == "m1" and pending[0][1]["attempts"] == 0
        assert pending[1][1]["key"].startswith("nomid-"), "a message without an id gets a key"
        assert again.chats() == {"email:x", "signal:+41790000000"}
        again.update("email:x", "m1", attempts=1, ring=False)
        again.remove("signal:+41790000000", pending[1][1]["key"])
        third = cs.DeferredTurns(path)
        assert third.chats() == {"email:x"}
        assert third.pending()[0][1]["attempts"] == 1 and third.pending()[0][1]["ring"] is False
        third.remove("email:x", "m1")
        assert cs.DeferredTurns(path).pending() == []
        # A broken file starts empty rather than failing the gateway.
        path.write_text("{not json", "utf-8")
        assert cs.DeferredTurns(path).pending() == []
        path.write_text(json.dumps({"chats": {"c": [{"no": "key"}, "x"]}}), "utf-8")
        assert cs.DeferredTurns(path).pending() == []


def main() -> int:
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all chat-sweep tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
