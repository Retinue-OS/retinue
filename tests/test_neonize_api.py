#!/usr/bin/env python3
"""Checks that the installed neonize still offers what the WhatsApp gateway calls.

neonize is pinned in whatsapp-gateway/Dockerfile and bumped often, by hand or
by the check-neonize workflow, because WhatsApp retires old client versions
("Client outdated (405)"). A bump that renames an event, a client method or a
keyword the gateway passes would only show once the rebuilt gateway runs. This
test catches that in CI: it imports neonize and checks every name and keyword
scripts/whatsapp-gateway.py relies on, without connecting anywhere.

Without neonize installed (a plain local run) it reports a skip and passes;
CI installs the Dockerfile's pin (tests.yml) and the candidate version
(check-neonize.yml) first. neonize needs libmagic at import time.

    python3 tests/test_neonize_api.py
"""
import inspect
import sys

try:
    import neonize  # noqa: F401
except ImportError as exc:
    print(f"SKIP: neonize not importable ({exc})")
    sys.exit(0)

from neonize.client import NewClient
from neonize.utils import build_jid
import neonize.events as events

failures = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        failures.append(what)


def params(fn):
    return inspect.signature(fn).parameters


# Events the gateway registers handlers for (_start_bridge). The optional ones
# are guarded by try/except ImportError there, but losing one silently drops
# a health signal, so a bump must keep them too.
for name in ("ConnectedEv", "MessageEv", "PairStatusEv", "DisconnectedEv",
             "ClientOutdatedEv", "ConnectFailureEv", "LoggedOutEv"):
    check(hasattr(events, name), f"neonize.events.{name}")

# NewClient(db_path, uuid=...): the first positional argument is the session
# database; the uuid keyword pins the store's identity.
init = params(NewClient.__init__)
check("uuid" in init, "NewClient(..., uuid=)")

# client.event / client.qr are set per instance from neonize.events.Event:
# `@client.event(SomeEv)` is Event.__call__, `@client.qr` is Event.qr.
event_cls = getattr(events, "Event", None)
check(event_cls is not None and callable(getattr(event_cls, "__call__", None))
      and callable(getattr(event_cls, "qr", None)),
      "neonize.events.Event (client.event(...) and client.qr)")

for name in ("connect", "disconnect", "send_message",
             "build_image_message", "build_video_message",
             "build_document_message", "download_any", "get_pn_from_lid",
             "get_me"):
    check(callable(getattr(NewClient, name, None)), f"NewClient.{name}")

# The IQ probe needs at least one of these.
check(any(callable(getattr(NewClient, n, None))
          for n in ("get_user_info", "get_user_devices")),
      "NewClient.get_user_info or get_user_devices")

# Keywords the gateway passes (_perform_send).
if callable(getattr(NewClient, "send_message", None)):
    check("message" in params(NewClient.send_message), "send_message(message=)")
for name in ("build_image_message", "build_video_message"):
    fn = getattr(NewClient, name, None)
    if callable(fn):
        check("caption" in params(fn), f"{name}(caption=)")
fn = getattr(NewClient, "build_document_message", None)
if callable(fn):
    p = params(fn)
    for kw in ("filename", "caption", "mimetype"):
        check(kw in p, f"build_document_message({kw}=)")

# client.contact.get_all_contacts(): client.contact is a ContactStore.
import neonize.client as nc  # noqa: E402

store = getattr(nc, "ContactStore", None)
check(store is not None and callable(getattr(store, "get_all_contacts", None)),
      "ContactStore.get_all_contacts")

# build_jid(user, server) — used for both phone-number and LID JIDs.
try:
    jid = build_jid("41000000000", "lid")
    check(getattr(jid, "User", None) == "41000000000" and getattr(jid, "Server", None) == "lid",
          "build_jid(user, server)")
except Exception as exc:  # noqa: BLE001
    check(False, f"build_jid(user, server): {exc}")

if failures:
    print(f"\n{len(failures)} neonize API check(s) failed")
    sys.exit(1)
print("\nneonize API matches the gateway")
