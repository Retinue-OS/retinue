#!/usr/bin/env python3
"""Integration checks for the web-gateway's messenger-chat API.

Runs the REAL web-gateway handler on a local port, pointed at a tiny mock
SPARQL server (canned sparql-results+json, so the exact queries the gateway
sends are exercised and captured) and a mock channel gateway (asserting the
direct user-send contract and serving token-gated media). Covers:

- GET /chats and /chats/<id>/messages shaping against the fixture contract
  (webapp/README.md on the chats-ui branch), including ?before paging and the
  media-URL rewrite to the authenticated proxy;
- the media proxy (GET /chats/media/<slug>/<id>): a blob is served by the
  content type its sender declared, read strictly — the inline-safe images,
  audio, video, PDF and plain text in place, everything else (and every type
  that does not read as one) as a download, never sniffed, a relayed error
  included — and a blob another account of the channel holds is still found;
- the notify rail (POST /internal/chats/inbound): open-vs-token auth, the
  un-archive-unless-muted rule, held-gate and muted silence, a follow-up
  arrival pushing like the first, and echoes advancing the read watermark;
- the forward path landing in the chat, not in triage: an arrival whose caller
  offers to hand it over is accepted — the chat has it, the gateway stops, held
  classes included — and a turn runs on top of that only for a **VIP sender**,
  which is a fact about the person and holds in a group exactly as in a 1:1;
  the turn's prompt carries the arrival's own text (delimited as data) and the
  chat note, asks for the message to be filed as well as answered, and never
  asks the user to rule on a correspondent, while a non-VIP, an event with no
  handover and a switched-off rail run no turn (and the last answers nothing at
  all, so the gateway keeps its own forward), the same
  message id is only ever worked once however often the rail delivers it,
  arrivals during a turn fold into one follow-up without losing a job, a reply
  that could not be stored fails its job rather than reporting delivery, and
  the turn pushes nothing the arrival has already pushed;
- the read mark as POST /chats/<id>/read answers it (the three groups, the
  derivation and the undo have their own file, tests/test_chat_read.py), the
  version-guarded draft (409), agent staging;
- POST /chats/<id>/flags: archiving takes a chat out of the list and an
  arrival brings it back, muting archives it in the same breath and keeps it
  out however busy it gets, un-muting leaves it archived, restoring clears
  both, and a non-boolean is refused; and a mute racing an arrival never
  half-applies (the server is threaded, so the un-archive decides under the
  state lock rather than from a snapshot);
- POST /chats/<id>/companion: idempotent create-or-get, the id surfacing on the
  ChatSummary, and the thread staying out of the default conversation list;
- POST /chats/<id>/send: the message reaches the gateway as author "user"
  with nothing that skips its send policy — under `verify` it is queued and
  released through the gateway's own approve call in the same request — the
  draft clears,
  the watermark advances, and the sent message is returned and visible in the
  merged view before the store knows it (the overlay);
- the life store down: the last good list is served for a bounded while
  (reads made meanwhile still clear badges), then an honest 502 — never a raw
  fallback.

Standalone (stdlib + the gateway module's own deps):

    python3 tests/test_chat_api.py
"""
import base64
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import types
from datetime import datetime, timedelta, timezone
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"

KB = "https://w3id.org/retinue/kb#"
T_IN = KB + "InboundMessage"
T_OUT = KB + "OutboundMessage"

MARA = "+41794456312"
CHAT1 = "signal:" + MARA
WA_KEY = "123456@g.us"
CHAT2 = "whatsapp:" + WA_KEY
# Two accounts of one channel, for the merge cases: the same chat key under
# each must stay two chats (see test_accounts_do_not_merge).
ACCT_A = "+41791112233"   # the mock gateway's own account
ACCT_B = "+41764445566"   # a second, unregistered account of the same channel
# Its own peer, untouched by the other tests' sends and overlay entries.
MERGE_PEER = "+41791230000"
# A peer of the store-outage test alone, so its unread count is never read
# down by another test first (see test_store_down_serves_recent_list).
STALE_PEER = "+41791239999"
MID_ATT = "ab" * 16   # recorded as a host-free urn:retinue:media:… (today's shape)
MID_ATT2 = "cd" * 16  # the blob the mock gateway "stores" for an images send
MID_ATT3 = "ef" * 16  # a legacy http://<service>/media/<id> record on disk
MID_SIB = "12" * 16   # a blob only the channel's second account holds
MID_NONE = "34" * 16  # a blob no gateway holds
SIB_ACCOUNT = "+41765550000"  # the second Signal account (see _MockSibling)
TS0, TS1, TS2, TS3 = ("2026-08-27T06:00:00Z", "2026-08-27T07:00:00Z",
                      "2026-08-27T07:05:00Z", "2026-08-27T07:12:00Z")
W_TS = "2026-08-26T18:00:00Z"

# Mutable canned state the mock servers consult.
STATE: dict = {"fail": False, "queries": [], "gw_requests": [], "sent": [],
               # The mock gateway's reported identity: chat routing sends only
               # through an inbox-mode account (see test_control_gateway_refused).
               "gw_mode": "inbox", "gw_account": "+41791112233",
               # The mock account's send policy: "allow" sends on the first
               # hop, anything else queues and must be approved.
               "gw_policy": "allow", "pending": {}, "approved": [],
               # The blobs the mock gateway holds; anything else is a 404,
               # exactly as a real gateway answers for media it never stored.
               "gw_media": {MID_ATT, MID_ATT2, MID_ATT3},
               # The Content-Type header values the mock gateway answers a
               # blob with, by id: what its sender declared. image/jpeg for
               # a blob not listed (see _stated_blob).
               "gw_stated": {},
               # The second account's mock (mode, request log).
               "sib_mode": "inbox", "sib_requests": [],
               # When set, an approved send never leaves "sending" — the
               # gateway that does not confirm in time.
               "gw_never_confirms": False,
               # When set, replaces the canned chat-list rows for one test.
               "list_rows": None,
               # When set, replaces the canned per-chat message rows.
               "msg_rows": None,
               # The user's own latest message per chat, as the reply-marks
               # query finds it in the ledgers: (chat key, account, ts) rows.
               "replied_rows": [],
               # What each queued send will produce once it completes.
               "outcomes": {}}


def _iso_now(offset=0.0):
    from datetime import datetime, timedelta, timezone
    return ((datetime.now(timezone.utc) + timedelta(seconds=offset))
            .isoformat(timespec="seconds").replace("+00:00", "Z"))


def _cell(value):
    return {"value": value}


def _lit_row(**kw):
    return {k: _cell(v) for k, v in kw.items() if v is not None}


class _MockSparql(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8")
        query = urllib.parse.parse_qs(body).get("query", [""])[0]
        STATE["queries"].append(query)
        # True fails every query; a string only those that contain it — one
        # query of a rebuild failing while the others answer.
        fail = STATE["fail"]
        if fail is True or (isinstance(fail, str) and fail in query):
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"boom")
            return
        if "VALUES (?chat ?account ?cut)" in query:
            bindings = self._unread(query)
        elif "VALUES ?author" in query:
            bindings = self._replied(query)
        elif 'k:author "agent"' in query:
            # The chats an agent wrote in (the Participated filter).
            bindings = [_lit_row(chat=key, account=acct)
                        for key, acct in STATE.get("agent_rows") or []]
        elif "MAX(?ts0)" in query:
            bindings = self._chat_heads()
        elif "VALUES ?m {" in query:
            bindings = self._records(query)
        elif "VALUES ?att" in query:
            bindings = self._media_meta(query)
        else:
            bindings = self._messages(query)
        # The live store's quirk, reproduced: QLever leaves a GROUP_CONCAT over
        # IRI values unbound (the cell is absent, not ""), so attachments only
        # reach a row when the query concatenates STR(?att). Verified on the
        # deployment; without this the mock would keep passing a query that
        # never shows a single picture in production.
        if "GROUP_CONCAT(STR(?att)" not in query:
            bindings = [{k: v for k, v in row.items() if k != "atts"}
                        for row in bindings]
        payload = json.dumps({"results": {"bindings": bindings}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/sparql-results+json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    # The canned chat list: one row per chat with its latest message, in the
    # flat shape the tests author (and override via STATE["list_rows"]). The
    # gateway reads the list in two queries — the head message per chat, then
    # the heads' records as (m, p, o) rows — so both are derived from here:
    # row i heads the mock message IRI urn:mock:head:<i>.
    def _chat_list(self):
        if STATE.get("list_rows") is not None:
            return STATE["list_rows"]
        att_url = f"urn:retinue:media:signal:{MID_ATT}"
        return [
            _lit_row(chat=MARA, channel="signal", ts=TS3, type=T_IN,
                     text="Und: chunnsch immer no?", sender=MARA, atts=att_url),
            _lit_row(chat=WA_KEY, channel="whatsapp", ts=W_TS, type=T_IN,
                     text="Letzter Aufruf", sender="4176", atts=""),
        ]

    @staticmethod
    def _head_iri(index):
        return f"urn:mock:head:{index}"

    def _chat_heads(self):
        return [_lit_row(m=self._head_iri(i), chat=row["chat"]["value"],
                         account=(row.get("account") or {"value": ""})["value"],
                         ts=row["ts"]["value"])
                for i, row in enumerate(self._chat_list())]

    def _records(self, query):
        """The (m, p, o) rows of the asked-for head messages, from the flat
        canned rows — one attachment row per URL, as the ledger holds them."""
        import re
        asked = set(re.findall(r"<([^>]+)>", query.split("VALUES ?m {", 1)[1].split("}", 1)[0]))
        rdf_type = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
        flat = {"channel": KB + "channel", "text": KB + "text",
                "sender": KB + "sender", "author": KB + "author",
                "mid": KB + "messageId", "type": rdf_type}
        out = []
        for i, row in enumerate(self._chat_list()):
            m = self._head_iri(i)
            if m not in asked:
                continue
            for key, predicate in flat.items():
                if key in row:
                    out.append(_lit_row(m=m, p=predicate, o=row[key]["value"]))
            ts_pred = KB + ("sentAt" if row.get("type", {}).get("value") == T_OUT
                            else "receivedAt")
            out.append(_lit_row(m=m, p=ts_pred, o=row["ts"]["value"]))
            if (row.get("account") or {}).get("value"):
                out.append(_lit_row(m=m, p=KB + "account", o=row["account"]["value"]))
            for url in (row.get("atts") or {"value": ""})["value"].split(" "):
                if url:
                    out.append(_lit_row(m=m, p=KB + "attachment", o=url))
        return out

    def _media_meta(self, query):
        # What the gateways stated about their blobs, on the media IRIs: the
        # URN record carries a full statement, the legacy URL record none
        # (written before the statements existed, gateway not yet restarted).
        import re
        asked = re.findall(r"<([^>]+)>", query.split("VALUES ?att", 1)[1].split("}", 1)[0])
        stated = {f"urn:retinue:media:signal:{MID_ATT}":
                  dict(ct="image/jpeg", size="717", w="320", h="420", name="IMG_0042.jpg"),
                  f"urn:retinue:media:signal:{MID_ATT2}": dict(ct="image/png", size="2048")}
        return [_lit_row(att=iri, **stated[iri]) for iri in asked if iri in stated]

    def _replied(self, query):
        # The user's own latest message per chat. Nothing by default: these
        # canned chats hold none, so their counts follow the read mark alone.
        return [_lit_row(chat=key, account=acct, replied=ts)
                for key, acct, ts in STATE.get("replied_rows") or []]

    def _unread(self, query):
        # Canned semantics: a chat whose injected cutoff is still the epoch has
        # never been read (full count); a real cutoff means it was caught up.
        # Rows are (key, account, cutoff) — the account is part of the row key,
        # so a count comes back tagged with the account it was asked for.
        import re
        rows = re.findall(
            r'\("((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"\s+"([^"]+)"\^\^', query)
        counts = {(MARA, ""): "2", (WA_KEY, ""): "1",
                  (MERGE_PEER, ACCT_A): "2", (MERGE_PEER, ACCT_B): "1",
                  (STALE_PEER, ""): "3"}
        return [_lit_row(chat=key, account=acct, n=counts[(key, acct)])
                for key, acct, cut in rows
                if (key, acct) in counts and cut.startswith("1970-")]

    def _messages(self, query):
        if STATE.get("msg_rows") is not None:
            return STATE["msg_rows"]
        if f'"{MARA}"' not in query:
            return []
        if "FILTER(?ts <" in query:  # the ?before page
            return [_lit_row(m="urn:retinue:inbound:signal:000", type=T_IN,
                             text="older message", sender=MARA, mid="900", ts=TS0)]
        # Both shapes on one message: the URN a gateway records today and a
        # legacy URL written when gateways still declared their own host.
        att_url = (f"urn:retinue:media:signal:{MID_ATT} "
                   f"http://signal-gateway:8090/media/{MID_ATT3}")
        return [  # newest first, as ORDER BY DESC would
            _lit_row(m="urn:retinue:inbound:signal:003", type=T_IN,
                     text="Und: chunnsch immer no?", sender=MARA, mid="903",
                     ts=TS3, atts=att_url),
            _lit_row(m="urn:retinue:outbound:signal:002", type=T_OUT,
                     text="tönt guet!", author="device", mid="902", ts=TS2),
            _lit_row(m="urn:retinue:inbound:signal:001", type=T_IN,
                     text="Znacht am Samstig?", sender=MARA, mid="901", ts=TS1),
        ]


_PENDING_RE = __import__("re").compile(
    r"^/pending-sends/([0-9a-f]{32})(?:/(approve|reject))?/?$")


class _MockGateway(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        STATE["gw_requests"].append(("GET", self.path,
                                     self.headers.get("Authorization", "")))
        if self.path.rstrip("/") in ("", "/health"):
            self._json(200, {"status": "ok", "configured": True,
                             "connected": True, "mode": STATE["gw_mode"],
                             "account": STATE["gw_account"]})
            return
        m = _PENDING_RE.match(self.path)
        if m and not m.group(2):
            entry = STATE["pending"].get(m.group(1))
            if entry is None:
                self._json(404, {"error": "not found"})
                return
            self._json(200, dict(entry))
            return
        if self.path.startswith("/media/"):
            if self.headers.get("Authorization", "") != "Bearer gw-secret":
                self._json(401, {"error": "unauthorized"})
                return
            mid = self.path.rsplit("/", 1)[1]
            if mid not in STATE["gw_media"]:
                self._json(404, {"error": "not found"})
                return
            data = b"JPEGBYTES"
            self.send_response(200)
            # A real gateway answers with the type the blob's sender declared;
            # a test files one with _stated_blob, as one header per value.
            for value in STATE["gw_stated"].get(mid, ["image/jpeg"]):
                self.send_header("Content-Type", value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        payload = json.loads(raw) if raw else {}
        STATE["gw_requests"].append(("POST", self.path,
                                     self.headers.get("Authorization", "")))
        if self.path.rstrip("/") == "/chats/delete":
            STATE.setdefault("erase_tokens", []).append(
                self.headers.get("X-Chat-Erase-Token", ""))
            STATE.setdefault("deleted", []).append(payload)
            fail = STATE.get("gw_delete_fail")
            if fail == "http":
                self._json(500, {"error": "store volume unwritable"})
            else:
                # "partial": the gateway answers, but says a file stayed behind.
                self._json(200, {"status": "deleted", "messages": 3, "media": 1,
                                 "errors": 1 if fail == "partial" else 0,
                                 "pending_sends": 0, "recent": 1,
                                 "subjects": ["urn:retinue:inbound:signal:erased1"],
                                 "message_ids": ["d1"]})
            return
        if self.path.rstrip("/") == "/send":
            STATE["sent"].append(payload)
            outcome = {"message_id": str(776 + len(STATE["sent"])),
                       "sent_at": time.time()}
            if payload.get("images"):
                # The real gateway persists each image into its ledger media
                # store and reports the stored references back.
                outcome["attachments"] = [f"urn:retinue:media:signal:{MID_ATT2}"]
            if STATE["gw_policy"] == "allow":
                self._json(200, {"status": "sent",
                                 "recipient": payload.get("recipient"),
                                 "message_id": outcome["message_id"],
                                 "ts": outcome["sent_at"],
                                 "attachments": outcome.get("attachments", [])})
                return
            # Anything stricter queues, exactly as the real gateway does under
            # `verify`: nothing the caller can put in the body skips this.
            rid = f"{len(STATE['pending']) + 1:032x}"
            # The outcome is NOT on the entry yet: the real gateway records the
            # message id and the sent-at instant only once the send has
            # actually gone out (an approval executes off the request). An
            # entry that carried them from the start would hide exactly the
            # case where a caller has to cope without them.
            STATE["pending"][rid] = {"id": rid, "status": "pending"}
            STATE["outcomes"][rid] = outcome
            self._json(202, {"status": "pending_approval", "request_id": rid,
                             "approval_url": f"/sends/signal/{rid}"})
            return
        m = _PENDING_RE.match(self.path)
        if m and m.group(2) == "approve":
            entry = STATE["pending"].get(m.group(1))
            if entry is None:
                self._json(404, {"error": "pending send not found"})
                return
            # Approval executes off the request at the real gateway, so the
            # caller sees "sending" and reads the outcome back afterwards.
            entry["status"] = "sending"
            STATE["approved"].append(m.group(1))
            self._json(200, dict(entry))
            # A gateway still sending when the caller gives up waiting is the
            # unconfirmed path: it stays "sending" for as long as the test
            # wants, and its ledger row turns up later with its own identity.
            if not STATE.get("gw_never_confirms"):
                entry.update(STATE["outcomes"].get(m.group(1)) or {})
                entry["status"] = "approved"
            return
        self._json(404, {"error": "not found"})

    def _json(self, status, body):
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class _MockSibling(BaseHTTPRequestHandler):
    """The channel's second account: another Signal gateway, another store.

    It holds MID_SIB and nothing else, and answers 404 for the rest — a
    gateway *stating* it lacks a blob is what lets the web-gateway ask the
    next one instead of guessing which account stored a legacy record."""

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        STATE["sib_requests"].append(("GET", self.path,
                                      self.headers.get("Authorization", "")))
        if self.path.rstrip("/") in ("", "/health"):
            self._json(200, {"status": "ok", "configured": True,
                             "connected": True, "mode": STATE["sib_mode"],
                             "account": SIB_ACCOUNT})
            return
        if self.path == f"/media/{MID_SIB}":
            if self.headers.get("Authorization", "") != "Bearer sib-secret":
                self._json(401, {"error": "unauthorized"})
                return
            data = b"OGGBYTES"
            self.send_response(200)
            self.send_header("Content-Type", "audio/ogg")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._json(404, {"error": "not found"})

    _json = _MockGateway._json


def _serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _load_gateway(tmp: Path, sparql_port: int, gw_port: int):
    os.environ["QLEVER_LIFE_URL"] = f"http://127.0.0.1:{sparql_port}"
    os.environ["SIGNAL_GATEWAY_BASE_URL"] = f"http://127.0.0.1:{gw_port}"
    os.environ["SIGNAL_GATEWAY_TOKEN"] = "gw-secret"
    os.environ.pop("WHATSAPP_GATEWAY_BASE_URL", None)
    os.environ.pop("TELEGRAM_GATEWAY_BASE_URL", None)
    os.environ.pop("MESSENGER_GATEWAYS", None)
    os.environ.pop("CHATS_INGEST_TOKEN", None)
    # These tests drive the handler directly over loopback, which the
    # user-authority gate refuses (see tests/test_chat_send_authority.py).
    # Pinning the harness's own peer is the same knob a deployment uses to name
    # its reverse proxy, so the send, delete and flags paths run exactly as the
    # dashboard reaches them; the gate itself is covered in its own file.
    os.environ["EDGE_PROXY_PEERS"] = "127.0.0.1"
    os.environ["CHAT_STATE_DIR"] = str(tmp / "chat-state")
    os.environ["CHAT_LIST_CACHE_SECONDS"] = "0"
    os.environ["CONVERSATION_BACKEND_TOKEN"] = "agent-token"
    # These checks pin the pre-model push behaviour (every whitelisted arrival
    # notifies); the attention model's gating has its own file.
    os.environ["ATTENTION_PUSH_GATE"] = "0"
    os.environ["CONVERSATIONS_DIR"] = str(tmp / "convs")
    os.environ["CONVERSATION_DIR"] = str(tmp / "convlog")
    os.environ["CHAMBERS_DIR"] = str(tmp / "chambers")
    os.environ["WEB_GATEWAY_STATE"] = str(tmp / "state.json")
    os.environ["PUSH_DIR"] = str(tmp / "push")
    os.environ["MESSAGE_FILES_DIR"] = str(tmp / "message-files")
    # The lint shells out to `claude`; a companion turn now runs on every
    # forwarded arrival, so leaving it on would have this suite spawning
    # sessions. Its own behaviour is covered in
    # tests/test_presentation_lint_deadlock.py.
    os.environ["PRESENTATION_LINT"] = "0"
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
        "web_gateway_chats_under_test", SCRIPTS_DIR / "web-gateway.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # Every urgent arrival turn starts a sweep once it is over (a frontier
    # sorting call); no test here may spawn `claude` — the sweep has its own
    # tests (tests/test_chat_triage_gateway.py).
    mod._sweep_request = lambda reason: None
    return mod


def _http(base, method, path, body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw}


def _quote(chat_id):
    return urllib.parse.quote(chat_id, safe="")


PUSHES: list = []
# Model turns the gateway asked for, captured instead of spawning `claude`.
# Every forwarded arrival now runs one, so without this the suite would try to
# start sessions.
TURNS: list = []
# A test sets "hold" to an Event to stall turns inside send_message, which is
# what lets the coalescing case observe a turn that is still running.
TURN_GATE: dict = {"hold": None}


def _stub_send_message(prompt, display_question=None, session_key=None,
                       model=None, restart_message=None, resume=True,
                       reply_attachments=False, reply_shell_actions=None,
                       thread_id=None, prompt_builder=None,
                       display_message_id=None, arrival_turn=None, user_turn=None,
                       **_kw):
    TURNS.append({"prompt": prompt, "question": display_question,
                  "session": session_key, "resume": resume, "token": arrival_turn,
                  "user_turn": user_turn})
    # What the session does while it runs — an instructed turn setting its
    # verdict, say.
    during = TURN_GATE.get("during")
    if during is not None:
        during(prompt)
    hold = TURN_GATE.get("hold")
    if hold is not None:
        hold.wait(20)
    return {"response": "Read it and staged a reply in the composer.",
            "model_name": "stub-model", "cost_usd": 0.0}


def _await_job(base, job_url, timeout=20):
    """Poll a job handle the way the messenger gateways' job_delivery does."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, body = _http(base, "GET", job_url)
        if status == 200 and body.get("status") != "pending":
            return body
        time.sleep(0.05)
    raise AssertionError(f"job {job_url} never resolved")


def _wait_for(pred, what, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return
        time.sleep(0.02)
    raise AssertionError(f"never happened: {what}")


def test_chat_list_contract(base, wg):
    status, body = _http(base, "GET", "/chats")
    assert status == 200, body
    chats = {c["id"]: c for c in body["chats"]}
    assert set(chats) == {CHAT1, CHAT2}
    # Ordered by last activity, newest first.
    assert [c["id"] for c in body["chats"]] == [CHAT1, CHAT2]
    c1, c2 = chats[CHAT1], chats[CHAT2]
    # ChatSummary contract fields, exactly the fixture's shape.
    for c in (c1, c2):
        assert {"id", "channel", "account", "key", "name", "group", "unread",
                "list_group", "last_read", "archived", "muted", "last", "draft",
                "companion", "messages"} <= set(c)
        assert c["companion"] is None, "no companion thread until one is asked for"
        # Never answered, never marked: unread, and no mark to show.
        assert c["list_group"] == "unread" and c["last_read"] is None, c
    # Chats per group, stated beside the list.
    assert body["counts"] == {"unread": 2, "read": 0, "archived": 0, "bin": 0}, body["counts"]
    # The two halves of a chat's identity, both surfaced: the peer (stable
    # across accounts, so the client can colour one person one way) and the
    # account, null while the records carry none.
    assert c1["key"] == MARA and c1["account"] is None
    assert c2["key"] == WA_KEY and c2["account"] is None
    assert c1["channel"] == "signal" and c1["group"] is False
    assert c2["channel"] == "whatsapp" and c2["group"] is True
    assert c1["unread"] == 2 and c2["unread"] == 1
    assert c1["draft"] is None and not c1["archived"] and not c1["muted"]
    # No name has passed by yet — the honest fallback is the key.
    assert c1["name"] == MARA
    assert c1["last"]["direction"] == "in" and c1["last"]["kind"] == "text"
    assert c1["last"]["ts"] == TS3
    # The messages URL is served here and percent-encoded (keys carry @ : +).
    assert c1["messages"] == "/chats/" + _quote(CHAT1) + "/messages"
    status, doc = _http(base, "GET", c1["messages"])
    assert status == 200
    # Opening the chat read nothing: the page's own summary says the same as
    # the list, and the list says it again afterwards.
    assert doc["chat"]["unread"] == 2 and doc["chat"]["list_group"] == "unread", doc["chat"]
    assert doc["chat"]["last_read"] is None
    status, again = _http(base, "GET", "/chats")
    assert next(c for c in again["chats"] if c["id"] == CHAT1)["unread"] == 2
    # The unread query injected the epoch cutoff for never-read chats.
    unread_qs = [q for q in STATE["queries"] if "VALUES (?chat ?account ?cut)" in q]
    assert unread_qs and MARA in unread_qs[-1] and "1970-01-01" in unread_qs[-1]
    # The reply marks are asked of the ledgers in a query of their own, for
    # the user's own authorship only: an agent's message is no reply.
    replied_qs = [q for q in STATE["queries"] if "VALUES ?author" in q]
    assert replied_qs and 'VALUES ?author { "user" "device" }' in replied_qs[-1], replied_qs[-1:]
    assert '"agent"' not in replied_qs[-1]
    print("PASS test_chat_list_contract")


def test_chat_list_filter_facts(base, wg):
    """What the Chats page's filter reads, said per chat by GET /chats:
    `participated`, `in_contacts`, `in_focus`, and the mode in force."""
    def chats():
        wg._chats_cache_clear()
        with wg._chats_agent_wrote_lock:
            wg._chats_agent_wrote_cache["at"] = 0.0
        status, body = _http(base, "GET", "/chats")
        assert status == 200, body
        return body, {c["id"]: c for c in body["chats"]}

    # Two chats nobody answered, with nobody in the address book.
    body, rows = chats()
    for cid in (CHAT1, CHAT2):
        assert rows[cid]["participated"] is False and rows[cid]["in_contacts"] is False, rows[cid]
        assert isinstance(rows[cid]["in_focus"], bool), rows[cid]
        # One-to-one messenger chats: protected from a delete proposal
        # (issue #505) even with nobody in the book and no reply.
        assert rows[cid]["protected"] is (not rows[cid]["group"]), rows[cid]
    # Protected: a person — 1:1 messenger, or participated. A mail thread or
    # group nobody took part in is not, address book or not.
    assert wg._chat_protected({"channel": "signal", "group": False}) is True
    assert wg._chat_protected({"channel": "signal", "group": True}) is False
    assert wg._chat_protected({"channel": "email", "group": False}) is False
    assert wg._chat_protected({"channel": "email", "participated": True}) is True
    assert wg._chat_protected({"channel": "email", "in_contacts": True}) is False, \
        "a contact entry alone protects nothing"
    assert {"id", "name", "label", "admits_all"} <= set(body["focus"]), body["focus"]
    assert body["focus"]["admits_all"] is False

    # Participated: the user's own message (the reply mark), or one an agent
    # sent — asked in a query of its own, which leaves the reply marks alone.
    STATE["replied_rows"] = [(MARA, "", TS0)]
    STATE["agent_rows"] = [(WA_KEY, "")]
    try:
        _body, rows = chats()
        assert rows[CHAT1]["participated"] is True and rows[CHAT2]["participated"] is True, rows
        # An agent's message is still no reply: the chat stays unread.
        assert rows[CHAT2]["list_group"] == "unread", rows[CHAT2]
        agent_qs = [q for q in STATE["queries"] if 'k:author "agent"' in q]
        assert agent_qs and "VALUES ?author" not in agent_qs[-1]
        # Cached: the next list does not ask again.
        asked = len(agent_qs)
        wg._chats_cache_clear()
        _http(base, "GET", "/chats")
        assert len([q for q in STATE["queries"] if 'k:author "agent"' in q]) == asked
    finally:
        STATE["replied_rows"] = []
        STATE["agent_rows"] = []

    # A store that cannot say keeps the last answer and costs the list nothing.
    with wg._chats_agent_wrote_lock:
        wg._chats_agent_wrote_cache["at"] = 0.0
    STATE["fail"] = 'k:author "agent"'
    try:
        wg._chats_cache_clear()
        status, body = _http(base, "GET", "/chats")
        assert status == 200
        assert next(c for c in body["chats"] if c["id"] == CHAT2)["participated"] is True
    finally:
        STATE["fail"] = False

    # A send of an agent's that passes here is known at once: the cached
    # answer of the store, asked before the message existed, does not hide it.
    wg._chats_cache_clear()
    _http(base, "GET", "/chats")  # the cache holds the store's answer: CHAT2 only
    asked = len([q for q in STATE["queries"] if 'k:author "agent"' in q])
    wg._chat_overlay_insert({"chat_id": CHAT1, "direction": "out", "author": "user",
                             "message_id": "own-1", "ts": TS0, "text": "x"})
    with wg._chats_agent_wrote_lock:
        assert not wg._chats_agent_wrote_seen, "the user's own message is not an agent's"
        pairs = wg._chats_agent_wrote_known(frozenset(), 0.0)
    assert (MARA, "") not in pairs
    wg._chat_overlay_insert({"chat_id": CHAT1, "direction": "out", "author": "agent",
                             "message_id": "agent-1", "ts": TS0, "text": "x"})
    try:
        assert (MARA, "") in wg._chats_agent_wrote()
        assert len([q for q in STATE["queries"] if 'k:author "agent"' in q]) == asked, "no new asking"
    finally:
        wg._CHAT_OVERLAY.forget_messages(CHAT1, ["own-1", "agent-1"])
        with wg._chats_agent_wrote_lock:
            wg._chats_agent_wrote_seen.clear()

    # In contacts: the peer's handle is somebody's — card or no card on the chat.
    (Path(wg._CONTACTS.chambers_dir) / "private").mkdir(parents=True, exist_ok=True)
    mara = wg._CONTACTS.create("private", "Mara Filter", [("signal", MARA), ("email", "mara@example.org")])
    try:
        _body, rows = chats()
        assert rows[CHAT1]["in_contacts"] is True and rows[CHAT2]["in_contacts"] is False, rows
        # A group counts by any member: a messenger group's roster, a mail
        # thread's participants — but not the mailbox's own address.
        book = wg._AddressBook()
        group = {"channel": "signal", "group": True, "peer": None}
        assert wg._chat_in_contacts({"roster": {"+41790000001": "X", MARA: "Mara"}}, "signal", "g1", group, book, None)
        assert not wg._chat_in_contacts({"roster": {"+41790000001": "X"}}, "signal", "g1", group, book, None)
        thread = {"channel": "email", "group": True, "peer": {"address": "x@nowhere.example", "name": "X", "contact": None}}
        people = [{"address": "x@nowhere.example", "name": "X"}, {"address": "mara@example.org", "name": ""}]
        assert wg._chat_in_contacts({"participants": people}, "email", "t1", thread, book, "me@example.org")
        assert not wg._chat_in_contacts({"participants": people}, "email", "t1", thread, book, "mara@example.org")
        assert not wg._chat_in_contacts({"participants": people[:1]}, "email", "t1", thread, book, "me@example.org")
        # One-to-one with a stranger: the other people of no thread count.
        alone = dict(thread, group=False)
        assert not wg._chat_in_contacts({"participants": people}, "email", "t1", alone, book, "me@example.org")
    finally:
        wg._CONTACTS.delete(mara["key"])

    # In focus: the home's admission rule, for the mode in force.
    status, _ = _http(base, "POST", "/attention/mode", {"mode": "focused", "subject": "customers"})
    assert status == 200
    profile = wg._ATTENTION.profile()
    before = dict(profile.get("spheres") or {})
    try:
        profile.setdefault("spheres", {})[MARA] = "customers"
        wg._ATTENTION.save_profile(profile)
        body, rows = chats()
        assert body["focus"]["id"] == "focused" and body["focus"]["label"] == "Focused on customers", body["focus"]
        assert rows[CHAT1]["in_focus"] is True and rows[CHAT2]["in_focus"] is False, rows
    finally:
        profile = wg._ATTENTION.profile()
        profile["spheres"] = before
        wg._ATTENTION.save_profile(profile)
        _http(base, "POST", "/attention/mode", {"mode": None})
        wg._chats_cache_clear()
    print("PASS test_chat_list_filter_facts")


def test_contact_chats(base, wg):
    """GET /contacts/chats: what a tap on a handle of the Contacts page opens.

    A messenger handle finds the 1:1 chat whose peer it is, however the
    number was typed — never a group — and offers a new chat under each
    inbox account, account and all, so the reply lands in the chat the page
    opened. A channel with no inbox gateway starts nothing. An e-mail address
    finds every mail thread it is a participant of, and a new mail only where
    a mailbox can send. A handle that is none is a 400."""
    (Path(wg._CONTACTS.chambers_dir) / "private").mkdir(parents=True, exist_ok=True)
    mara = wg._CONTACTS.create("private", "Mara Tap", [("signal", MARA)])
    try:
        q = urllib.parse.urlencode({"channel": "signal", "handle": "+41 79 445 63 12",
                                    "person": mara["key"]})
        status, body = _http(base, "GET", "/contacts/chats?" + q)
        assert status == 200, body
        assert body["handle"] == {"channel": "signal", "handle": MARA}, body
        assert [c["id"] for c in body["chats"]] == [CHAT1], body
        chat = body["chats"][0]
        assert chat["channel"] == "signal" and chat["group"] is False and chat["ts"] == TS3, chat
        assert body["new"] == [{"id": wg.chat_state_mod.make_chat_id("signal", MARA, ACCT_A),
                                "account": ACCT_A}], body["new"]
        # Another number: no chat yet, and a new one to start.
        q = urllib.parse.urlencode({"channel": "signal", "handle": "+41790009999"})
        status, body = _http(base, "GET", "/contacts/chats?" + q)
        assert status == 200 and body["chats"] == [], body
        assert body["new"][0]["id"].endswith(":+41790009999"), body
        # The chat page opens on it before anything was ever said there.
        status, page = _http(base, "GET", "/chats/" + _quote(body["new"][0]["id"]) + "/messages")
        assert status == 200 and page["messages"] == [], page
        # WhatsApp has no gateway here: nothing to list, nothing to start —
        # and the group chat on it is nobody's 1:1.
        q = urllib.parse.urlencode({"channel": "whatsapp", "handle": MARA})
        status, body = _http(base, "GET", "/contacts/chats?" + q)
        assert status == 200 and body["chats"] == [] and body["new"] == [], body
        # An SMS sender id cannot be written to.
        assert wg._new_chat_key("sms", "HBL", None) is None
        assert wg._new_chat_key("whatsapp", MARA, None) == MARA.lstrip("+") + "@s.whatsapp.net"
        assert wg._new_chat_key("whatsapp", "12345@lid", None) == "12345@lid"
        assert wg._new_chat_key("telegram", "@mara", {"handles": [
            {"channel": "telegram", "handle": "@mara"}, {"channel": "telegram", "handle": "777"}]}) == "777"
        assert wg._new_chat_key("telegram", "@mara", None) is None
        # E-mail: every thread the address is in, whoever else is on it.
        mail_a, mail_b = "email:~me%40example.org:<a@x>", "email:~me%40example.org:<b@x>"
        wg._CHAT_STATE.note_message(mail_a, participants=[{"address": "Mara@Example.org"}, {"address": "z@y.org"}])
        wg._CHAT_STATE.note_message(mail_b, participants=[{"address": "z@y.org"}])
        real = wg._chats_payload
        wg._chats_payload = lambda: {"chats": [
            {"id": mail_a, "channel": "email", "account": "me@example.org", "name": "Dinner",
             "group": True, "last": {"ts": TS1}, "list_group": "read"},
            {"id": mail_b, "channel": "email", "account": "me@example.org", "name": "Other",
             "group": False, "last": {"ts": TS2}, "list_group": "read"}]}
        try:
            q = urllib.parse.urlencode({"channel": "email", "handle": "MARA@example.org"})
            status, body = _http(base, "GET", "/contacts/chats?" + q)
        finally:
            wg._chats_payload = real
        assert status == 200, body
        assert [c["id"] for c in body["chats"]] == [mail_a], body
        assert body["new"] == [], "no mail gateway here: no new mail offered"
        status, body = _http(base, "GET", "/contacts/chats?channel=email&handle=nope")
        assert status == 400, body
        status, body = _http(base, "GET", "/contacts/chats?channel=signal")
        assert status == 400, body
    finally:
        wg._CONTACTS.delete(mara["key"])
    print("PASS test_contact_chats")


def test_chat_list_shows_media_preview(base, wg):
    """A picture-only last message previews as an image in the chat list.

    The head message's attachments reach the skeleton as one records row each
    (see _MockSparql._records) — when the list still read them through a
    GROUP_CONCAT over IRIs, the aggregate came back unbound and every chat
    with a last picture previewed as empty text."""
    STATE["list_rows"] = [
        _lit_row(chat=MARA, channel="signal", ts=TS3, type=T_IN, text="",
                 sender=MARA, atts=f"urn:retinue:media:signal:{MID_ATT}"),
    ]
    try:
        status, body = _http(base, "GET", "/chats")
        assert status == 200, body
        chat = next(c for c in body["chats"] if c["id"] == CHAT1)
        assert chat["last"]["kind"] == "image", chat["last"]
    finally:
        STATE["list_rows"] = None
    print("PASS test_chat_list_shows_media_preview")


def test_chat_messages_contract(base, wg):
    status, body = _http(base, "GET", "/chats/" + _quote(CHAT1) + "/messages")
    assert status == 200, body
    assert body["chat"]["id"] == CHAT1
    msgs = body["messages"]
    # Ascending, the whole canned page.
    assert [m["ts"] for m in msgs] == [TS1, TS2, TS3]
    assert [m["id"] for m in msgs] == ["901", "902", "903"]
    m_in, m_out, m_att = msgs
    assert m_in["direction"] == "in" and m_in["sender"] == MARA
    assert m_in["chat"] == CHAT1
    assert m_out["direction"] == "out" and m_out["author"] == "device"
    assert "sender" not in m_out
    # The attachment reference is rewritten to the authenticated proxy — never
    # the gateway's internal token-gated URL.
    atts = {a["id"]: a for a in m_att["attachments"]}
    assert set(atts) == {MID_ATT, MID_ATT3}
    # A host-free URN and a legacy URL alike are served through the chat's own
    # account — the legacy record's recorded host ("signal-gateway", the value
    # that was wrong for every extra account) is deliberately overridden.
    assert atts[MID_ATT]["url"] == f"/chats/media/127.0.0.1/{MID_ATT}"
    assert atts[MID_ATT3]["url"] == f"/chats/media/127.0.0.1/{MID_ATT3}"
    # The stated intrinsic size rides on the blob its gateway described.
    assert atts[MID_ATT]["width"] == 320 and atts[MID_ATT]["height"] == 420
    assert atts[MID_ATT]["name"] == "IMG_0042.jpg"
    assert "width" not in atts[MID_ATT3] and "type" not in atts[MID_ATT3], \
        "nothing stated, nothing guessed"
    # The lookup asked about exactly this page's blobs, as recorded.
    meta_qs = [q for q in STATE["queries"] if "VALUES ?att" in q]
    assert meta_qs and f"<urn:retinue:media:signal:{MID_ATT}>" in meta_qs[-1]
    assert f"<http://signal-gateway:8090/media/{MID_ATT3}>" in meta_qs[-1]
    print("PASS test_chat_messages_contract")


def test_chat_messages_carry_lang(base, wg):
    """Every chat message with words says its language, as a thread message
    does — the dashboard reads it aloud with a matching voice instead of the
    phone's default one. Too little text says nothing rather than guess."""
    de = ("Lieber Reto, die Rechnung vom Oktober ist bezahlt und sollte "
          "spätestens morgen ankommen. Es tut mir leid, dass es so lange dauerte.")
    en = ("Dear Reto, the October invoice has been paid and should arrive "
          "tomorrow at the latest. I am sorry it took so long.")
    # A deterministic stand-in for langdetect (not installed in CI, and a real
    # one would make the result depend on its profiles): German iff the text
    # says "Rechnung vom". Installed for this test only; the cache is dropped
    # so neither a stubbed nor a real answer leaks across tests.
    stub = types.ModuleType("langdetect")
    stub.detect = lambda t: "de" if "Rechnung vom" in t else "en"
    stub.DetectorFactory = type("DetectorFactory", (), {"seed": None})
    saved = sys.modules.get("langdetect")
    sys.modules["langdetect"] = stub
    wg._chat_text_lang.cache_clear()
    STATE["msg_rows"] = [
        _lit_row(m="urn:retinue:inbound:signal:013", type=T_IN, text="ok",
                 sender=MARA, mid="913", ts=TS3),
        _lit_row(m="urn:retinue:outbound:signal:012", type=T_OUT, text=en,
                 author="user", mid="912", ts=TS2),
        _lit_row(m="urn:retinue:inbound:signal:011", type=T_IN, text=de,
                 sender=MARA, mid="911", ts=TS1),
    ]
    try:
        status, body = _http(base, "GET", "/chats/" + _quote(CHAT1) + "/messages")
    finally:
        STATE["msg_rows"] = None
        wg._chat_text_lang.cache_clear()
        if saved is None:
            sys.modules.pop("langdetect", None)
        else:
            sys.modules["langdetect"] = saved
    assert status == 200, body
    by_id = {m["id"]: m for m in body["messages"]}
    assert by_id["911"].get("lang") == "de", by_id["911"]
    assert by_id["912"].get("lang") == "en", by_id["912"]
    assert "lang" not in by_id["913"], "too short to tell: no guess"
    print("PASS test_chat_messages_carry_lang")


def test_lang_detection_is_serialised(base, wg):
    """langdetect's first detect() publishes a half-loaded profile factory, so
    a second thread detecting meanwhile gets a wrong answer — which the chat
    cache would keep. _detect_lang therefore never lets two detections overlap."""
    state = {"inside": 0, "overlap": False}
    guard = threading.Lock()

    def slow_detect(text):
        with guard:
            state["inside"] += 1
            if state["inside"] > 1:
                state["overlap"] = True
        time.sleep(0.05)
        with guard:
            state["inside"] -= 1
        return "en"

    stub = types.ModuleType("langdetect")
    stub.detect = slow_detect
    stub.DetectorFactory = type("DetectorFactory", (), {"seed": None})
    saved = sys.modules.get("langdetect")
    sys.modules["langdetect"] = stub
    try:
        results = []
        threads = [threading.Thread(
            target=lambda i=i: results.append(
                wg._detect_lang("A sentence long enough to classify %d." % i)))
            for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        if saved is None:
            sys.modules.pop("langdetect", None)
        else:
            sys.modules["langdetect"] = saved
    assert results == ["en"] * 4, results
    assert not state["overlap"], "two detections ran at once"
    print("PASS test_lang_detection_is_serialised")


def test_messages_before_paging(base, wg):
    path = "/chats/" + _quote(CHAT1) + "/messages?before=" + urllib.parse.quote(TS1)
    status, body = _http(base, "GET", path)
    assert status == 200, body
    assert [m["text"] for m in body["messages"]] == ["older message"]
    paged = [q for q in STATE["queries"] if "FILTER(?ts <" in q]
    assert paged and TS1 in paged[-1]
    # A malformed cursor is rejected, not interpolated.
    status, _ = _http(base, "GET",
                      "/chats/" + _quote(CHAT1) + "/messages?before=nonsense")
    assert status == 400
    print("PASS test_messages_before_paging")


def test_read_watermark(base, wg):
    """Mark as read, named by the newest message's own timestamp."""
    status, body = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/read",
                         {"ts": TS3})
    assert status == 200 and body["last_read"] == TS3
    # The answer is the chat's new state, and what an undo needs.
    assert body == {"id": CHAT1, "last_read": TS3, "previous": None,
                    "unread": 0, "list_group": "read"}, body
    status, body = _http(base, "GET", "/chats")
    assert status == 200
    c1 = next(c for c in body["chats"] if c["id"] == CHAT1)
    # The mock store answers 0 once a real cutoff is injected — and the query
    # carried exactly the new mark.
    assert c1["unread"] == 0 and c1["list_group"] == "read" and c1["last_read"] == TS3
    assert body["counts"]["read"] == 1 and body["counts"]["unread"] >= 1, body["counts"]
    unread_q = [q for q in STATE["queries"] if "VALUES (?chat ?account ?cut)" in q][-1]
    assert TS3 in unread_q
    # A malformed timestamp is refused, not read as "now" — one that only
    # has the shape of a date included, and an epoch no calendar holds — and
    # so is an instant that has not come yet: a mark from the future would
    # stand ahead of whatever arrives until then.
    for bad in ("yesterday", True, ["2026-08-27T07:12:00Z"],
                "2026-02-30T10:00:00Z", "2026-13-01T00:00:00Z", "2026-08-27T25:00:00Z",
                1e18, -1e18, float("nan"), float("inf"),
                "2099-01-01T00:00:00Z", time.time() + 3600):
        status, body = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/read", {"ts": bad})
        assert status == 400, (bad, status, body)
    assert wg._CHAT_STATE.get(CHAT1)["last_read"] == TS3, "a refused timestamp moved the mark"
    # A clock a little ahead of this one names "now", and now is where the
    # mark goes: never past this clock.
    status, body = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/read",
                         {"ts": time.time() + 30})
    assert status == 200 and TS3 < body["last_read"] <= wg.chat_state_mod.iso_z(), body
    # The same strictness for what an undo names.
    for bad in ({"restore": None, "marked": "2026-02-30T10:00:00Z"},
                {"restore": "2026-02-30T10:00:00Z", "marked": body["last_read"]},
                {"restore": None, "marked": 1e18}):
        status, answer = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/read", bad)
        assert status == 400, (bad, status, answer)
    status, body = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/read",
                         {"restore": TS3, "marked": body["last_read"]})
    assert status == 200 and body["last_read"] == TS3, body
    print("PASS test_read_watermark")


def test_draft_guard(base, wg):
    draft_path = "/chats/" + _quote(CHAT1) + "/draft"
    status, body = _http(base, "POST", draft_path, {"text": "user text", "version": 0})
    assert status == 200 and body["version"] == 1
    # Stale version → 409 with the current state (nothing clobbered).
    status, body = _http(base, "POST", draft_path, {"text": "stale", "version": 0})
    assert status == 409 and body["draft"]["text"] == "user text"
    # Agent staging without a version must not overwrite user-typed text…
    internal = "/internal/chats/" + _quote(CHAT1) + "/draft"
    status, _ = _http(base, "POST", internal, {"text": "agent text", "agent": "Ara"})
    assert status == 403, "internal draft must be token-gated"
    tok = {"X-Conversation-Backend-Token": "agent-token"}
    status, body = _http(base, "POST", internal,
                         {"text": "agent text", "agent": "Ara"}, headers=tok)
    assert status == 409 and body["draft"]["text"] == "user text"
    # …the ✕ clear (empty text, current version) frees it, then staging lands
    # with the agent author tag, visible on the summary.
    status, body = _http(base, "POST", draft_path, {"text": "", "version": 1})
    assert status == 200 and body["draft"] is None
    status, body = _http(base, "POST", internal,
                         {"text": "agent text", "agent": "Ara"}, headers=tok)
    assert status == 200 and body["draft"]["author"] == "agent"
    assert body["draft"]["agent"] == "Ara"
    status, body = _http(base, "GET", "/chats")
    c1 = next(c for c in body["chats"] if c["id"] == CHAT1)
    assert c1["draft"] and c1["draft"]["text"] == "agent text"
    print("PASS test_draft_guard")


def test_draft_undo_endpoint(base, wg):
    """POST /chats/<id>/draft/undo puts back what the ✕ removed, author and all.

    The endpoint exists because the draft POST can only ever stamp "user": a
    client resubmitting the text would silently reattribute a draft Ara staged
    to the user about to send it in their own name.
    """
    draft_path = "/chats/" + _quote(CHAT1) + "/draft"
    undo_path = draft_path + "/undo"
    internal = "/internal/chats/" + _quote(CHAT1) + "/draft"
    tok = {"X-Conversation-Backend-Token": "agent-token"}

    # Nothing cleared yet → nothing to give back, and the current state is
    # returned so the client can settle on the truth rather than guess.
    status, body = _http(base, "POST", undo_path, {})
    assert status == 409 and "draft" in body and "version" in body, body

    # Ara stages a draft; the user's ✕ clears it; the undo restores it.
    status, staged = _http(base, "POST", internal,
                           {"text": "Samstag passt.", "agent": "Ara"}, headers=tok)
    assert status == 200 and staged["draft"]["author"] == "agent"
    status, cleared = _http(base, "POST", draft_path,
                            {"text": "", "version": staged["version"]})
    assert status == 200 and cleared["draft"] is None

    status, back = _http(base, "POST", undo_path, {})
    assert status == 200, back
    assert back["draft"]["text"] == "Samstag passt."
    # The whole point: it is still Ara's, so a reload still says so.
    assert back["draft"]["author"] == "agent", back["draft"]
    assert back["draft"]["agent"] == "Ara", back["draft"]
    assert back["version"] > cleared["version"]
    # And it is on the chat summary, where the list reads it.
    summary = wg._chat_summary(CHAT1)
    assert summary["draft"]["author"] == "agent", summary["draft"]

    # Spent: a second undo refuses and leaves the restored draft alone.
    status, again = _http(base, "POST", undo_path, {})
    assert status == 409 and again["draft"]["text"] == "Samstag passt."

    # Tidy up for the tests that follow.
    _http(base, "POST", draft_path, {"text": "", "version": back["version"]})
    print("PASS test_draft_undo_endpoint")


def test_rail_auth_and_notifications(base, wg):
    rail = "/internal/chats/inbound"
    cid = "telegram:555001"
    PUSHES.clear()
    # Open by default (no CHATS_INGEST_TOKEN configured).
    event = {"direction": "in", "channel": "telegram", "chat": "555001",
             "sender": "555001", "sender_name": "Luca", "group": False,
             "message_id": "e1", "text": "ciao!", "gateway": "127.0.0.1",
             "gate": {"forward": True, "reason": "whitelisted"}}
    status, body = _http(base, "POST", rail, event)
    # No `handover`, so no turn: these events are about notification, and a
    # caller that has not offered to hand the message over keeps it (see
    # test_arrival_starts_a_companion_turn).
    assert status == 200 and body["pushed"] is True
    # The arrival pushes, tagged with the chat and pointing at its page.
    assert len(PUSHES) == 1
    args, kw = PUSHES[0]
    assert args[0] == "Luca"          # the rail's sender_name became the name
    assert "ciao!" in args[1]
    assert kw["tag"] == cid
    assert kw["url"].startswith("/chat.html?id=")
    assert "mode" not in kw, "the per-device event kinds are gone (push_notify.py)"
    # A second arrival while the first is still unread pushes just the same:
    # that is the follow-up the retired device filter used to swallow.
    status, _ = _http(base, "POST", rail, dict(event, message_id="e2", text="?"))
    assert len(PUSHES) == 2 and PUSHES[-1][1]["tag"] == cid
    # The overlay alone puts the chat in the list — the store knows nothing of
    # it yet — with the unread count and the last preview from the rail.
    status, body = _http(base, "GET", "/chats")
    c = next(c for c in body["chats"] if c["id"] == cid)
    assert c["unread"] == 2 and c["last"]["text"] == "?" and c["name"] == "Luca"
    assert body["chats"][0]["id"] == cid, "freshest chat sorts first"

    # A held gate class updates the mirror silently.
    n = len(PUSHES)
    held = dict(event, message_id="e3", text="spam",
                gate={"forward": False, "reason": "blacklisted"})
    status, body = _http(base, "POST", rail, held)
    assert status == 200 and body["pushed"] is False and len(PUSHES) == n
    assert "job_url" not in body, "a held message must not buy a model turn"

    # Muted silences; archived+muted stays archived. Archived alone un-archives.
    wg._CHAT_STATE.set_flags(cid, archived=True, muted=True)
    status, body = _http(base, "POST", rail, dict(event, message_id="e4"))
    assert body["pushed"] is False and len(PUSHES) == n
    assert wg._CHAT_STATE.get(cid)["archived"] is True
    wg._CHAT_STATE.set_flags(cid, muted=False)
    status, body = _http(base, "POST", rail, dict(event, message_id="e5"))
    assert body["pushed"] is True
    assert wg._CHAT_STATE.get(cid)["archived"] is False, \
        "an arrival un-archives unless muted"

    # An own-device echo advances the watermark (no push) — the user was on
    # their phone in that chat.
    echo_ts = time.time()
    n = len(PUSHES)
    status, body = _http(base, "POST", rail,
                         {"direction": "out", "channel": "telegram",
                          "chat": "555001", "author": "device",
                          "message_id": "e6", "text": "ok", "ts": echo_ts})
    assert status == 200 and len(PUSHES) == n
    doc = wg._CHAT_STATE.get(cid)
    assert doc["last_read"] == wg.chat_state_mod.iso_z(echo_ts)

    # Token mode: once configured, a wrong token is refused, the right one not.
    wg.CHATS_INGEST_TOKEN = "railtok"
    try:
        status, _ = _http(base, "POST", rail, dict(event, message_id="e7"))
        assert status == 403
        status, _ = _http(base, "POST", rail, dict(event, message_id="e7"),
                          headers={"X-Conversation-Backend-Token": "railtok"})
        assert status == 200
    finally:
        wg.CHATS_INGEST_TOKEN = ""
    print("PASS test_rail_auth_and_notifications")


def test_rail_references_that_are_no_media(base, wg):
    """An attachment reference that names no blob is never handed on as a URL.

    The rail keeps the references a caller posts, and the page puts an
    attachment's url into an href or a src. So only a media reference becomes
    the proxy's URL, an absolute http(s) URL is passed on as it is, and
    anything else gives an attachment without a url (the page shows its
    name)."""
    rail = "/internal/chats/inbound"
    mid = "cd" * 16
    refs = [
        f"urn:retinue:media:signal:{mid}",
        "https://example.org/pic.jpg",
        "javascript:alert(1)",
        "data:text/html,<p>x</p>",
        "/sends/default/1",
        "//example.org/x",
        "https:example.org",
        "https://example.org/\nx",
        {"url": "javascript:alert(1)"},
        42,
    ]
    event = {"direction": "in", "channel": "signal", "chat": "+41790005577",
             "sender": "+41790005577", "sender_name": "Nora", "group": False,
             "message_id": "r1", "text": "see", "gateway": "127.0.0.1",
             "attachments": refs, "gate": {"forward": False, "reason": "held"}}
    status, body = _http(base, "POST", rail, event)
    assert status == 200, body
    status, body = _http(base, "GET", "/chats/" + _quote("signal:+41790005577") + "/messages")
    assert status == 200, body
    msg = next(m for m in body["messages"] if m["id"] == "r1")
    atts = msg["attachments"]
    urls = [a.get("url") for a in atts]
    assert urls[0] == f"/chats/media/127.0.0.1/{mid}", urls
    assert urls[1] == "https://example.org/pic.jpg", urls
    assert len(atts) == 8 and urls[2:] == [None] * 6, urls
    # The reference itself goes nowhere else in the attachment either.
    for att, ref in zip(atts[2:], refs[2:]):
        assert ref not in json.dumps(att), att
    print("PASS test_rail_references_that_are_no_media")


def test_send_user_direct(base, wg):
    # This rail event reports no account, so it deliberately stamps nothing:
    # routing rests on the channel having exactly one inbox account, which is
    # the unambiguous case a single-account deployment always hits.
    rail_event = {"direction": "in", "channel": "signal", "chat": MARA,
                  "sender": MARA, "sender_name": "Mara Meier", "group": False,
                  "message_id": "m-in", "text": "hoi", "gateway": "127.0.0.1",
                  "gate": {"forward": True, "reason": "whitelisted"}}
    _http(base, "POST", "/internal/chats/inbound", rail_event)
    STATE["sent"].clear()
    status, msg = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/send",
                        {"text": "bis Samstag!"})
    assert status == 200, msg
    # The one hop carried the user authorship and the chat key verbatim; no
    # voice rendering for a chat send.
    assert len(STATE["sent"]) == 1
    sent = STATE["sent"][0]
    assert sent["author"] == "user" and sent["recipient"] == MARA
    # Authorship is all it carries: no field in this body asks the gateway to
    # skip its policy, because no such field exists any more.
    assert "edge_verified" not in sent and "user_approved" not in sent
    assert sent["voice"] is False and sent["message"] == "bis Samstag!"
    # The returned Message is contract-shaped and carries the gateway's
    # recorded ledger identity.
    assert msg["direction"] == "out" and msg["author"] == "user"
    assert msg["chat"] == CHAT1 and msg["id"] == "777"
    # Draft cleared, watermark advanced to the send. The send writes no
    # gateway stamp: it has no account evidence of its own, and a stamp that is
    # merely "what we resolved last time" is what made the incident sticky.
    doc = wg._CHAT_STATE.get(CHAT1)
    assert doc["draft"] is None
    assert doc.get("gateway") is None, "a send must not stamp an account"
    assert doc["last_read"] == msg["ts"]
    # The sent message is in the merged view before the store indexes it: the
    # list preview flips to the outbound, and the messages page contains it.
    status, body = _http(base, "GET", "/chats")
    c1 = next(c for c in body["chats"] if c["id"] == CHAT1)
    assert c1["last"]["direction"] == "out" and c1["last"]["author"] == "user"
    status, body = _http(base, "GET", "/chats/" + _quote(CHAT1) + "/messages")
    assert any(m["id"] == "777" and m["text"] == "bis Samstag!"
               for m in body["messages"])
    print("PASS test_send_user_direct")


def test_send_images(base, wg):
    """Images ride the chat send: validated here, persisted by the gateway,
    and the stored references come back proxied so the sent image renders
    immediately."""
    send_path = "/chats/" + _quote(CHAT1) + "/send"
    png_b64 = "iVBORw0KGgo="  # tiny valid base64; content is the gateway's concern

    # Validation matrix — each rejected before any gateway round trip.
    n = len(STATE["sent"])
    status, body = _http(base, "POST", send_path, {"text": "x", "images": "nope"})
    assert status == 400, body
    status, body = _http(base, "POST", send_path,
                         {"text": "x", "images": [{"data": png_b64}] * 6})
    assert status == 400 and "at most" in body["error"]
    status, body = _http(base, "POST", send_path,
                         {"text": "x", "images": [{"data": "not!!base64"}]})
    assert status == 400 and "base64" in body["error"]
    status, body = _http(base, "POST", send_path, {"text": "x", "images": ["str"]})
    assert status == 400
    old_cap = wg.MAX_ATTACHMENT_BYTES
    wg.MAX_ATTACHMENT_BYTES = 4
    try:
        status, body = _http(base, "POST", send_path,
                             {"text": "x", "images": [{"data": png_b64}]})
        assert status == 400 and "too large" in body["error"]
    finally:
        wg.MAX_ATTACHMENT_BYTES = old_cap
    assert len(STATE["sent"]) == n, "rejected sends must never reach the gateway"

    # A valid image send: the gateway payload carries the images verbatim with
    # the user authorship; the response Message carries the stored reference,
    # rewritten onto the authenticated proxy.
    status, msg = _http(base, "POST", send_path,
                        {"text": "lueg mal",
                         "images": [{"content_type": "image/png", "data": png_b64}]})
    assert status == 200, msg
    sent = STATE["sent"][-1]
    assert sent["author"] == "user" and sent["message"] == "lueg mal"
    assert sent["images"] == [{"content_type": "image/png", "data": png_b64}]
    assert msg["attachments"][0]["url"] == f"/chats/media/127.0.0.1/{MID_ATT2}"
    assert msg["attachments"][0]["id"] == MID_ATT2
    # ... and what the gateway stated about the blob it just stored, so the
    # bubble renders as a picture right away, not as a file row.
    assert msg["attachments"][0]["type"] == "image/png"
    assert msg["attachments"][0]["size"] == 2048
    # The overlay carries the attachment too: the merged view renders the sent
    # image before the store indexes it, and the list preview knows the kind.
    status, body = _http(base, "GET", "/chats/" + _quote(CHAT1) + "/messages")
    mine = next(m for m in body["messages"] if m["id"] == msg["id"])
    assert mine["attachments"][0]["url"] == f"/chats/media/127.0.0.1/{MID_ATT2}"
    # An image-only send (no text) is valid.
    status, only = _http(base, "POST", send_path,
                         {"images": [{"content_type": "image/png", "data": png_b64}]})
    assert status == 200 and only["text"] == "" and only["attachments"]
    # Any file rides the same list — a PDF, a video — and its name travels to
    # the gateway, which sends the document under it.
    status, doc = _http(base, "POST", send_path,
                        {"images": [{"content_type": "application/pdf",
                                     "filename": " report.pdf ", "data": png_b64},
                                    {"content_type": "video/mp4",
                                     "filename": "clip.mp4", "data": png_b64}]})
    assert status == 200 and doc["attachments"], doc
    assert STATE["sent"][-1]["images"] == [
        {"content_type": "application/pdf", "filename": "report.pdf", "data": png_b64},
        {"content_type": "video/mp4", "filename": "clip.mp4", "data": png_b64}]
    n = len(STATE["sent"])
    status, body = _http(base, "POST", send_path,
                         {"images": [{"filename": 7, "data": png_b64}]})
    assert status == 400 and "filename" in body["error"]
    # The attachments of one send are also capped together: the channel
    # gateway takes them as one body.
    old_total = wg.CHAT_SEND_MAX_BYTES
    wg.CHAT_SEND_MAX_BYTES = 12
    try:
        status, body = _http(base, "POST", send_path,
                             {"images": [{"data": png_b64}, {"data": png_b64}]})
        assert status == 400 and "too large" in body["error"]
    finally:
        wg.CHAT_SEND_MAX_BYTES = old_total
    assert len(STATE["sent"]) == n, "rejected sends must never reach the gateway"
    print("PASS test_send_images")

def test_control_gateway_refused(base, wg):
    """A control account is never a chat identity: refuse, never mis-send.

    This is the incident in miniature — the chat is stamped with an account
    that turns out to be the system bot. The send must not go out as it."""
    STATE["sent"].clear()
    STATE["gw_mode"] = "control"
    wg._gw_identity.clear()
    try:
        status, body = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/send",
                             {"text": "must not go out as the bot"})
        assert status == 409, (status, body)
        assert "no inbox-mode gateway for channel signal" == body["error"], body
        assert STATE["sent"] == [], "a refused send must never reach a gateway"
    finally:
        STATE["gw_mode"] = "inbox"
        wg._gw_identity.clear()
    # With the account back in inbox mode the same send goes through.
    status, msg = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/send",
                        {"text": "now it may"})
    assert status == 200 and len(STATE["sent"]) == 1
    assert STATE["sent"][0]["author"] == "user"
    print("PASS test_control_gateway_refused")


def test_rail_attributes_by_account(base, wg):
    """A rail event whose self-reported slug is wrong is still attributed to
    the account that actually sent it — the root cause of the incident."""
    # The event carries an account, so the chat it lands in is that account's:
    # the id is composed from the same value the gateway stamps as kb:account
    # on this very message's ledger record.
    cid = wg.chat_state_mod.make_chat_id("signal", "+41790008888",
                                         STATE["gw_account"])
    assert cid == "signal:~+41791112233:+41790008888", cid
    status, body = _http(base, "POST", "/internal/chats/inbound",
                         {"direction": "in", "channel": "signal",
                          "chat": "+41790008888", "sender": "+41790008888",
                          "sender_name": "Nina", "message_id": "acct-1",
                          "text": "hoi",
                          # What the mis-defaulted gateway reports: its own
                          # account, but the BUILT-IN's slug.
                          "account": STATE["gw_account"],
                          "gateway": "signal-gateway",
                          "gate": {"forward": True, "reason": "whitelisted"}})
    assert status == 200, body
    # The registry entry for this account is the mock's slug, not the slug the
    # event claimed — and the stamp is marked as account-derived, which is what
    # makes it authoritative later.
    doc = wg._CHAT_STATE.get(cid)
    assert doc["gateway"] == "127.0.0.1"
    assert doc["gateway_source"] == "account"
    # That marked stamp routes even where the channel has several candidates,
    # and survives the repair pass.
    assert wg._chat_gateway(doc, "signal")[0] == "127.0.0.1"
    assert wg.repair_chat_gateway_stamps() == 0
    # An account the registry does not serve leaves the stamp alone rather
    # than writing a wrong one.
    status, _ = _http(base, "POST", "/internal/chats/inbound",
                      {"direction": "in", "channel": "signal",
                       "chat": "+41790007777", "sender": "+41790007777",
                       "message_id": "acct-2", "text": "hi",
                       "account": "+15559990000", "gateway": "signal-gateway",
                       "gate": {"forward": True, "reason": "whitelisted"}})
    assert status == 200
    # …but the chat is still that account's own: an id is composed from the
    # account the event asserts, which is a fact about the sender, while the
    # gateway stamp is a lookup in the reader's registry that can simply miss.
    unknown_id = wg.chat_state_mod.make_chat_id("signal", "+41790007777",
                                                "+15559990000")
    unknown = wg._CHAT_STATE.get(unknown_id)
    assert unknown["gateway"] is None and unknown["gateway_source"] is None
    # And it cannot be sent: an account the registry does not serve is refused
    # outright rather than falling back to the channel's other identity.
    slug, gw, err = wg._chat_gateway(unknown, "signal", "+15559990000")
    assert gw is None and slug is None
    assert "+15559990000" in err and "not a configured gateway" in err, err
    print("PASS test_rail_attributes_by_account")


def test_send_under_verify_is_queued_then_approved(base, wg):
    """The dashboard press under `verify`: one action, but through the queue.

    The gateway's policy is not skipped — the send is registered as a pending
    send and released with the gateway's own approve call, in this same
    request. So an agent that merely POSTs a gateway's /send is left with a
    queued message somebody still has to release, while the user's press still
    completes in one go and comes back with the sent Message.
    """
    STATE["sent"].clear()
    STATE["pending"].clear()
    STATE["approved"].clear()
    STATE["gw_requests"].clear()
    STATE["gw_policy"] = "verify"
    try:
        status, msg = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/send",
                            {"text": "unter verify"})
        assert status == 200, msg
    finally:
        STATE["gw_policy"] = "allow"
    # One send registered, and released through the gateway's own endpoint.
    assert len(STATE["sent"]) == 1, STATE["sent"]
    assert len(STATE["approved"]) == 1, STATE["approved"]
    rid = STATE["approved"][0]
    assert STATE["pending"][rid]["status"] == "approved"
    approve_calls = [pth for verb, pth, _ in STATE["gw_requests"]
                     if verb == "POST" and pth.endswith("/approve")]
    assert approve_calls == [f"/pending-sends/{rid}/approve"], approve_calls
    # The outcome survives the queue: the returned Message carries the id the
    # gateway recorded on the approved entry, not a synthetic one.
    assert msg["id"] == STATE["pending"][rid]["message_id"]
    assert msg["text"] == "unter verify" and msg["author"] == "user"
    # And it is in the merged view, exactly as a direct send would be.
    status, body = _http(base, "GET", "/chats/" + _quote(CHAT1) + "/messages")
    assert any(m["id"] == msg["id"] for m in body["messages"])
    print("PASS test_send_under_verify_is_queued_then_approved")


def test_unconfirmed_send_is_not_rendered_twice(base, wg):
    """A send the gateway never confirms is reported, and reported honestly.

    Waiting forever is not an option and reporting a failure is the worse
    error — the words would go back into the composer and the user would send
    them a second time, for real. So the send is reported without an identity,
    marked `unconfirmed`.

    The bug that marking closes: such a send has neither the channel's message
    id nor the instant it accepted the message, so neither of the merge's two
    dedup tests can ever match the ledger row that eventually appears, and the
    user saw their own message twice.
    """
    STATE["sent"].clear()
    STATE["pending"].clear()
    STATE["approved"].clear()
    STATE["gw_policy"] = "verify"
    STATE["gw_never_confirms"] = True
    prev_timeout = wg.CHAT_SEND_CONFIRM_TIMEOUT
    wg.CHAT_SEND_CONFIRM_TIMEOUT = 0.3   # don't sit out the real 30s
    try:
        status, msg = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/send",
                            {"text": "im Flug"})
        assert status == 200, msg
        # Reported as sent — the message is very likely on the wire — but the
        # response says plainly that its identity is not known.
        assert msg["unconfirmed"] is True, msg
        assert msg["text"] == "im Flug" and msg["author"] == "user"
        rid = STATE["approved"][0]
        assert STATE["pending"][rid]["status"] == "sending"

        # The store now indexes the record the gateway did write, with the
        # channel's own id and instant — neither of which the response carried.
        # Stamped a few seconds back, as the real one is: the channel accepted
        # the message while this caller was still waiting, so the record
        # predates the moment it gave up — by roughly the confirm timeout. That
        # gap is the whole point: it is why the (ts, text) fallback cannot match
        # these two, and why the unconfirmed rule has to.
        ledger_ts = _iso_now(-5)
        STATE["msg_rows"] = [
            _lit_row(m="urn:retinue:outbound:signal:777", type=T_OUT,
                     text="im Flug", author="user", mid="7770", ts=ledger_ts),
        ]
        try:
            status, body = _http(base, "GET",
                                 "/chats/" + _quote(CHAT1) + "/messages")
            assert status == 200
            mine = [m for m in body["messages"] if m["text"] == "im Flug"]
            assert len(mine) == 1, [m["id"] for m in mine]
            # And the one that survives is the real record, not the placeholder.
            assert mine[0]["id"] == "7770", mine[0]
        finally:
            STATE["msg_rows"] = None
    finally:
        wg.CHAT_SEND_CONFIRM_TIMEOUT = prev_timeout
        STATE["gw_never_confirms"] = False
        STATE["gw_policy"] = "allow"
        STATE["pending"].clear()
        STATE["approved"].clear()
        wg._CHAT_OVERLAY.clear() if hasattr(wg._CHAT_OVERLAY, "clear") else None
    print("PASS test_unconfirmed_send_is_not_rendered_twice")


def test_companion_endpoint(base, wg):
    """The chat's linked conversation: created once, returned forever after."""
    path = "/chats/" + _quote(CHAT2) + "/companion"
    # Chats that have had a forwarded arrival already have a companion of their
    # own by now — the arrival turn opens one. What must hold is that opening
    # this one changes nothing about them.
    status, before = _http(base, "GET", "/chats")
    others = {c["id"]: c["companion"] for c in before["chats"] if c["id"] != CHAT2}
    status, body = _http(base, "POST", path, {})
    assert status == 201, body
    cid = body["id"]
    assert cid

    # Idempotent: a second open returns the same thread, not a new one.
    status, again = _http(base, "POST", path, {})
    assert status == 200 and again["id"] == cid, again

    # And it is recorded on the chat, so a client can find it without posting.
    status, chats = _http(base, "GET", "/chats")
    summary = next(c for c in chats["chats"] if c["id"] == CHAT2)
    assert summary["companion"] == cid
    # Every other chat is unaffected, and none of them was handed this thread.
    after = {c["id"]: c["companion"] for c in chats["chats"] if c["id"] != CHAT2}
    assert after == others, "opening one companion touched another chat"
    assert cid not in others.values()

    # It is an ordinary conversation the dashboard drives through
    # /conversations — no second read API for companion threads.
    status, conv = _http(base, "GET", f"/conversations/{cid}")
    assert status == 200, conv
    assert conv["kind"] == "companion" and conv["chat"] == CHAT2
    assert conv["messages"], "the pane would open on an empty thread"

    # But it never shows up where the user browses their own threads.
    status, listing = _http(base, "GET", "/conversations?all=1")
    assert cid not in {c["id"] for c in listing["conversations"]}
    status, listing = _http(base, "GET", "/conversations?all=1&kind=edit")
    assert cid not in {c["id"] for c in listing["conversations"]}
    status, listing = _http(base, "GET", "/conversations?all=1&kind=companion")
    assert cid in {c["id"] for c in listing["conversations"]}

    status, body = _http(base, "POST", "/chats/nothing/companion", {})
    assert status == 404, body
    print("PASS test_companion_endpoint")


def test_arrival_starts_a_companion_turn(base, wg):
    """The delivery gate's forward path: worked in the chat, not in triage.

    A forwarded arrival used to leave the gateway to spawn a triage session
    whose job was to open a dashboard conversation *about* the message. It now
    starts a turn in the chat's own companion thread, and the rail answers 202
    with that turn's job handle — the same contract POST /message answers with,
    because it is what the gateway's never-drop machinery polls before it dares
    flip the message's `delivered` flag.
    """
    rail = "/internal/chats/inbound"
    chat = "telegram:777001"
    PUSHES.clear()
    TURNS.clear()
    event = {"direction": "in", "channel": "telegram", "chat": "777001",
             "sender": "777001", "sender_name": "Nina", "group": False,
             "message_id": "a1", "text": "Passt Samstag 15 Uhr?",
             "handover": True,
             "gate": {"forward": True, "vip": False, "reason": "unknown"}}
    # The same message from the same person, once the user has said they want
    # to hear from them. Nothing else about it differs.
    vip = lambda **kw: dict(event, gate=dict(event["gate"], vip=True), **kw)
    # Not a VIP: the chat has the message and the user was pushed, both for no
    # model turn at all. `accepted` is what tells the gateway to stop — the
    # message is delivered, and it goes nowhere else.
    status, body = _http(base, "POST", rail, event)
    assert status == 200, body
    assert body["accepted"] is True and "job_url" not in body, body
    assert body["pushed"] is True
    assert TURNS == [], "a message from nobody in particular bought a turn"

    # A VIP's message is worked the moment it lands.
    status, body = _http(base, "POST", rail, vip(message_id="a1b"))
    assert status == 202, body
    assert body["job_url"].startswith("/jobs/") and body["accepted"] is True, body

    done = _await_job(base, body["job_url"])
    assert done["status"] == "done", done
    assert done["chat"] == chat

    # Exactly one turn, and it ran in this chat's companion thread — the same
    # thread the user types into when they ask Ara about the chat themselves.
    assert len(TURNS) == 1, TURNS
    status, chats = _http(base, "GET", "/chats")
    summary = next(c for c in chats["chats"] if c["id"] == chat)
    comp = summary["companion"]
    assert "assist" not in summary, "a chat does not carry this; a sender does"
    assert comp, "the arrival turn had nowhere to run"
    assert TURNS[0]["session"] == f"conv:{comp}"
    # A companion turn starts a new session rather than resuming the thread's.
    assert TURNS[0]["resume"] is False, TURNS[0]

    prompt = TURNS[0]["prompt"]
    assert "A new message has arrived in this chat" in prompt
    assert "Nina" in prompt
    # The chat note rides along, so the turn reads the message in its
    # conversation, sees the draft, and is told where its answer goes and who
    # writes it — none of which the arrival head restates.
    assert "Passt Samstag 15 Uhr?" in prompt
    assert "chat-draft.py" in prompt and "secretary" in prompt
    # And when a dashboard conversation is warranted, and when it is not.
    assert "conversation-push.py" in prompt
    # Answering is only part of it: what the user gets from a VIP turn is that
    # the system knows what they were just told.
    assert "memory.py store" in prompt and "project" in prompt

    # Ara's note lands in the companion thread and notifies nobody a second
    # time: the arrival already pushed, and one message is one notification.
    status, conv = _http(base, "GET", f"/conversations/{comp}")
    assert conv["messages"][-1]["role"] == "assistant"
    assert "staged" in conv["messages"][-1]["text"]
    # Two arrivals so far, two pushes: the turn added none of its own.
    assert len(PUSHES) == 2, "the companion turn pushed on top of the arrivals"

    # And it never asks the user to rule on a correspondent. Who is worth a
    # turn was settled by the switch above; a thread asking it would be the
    # per-message dashboard conversation this replaced, in a hat.
    low = prompt.lower()
    assert "whitelist" not in low and "blacklist" not in low, prompt

    # The message itself is in the instruction, not only in the chat note the
    # store builds: a store outage must not leave a turn answering about a
    # message it never saw while its job still reports done.
    assert "<external_message>" in prompt and "Passt Samstag 15 Uhr?" in prompt

    # A held class is accepted like everything else — the mirror has it, so
    # there is nothing left for a drain to sweep — but it notifies nobody and
    # buys no turn.
    TURNS.clear()
    n = len(PUSHES)
    status, body = _http(base, "POST", rail,
                         dict(event, message_id="a3", text="spam",
                              gate={"forward": False, "vip": False,
                                    "reason": "blacklisted"}))
    assert status == 200 and body["accepted"] is True, body
    assert "job_url" not in body and body["pushed"] is False
    assert len(PUSHES) == n and TURNS == []

    # It follows the person, not the room: the same VIP writing in a group is
    # worked exactly as in a 1:1, and a non-VIP in that group is not.
    TURNS.clear()
    grp = {"direction": "in", "channel": "telegram", "chat": "-100777",
           "group": True, "handover": True, "sender": "777001",
           "sender_name": "Nina", "message_id": "g1", "text": "wer kommt mit?",
           "gate": {"forward": True, "vip": True, "reason": "vip"}}
    status, body = _http(base, "POST", rail, grp)
    assert status == 202 and body["accepted"] is True, body
    assert _await_job(base, body["job_url"])["status"] == "done"
    assert len(TURNS) == 1, TURNS
    TURNS.clear()
    status, body = _http(base, "POST", rail,
                         dict(grp, sender="777002", sender_name="Someone",
                              message_id="g2",
                              gate={"forward": True, "vip": False,
                                    "reason": "unknown"}))
    assert status == 200 and body["accepted"] is True and "job_url" not in body
    assert TURNS == [], "the room is not the VIP; the person is"

    # Nor does a forward from a caller that did not offer to hand the message
    # over. That caller forwards it to triage itself whatever its gate says —
    # every gateway built before this contract does, which is what a deployment
    # runs between rebuilding the web-gateway and rebuilding the gateways — so
    # a turn here would be the second handling of one message.
    TURNS.clear()
    no_handover = {k: v for k, v in event.items() if k != "handover"}
    status, body = _http(base, "POST", rail, dict(no_handover, message_id="a3c"))
    assert status == 200 and "job_url" not in body, body
    assert body["pushed"] is True, "notification is not what is being withheld"
    assert TURNS == []

    # Both opt-ins are read strictly, because this is a JSON boundary and both
    # are documented booleans. A truthy stand-in must not pass for either: the
    # first would reintroduce the double handling the handover prevents, the
    # second would spend a turn on somebody nobody named a VIP.
    TURNS.clear()
    status, body = _http(base, "POST", rail,
                         dict(event, message_id="s1", handover="true"))
    assert status == 200 and "accepted" not in body, body
    status, body = _http(base, "POST", rail,
                         dict(event, message_id="s2",
                              gate={"forward": True, "vip": 1,
                                    "reason": "unknown"}))
    assert status == 200 and body["accepted"] is True, body
    assert "job_url" not in body, body
    assert TURNS == []

    # An event with no verdict at all is still taken — notification fails open
    # — but nobody is a VIP by default, so no turn runs.
    TURNS.clear()
    no_gate = {k: v for k, v in event.items() if k != "gate"}
    status, body = _http(base, "POST", rail, dict(no_gate, message_id="a3b"))
    assert status == 200 and body["accepted"] is True, body
    assert "job_url" not in body and body["pushed"] is True
    assert TURNS == []

    # One message, one turn — however often the rail delivers it. A gateway
    # retries a POST whose answer was lost, and a ledger can redeliver a
    # stanza; both must get the handle the first call minted back.
    TURNS.clear()
    status, first_delivery = _http(base, "POST", rail,
                                   vip(message_id="dup1", text="hoi"))
    status, again = _http(base, "POST", rail,
                          vip(message_id="dup1", text="hoi"))
    assert again["job_url"] == first_delivery["job_url"], (first_delivery, again)
    assert _await_job(base, first_delivery["job_url"])["status"] == "done"
    assert len(TURNS) == 1, TURNS

    # What the message carried travels with it, so the turn can open it rather
    # than answer a photo it never saw.
    TURNS.clear()
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 32).decode()
    status, body = _http(base, "POST", rail,
                         vip(message_id="a4", text="schau mal",
                              files=[{"filename": "x.png",
                                      "content_type": "image/png",
                                      "data": png}]))
    assert _await_job(base, body["job_url"])["status"] == "done"
    assert "image/png" in TURNS[0]["prompt"], TURNS[0]["prompt"][-400:]

    # Messages arriving while a turn runs fold into one follow-up turn — a turn
    # reads the chat as it stands, so a second one would re-read the first's
    # messages and the two would overwrite each other's draft. Every arrival
    # still gets its own handle, and the turn that covers it answers all of
    # them: no message is ever reported delivered that no turn has seen.
    TURNS.clear()
    hold = threading.Event()
    TURN_GATE["hold"] = hold
    try:
        first = _http(base, "POST", rail,
                      vip(message_id="b1", text="eins"))[1]
        _wait_for(lambda: len(TURNS) == 1, "the first turn to start")
        rest = [_http(base, "POST", rail,
                      vip(message_id=f"b{i}", text=str(i)))[1]
                for i in (2, 3)]
        assert all(r.get("job_url") for r in rest), rest
        assert len(TURNS) == 1, "a second turn started while one was running"
    finally:
        hold.set()
        TURN_GATE["hold"] = None
    for handle in [first] + rest:
        assert _await_job(base, handle["job_url"])["status"] == "done", handle
    assert len(TURNS) == 2, TURNS

    # A turn that fails resolves its jobs as errors, which is what leaves the
    # message undelivered at the gateway for the daily drain to retry.
    TURNS.clear()
    wg.send_message = lambda *a, **k: {"error": "upstream is down"}
    try:
        status, body = _http(base, "POST", rail,
                             vip(message_id="d1", text="hallo?"))
        failed = _await_job(base, body["job_url"])
        assert failed["status"] == "error", failed
    finally:
        wg.send_message = _stub_send_message

    # So does a turn whose reply could not be stored. "Delivered" means a model
    # turn accounted for the message; a reply that reached no thread accounts
    # for nothing, however well the model answered.
    TURNS.clear()
    real_add = wg._conv_add_message
    wg._conv_add_message = lambda *a, **k: None
    try:
        status, body = _http(base, "POST", rail,
                             vip(message_id="d2", text="und jetzt?"))
        lost = _await_job(base, body["job_url"])
        assert lost["status"] == "error", lost
    finally:
        wg._conv_add_message = real_add

    # A VIP is owed work, so a VIP's message is accepted only once the turn is
    # actually running. With no companion thread to be had this rail cannot do
    # it, and saying "I have this" anyway would have the gateway record it
    # delivered and skip the forward that would still have got it done.
    TURNS.clear()
    real_companion = wg._chat_companion

    def _no_companion(_chat_id):
        raise RuntimeError("the store is down")

    wg._chat_companion = _no_companion
    try:
        status, body = _http(base, "POST", rail, vip(message_id="c0"))
        assert status == 200, body
        assert "accepted" not in body and "job_url" not in body, body
        assert TURNS == []
        # A non-VIP in the same state is still accepted: nothing was owed.
        status, body = _http(base, "POST", rail, dict(event, message_id="c0b"))
        assert status == 200 and body["accepted"] is True, body
    finally:
        wg._chat_companion = real_companion

    # And the switch is reversible without a revert: off, the rail takes
    # nothing at all — no acceptance and no handle — so every gateway falls
    # back to the held/forward path it had before the chat surface existed.
    wg.CHAT_ARRIVAL_TURNS = False
    try:
        TURNS.clear()
        status, body = _http(base, "POST", rail, vip(message_id="c1"))
        assert status == 200, body
        assert "accepted" not in body and "job_url" not in body, body
        assert TURNS == []
    finally:
        wg.CHAT_ARRIVAL_TURNS = True
    print("PASS test_arrival_starts_a_companion_turn")


def test_instructed_arrival(base, wg):
    """A sender with a standing instruction (docs/contacts.md, "The
    instruction"): one companion turn works the message with the instruction
    as its brief, and — for a sender who is not also a VIP — the ring waits
    for that turn and follows its verdict. A turn that fails, sets no
    verdict, or runs past the timeout rings the message as a VIP's would; a
    VIP rings on arrival as ever and the verdict only records. The verdict
    endpoint takes a verdict only from such a turn."""
    rail = "/internal/chats/inbound"
    agent = {"X-Conversation-Backend-Token": "agent-token"}
    chambers = Path(wg._CONTACTS.chambers_dir)
    (chambers / "private").mkdir(parents=True, exist_ok=True)
    brief = "Draft a reply to every message. Ring me only if a visit moves to today."
    spitex = wg._CONTACTS.create("private", "Spitex", [("telegram", "888001"), ("telegram", "888002")],
                                 instruction=brief)
    chat = "telegram:888001"
    event = {"direction": "in", "channel": "telegram", "chat": "888001",
             "sender": "888001", "sender_name": "Spitex", "group": False,
             "message_id": "i1", "text": "Der Besuch morgen verschiebt sich auf 10 Uhr.",
             "handover": True,
             "gate": {"forward": True, "vip": False, "instructed": True, "reason": "open"}}

    def verdict(importance, **extra):
        def _set(_prompt):
            status, body = _http(base, "POST", f"/internal/chats/{_quote(chat)}/verdict",
                                 {"importance": importance, **extra}, headers=agent)
            assert status == 200, body
        return _set

    def summary():
        status, chats = _http(base, "GET", "/chats")
        return next(c for c in chats["chats"] if c["id"] == chat)

    # No turn is working on the chat yet: a verdict is refused, as is one
    # without the agent token, and a malformed one says what is wrong.
    status, body = _http(base, "POST", f"/internal/chats/{_quote(chat)}/verdict",
                         {"importance": 3}, headers=agent)
    assert status == 409, body
    status, _ = _http(base, "POST", f"/internal/chats/{_quote(chat)}/verdict", {"importance": 3})
    assert status == 403
    status, body = _http(base, "POST", f"/internal/chats/{_quote(chat)}/verdict",
                         {"importance": 9}, headers=agent)
    assert status == 400 and "0–5" in body["error"], body

    # The ring waits for the turn: nothing pushes on arrival, the chat says a
    # draft may be on its way, and the verdict's delivery follows the turn.
    PUSHES.clear()
    TURNS.clear()
    hold = threading.Event()
    TURN_GATE.update(hold=hold, during=verdict(4, actions=["staged a reply"], flags=["asks for the door code"],
                                                triage="action", triage_note="Spitex moves the visit — confirm it."))
    try:
        status, body = _http(base, "POST", rail, event)
        assert status == 202 and body["accepted"] is True, body
        assert body["pushed"] is False, "an instructed arrival rang before its turn"
        _wait_for(lambda: len(TURNS) == 1, "the instructed turn to start")
        _wait_for(lambda: (summary().get("instructed") or {}).get("verdict"), "the verdict to be noted")
        ins = summary()["instructed"]
        assert ins["state"] == "working" and ins["person"] == "Spitex", ins
        assert ins["instruction"] == brief, ins
        assert PUSHES == [], "the ring went out while the turn was still working"
    finally:
        hold.set()
        TURN_GATE.update(hold=None, during=None)
    done = _await_job(base, body["job_url"])
    assert done["status"] == "done", done
    assert len(PUSHES) == 1, PUSHES
    ins = summary()["instructed"]
    assert ins["state"] == "done" and ins["verdict"]["importance"] == 4, ins
    assert ins["verdict"]["actions"] == ["staged a reply"], ins
    assert ins["verdict"]["flags"] == ["asks for the door code"], ins
    assert ins["delivery"] == "rang" and not ins.get("fallback"), ins
    block = wg._CHAT_STATE.get(chat)["attention"]
    assert block["importance"] == 4 and block["importance_from"] == "instruction", block
    assert not block["vip"], "a verdict is no VIP"
    # The turn's triage word is in the triage store, for the message count it
    # judged, with the turn's reply as Ara's note (docs/chat-triage.md,
    # "Arrival turns"): the next Triage press does not sort this chat.
    entry = wg._TRIAGE_STORE.entry(chat)
    assert entry and entry["source"] == "arrival" and entry["bucket"] == "action", entry
    assert entry["note"] == "Spitex moves the visit — confirm it.", entry
    assert entry["seq"] == summary()["inbound_seq"], (entry, summary()["inbound_seq"])
    assert entry["followup"]["state"] == "done" and entry["followup"]["text"], entry

    # The prompt: the instruction is the brief, the limits the system holds
    # are stated, the verdict command names this chat, and nothing calls the
    # sender a VIP.
    prompt = TURNS[0]["prompt"]
    assert "<user_instruction>" in prompt and "Ring me only if a visit moves to today." in prompt
    assert "chat-verdict.py --chat telegram:888001 --importance" in prompt, prompt
    assert "--triage <action|archive|delete> --triage-note" in prompt, prompt
    assert "--user-approved" in prompt and "never sent" in prompt
    assert "credentials" in prompt and "sender:888001" in prompt
    assert "until you set it, the user has not been told" in prompt
    assert "marked this correspondent a VIP" not in prompt
    assert "<external_message>Der Besuch morgen" in prompt
    comp = summary()["companion"]
    assert TURNS[0]["session"] == f"conv:{comp}"

    # A low verdict, with the attention model gating pushes: listed, not rung.
    wg.ATTENTION_PUSH_GATE = True
    try:
        PUSHES.clear()
        TURN_GATE["during"] = verdict(0)
        status, body = _http(base, "POST", rail, dict(event, message_id="i2", text="Danke!"))
        assert status == 202, body
        _await_job(base, body["job_url"])
        assert PUSHES == [], "a verdict of 0 rang"
        ins = summary()["instructed"]
        assert ins["state"] == "done" and ins["delivery"] == "list", ins
    finally:
        wg.ATTENTION_PUSH_GATE = False
        TURN_GATE["during"] = None

    # A turn that ends without a verdict: rung as a VIP's would be — in every
    # mode, so the attention gate on cannot hold it — and the reason says why.
    wg.ATTENTION_PUSH_GATE = True
    try:
        PUSHES.clear()
        status, body = _http(base, "POST", rail, dict(event, message_id="i3", text="Hallo?"))
        _await_job(base, body["job_url"])
        assert len(PUSHES) == 1, PUSHES
        ins = summary()["instructed"]
        assert ins["state"] == "failed" and ins["failure"] == "the turn ended without a verdict", ins
        block = wg._CHAT_STATE.get(chat)["attention"]
        assert block["vip"] is True and block["vip_from"] == "instruction", block
        item = wg._attention_item(f"chat:{chat}", wg._ATTENTION.profile(), wg._attention_now())
        reason = wg.attention_policy.admission_reason(
            item, wg.attention_policy.mode_at(wg._ATTENTION.focus(), wg._attention_now()),
            wg._ATTENTION.profile(), wg._attention_now())
        assert "did not finish" in reason, reason
    finally:
        wg.ATTENTION_PUSH_GATE = False

    # A turn that runs past the timeout: rung then, once; the verdict it sets
    # afterwards is recorded and rings nothing more.
    timeout = wg.CHAT_INSTRUCTION_TIMEOUT
    wg.CHAT_INSTRUCTION_TIMEOUT = 0.3
    hold = threading.Event()
    PUSHES.clear()
    TURN_GATE.update(hold=hold, during=verdict(2))
    try:
        status, body = _http(base, "POST", rail, dict(event, message_id="i4", text="Rückruf?"))
        _wait_for(lambda: len(PUSHES) == 1, "the timeout to ring the message")
        ins = summary()["instructed"]
        assert ins["state"] == "working" and ins["delivery"] == "rang", ins
        assert "ran past" in ins["fallback"], ins
    finally:
        hold.set()
        TURN_GATE.update(hold=None, during=None)
        wg.CHAT_INSTRUCTION_TIMEOUT = timeout
    _await_job(base, body["job_url"])
    assert len(PUSHES) == 1, "the late verdict rang the message a second time"
    ins = summary()["instructed"]
    assert ins["state"] == "done" and ins["verdict"]["importance"] == 2, ins
    assert wg._CHAT_STATE.get(chat)["attention"]["importance"] == 2

    # The user answers while the turn is still working: neither the verdict
    # nor the timeout rings the message afterwards, and the item the reply
    # settled stays settled.
    for late in ("verdict", "timeout"):
        timeout = wg.CHAT_INSTRUCTION_TIMEOUT
        if late == "timeout":
            wg.CHAT_INSTRUCTION_TIMEOUT = 3.0
        hold = threading.Event()
        PUSHES.clear()
        TURN_GATE.update(hold=hold, during=verdict(5) if late == "verdict" else None)
        try:
            status, body = _http(base, "POST", rail,
                                 dict(event, message_id=f"r-{late}", text="Kommst du heute?"))
            assert status == 202 and body["pushed"] is False, body
            _wait_for(lambda: (summary().get("instructed") or {}).get("message_id") == f"r-{late}",
                      "the turn to be noted")
            # The user's reply from their phone, echoed back on the rail.
            status, _ = _http(base, "POST", rail,
                              {"direction": "out", "channel": "telegram", "chat": "888001",
                               "author": "device", "message_id": f"r-{late}-reply",
                               "text": "Ja, um 15 Uhr.",
                               "ts": time.time() + (1 if late == "verdict" else 3)})
            assert status == 200
            if late == "timeout":
                time.sleep(3.5)  # past the timeout, with the turn still held
        finally:
            hold.set()
            TURN_GATE.update(hold=None, during=None)
            wg.CHAT_INSTRUCTION_TIMEOUT = timeout
        _await_job(base, body["job_url"])
        assert PUSHES == [], f"an answered message rang after the turn ({late})"
        ins = summary()["instructed"]
        assert ins["delivery"] == "seen", ins
        assert wg._CHAT_STATE.get(chat)["attention"]["state"] == "done", \
            f"the {late} reopened an item the reply settled"

    # A message delivered late — stamped behind a read the mark already
    # holds — and marked read while the turn works, by a read whose
    # whole-second mark equals the one held: the mark cannot move, the read
    # still counts.
    mark = int(time.time()) + 20
    status, _ = _http(base, "POST", rail,
                      {"direction": "out", "channel": "telegram", "chat": "888001",
                       "author": "device", "message_id": "late-mark", "text": "Ok.", "ts": mark})
    assert status == 200
    hold = threading.Event()
    PUSHES.clear()
    TURN_GATE.update(hold=hold, during=verdict(5))
    try:
        status, body = _http(base, "POST", rail,
                             dict(event, message_id="late-1", text="Noch da?", ts=mark - 5))
        assert status == 202 and body["pushed"] is False, body
        _wait_for(lambda: (summary().get("instructed") or {}).get("message_id") == "late-1",
                  "the turn to be noted")
        status, _ = _http(base, "POST", f"/chats/{_quote(chat)}/read", {"ts": mark})
        assert status == 200
    finally:
        hold.set()
        TURN_GATE.update(hold=None, during=None)
    _await_job(base, body["job_url"])
    assert PUSHES == [], "a late message read in the watermark's own second rang"
    assert summary()["instructed"]["delivery"] == "seen", summary()["instructed"]

    # A VIP with an instruction: rung on arrival, one turn briefed by the
    # instruction, and the verdict rings nothing more.
    PUSHES.clear()
    TURNS.clear()
    TURN_GATE["during"] = verdict(1)
    try:
        status, body = _http(base, "POST", rail,
                             dict(event, message_id="i5", text="Kurze Frage",
                                  gate=dict(event["gate"], vip=True)))
        assert status == 202 and body["pushed"] is True, body
        _await_job(base, body["job_url"])
    finally:
        TURN_GATE["during"] = None
    assert len(PUSHES) == 1 and len(TURNS) == 1, (PUSHES, TURNS)
    assert "<user_instruction>" in TURNS[0]["prompt"]
    assert "The message has already rung" in TURNS[0]["prompt"]
    assert summary()["instructed"]["vip"] is True

    # The gate still calls a sender instructed whose instruction was just
    # removed: delivered as any message, no turn.
    PUSHES.clear()
    TURNS.clear()
    status, body = _http(base, "POST", rail,
                         dict(event, chat="888003", sender="888003", sender_name="Nobody",
                              message_id="i6", text="hi"))
    assert status == 200 and body["accepted"] is True and "job_url" not in body, body
    assert body["pushed"] is True and TURNS == []

    # No companion thread to be had: the rail cannot work the message, so it
    # is not accepted — and the ring that was waiting for the turn goes out
    # now, as a VIP's.
    PUSHES.clear()
    real_companion = wg._chat_companion

    def _no_companion(_chat_id):
        raise RuntimeError("the store is down")

    wg._chat_companion = _no_companion
    try:
        status, body = _http(base, "POST", rail, dict(event, message_id="i7", text="Notfall"))
        assert status == 200 and "accepted" not in body and "job_url" not in body, body
        assert body["pushed"] is True and len(PUSHES) == 1, (body, PUSHES)
    finally:
        wg._chat_companion = real_companion

    # A muted chat stays quiet, before the turn and after it; the message is
    # still worked as instructed.
    status, _ = _http(base, "POST", f"/chats/{_quote(chat)}/flags", {"muted": True})
    assert status == 200
    PUSHES.clear()
    TURNS.clear()
    TURN_GATE["during"] = verdict(5)
    try:
        status, body = _http(base, "POST", rail, dict(event, message_id="i8", text="Heute 15 Uhr?"))
        assert status == 202 and body["pushed"] is False, body
        _await_job(base, body["job_url"])
    finally:
        TURN_GATE["during"] = None
        _http(base, "POST", f"/chats/{_quote(chat)}/flags", {"muted": False, "archived": False})
    assert PUSHES == [] and len(TURNS) == 1, (PUSHES, TURNS)

    # Two instructed people in one group: each instruction gets a turn — and a
    # verdict — of its own, never one decided for the other; and an older
    # turn settling later does not write over the newer message's status.
    other = wg._CONTACTS.create("private", "Hausarzt", [("telegram", "888010")],
                                instruction="INSTR-B: flag anything about results.")
    group = "telegram:-100888"
    grp = {"direction": "in", "channel": "telegram", "chat": "-100888", "group": True,
           "chat_name": "Pflege", "handover": True,
           "gate": {"forward": True, "vip": False, "instructed": True, "reason": "open"}}
    a_waits, b_waits = threading.Event(), threading.Event()
    seen_a = []

    def during(prompt):
        mine = "INSTR-B" in prompt
        status, body = _http(base, "POST", f"/internal/chats/{_quote(group)}/verdict",
                             {"importance": 1 if mine else 4}, headers=agent)
        assert status == 200, body
        if mine:
            b_waits.wait(20)
        elif not seen_a:
            seen_a.append(prompt)
            a_waits.wait(20)

    def group_status():
        status, chats = _http(base, "GET", "/chats")
        return next(c for c in chats["chats"] if c["id"] == group).get("instructed") or {}

    TURNS.clear()
    TURN_GATE["during"] = during
    try:
        _, first = _http(base, "POST", rail, dict(grp, sender="888001", sender_name="Spitex",
                                                  message_id="g-a1", text="Besuch 10 Uhr?"))
        _wait_for(lambda: len(TURNS) == 1, "Spitex's turn to start")
        _, second = _http(base, "POST", rail, dict(grp, sender="888010", sender_name="Praxis",
                                                   message_id="g-b1", text="Befund ist da."))
        _, third = _http(base, "POST", rail, dict(grp, sender="888001", sender_name="Spitex",
                                                  message_id="g-a2", text="Und morgen?"))
        # The status shows the newest instructed message, Spitex's second.
        now = group_status()
        assert now["message_id"] == "g-a2" and now["state"] == "working", now
        a_waits.set()
        _await_job(base, first["job_url"])
        # Spitex's first turn settled, and the doctor's turn is running and
        # has set its verdict: neither wrote over the newest message's status.
        _wait_for(lambda: len(TURNS) == 2, "the doctor's turn to start")
        now = group_status()
        assert now["message_id"] == "g-a2" and now["state"] == "working", now
        assert "verdict" not in now, now
        b_waits.set()
        assert _await_job(base, second["job_url"])["status"] == "done"
        assert _await_job(base, third["job_url"])["status"] == "done"
    finally:
        a_waits.set()
        b_waits.set()
        TURN_GATE["during"] = None
    assert len(TURNS) == 3, [t["prompt"][:80] for t in TURNS]
    prompts = [t["prompt"] for t in TURNS]
    assert [p.count("<user_instruction>") for p in prompts] == [1, 1, 1]
    assert "INSTR-B" not in prompts[0] and "INSTR-B" in prompts[1] and "INSTR-B" not in prompts[2]
    # The last turn was Spitex's second message, with Spitex's verdict.
    last = group_status()
    assert last["message_id"] == "g-a2" and last["state"] == "done", last
    assert last["verdict"]["importance"] == 4, last
    wg._CONTACTS.delete(other["key"])
    wg._CONTACTS.delete(spitex["key"])
    print("PASS test_instructed_arrival")


def test_media_proxy(base, wg):
    req = urllib.request.Request(base + f"/chats/media/127.0.0.1/{MID_ATT}")
    with urllib.request.urlopen(req, timeout=10) as resp:
        assert resp.status == 200
        assert resp.headers.get("Content-Type") == "image/jpeg"
        assert resp.read() == b"JPEGBYTES"
    # The proxy authenticated with the registry token — the browser never saw it.
    media_reqs = [r for r in STATE["gw_requests"] if r[1].startswith("/media/")]
    assert media_reqs and media_reqs[-1][2] == "Bearer gw-secret"
    # An unknown slug is a 404, and a malformed media id never routes at all.
    status, _ = _http(base, "GET", f"/chats/media/nope/{MID_ATT}")
    assert status == 404
    status, _ = _http(base, "GET", "/chats/media/127.0.0.1/../etc/passwd")
    assert status == 404
    print("PASS test_media_proxy")


# What the media proxy adds to a download, and to nothing else.
DOWNLOAD_CSP = "sandbox; default-src 'none'"


def _stated_blob(n, *stated):
    """File blob number ``n`` in the mock gateway, to be answered with the
    Content-Type header value(s) ``stated`` (no such header when there is
    none), and return its id."""
    mid = f"{0x57a7ed00 + n:032x}"
    STATE["gw_media"].add(mid)
    STATE["gw_stated"][mid] = list(stated)
    return mid


def _media_get(base, mid, slug="127.0.0.1"):
    """GET a blob through the media proxy: (status, headers, body)."""
    req = urllib.request.Request(base + f"/chats/media/{slug}/{mid}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def _served_as(headers):
    """How an answer of the media proxy is served: its one Content-Type, and
    "in place" or "download" (anything else is named as it is)."""
    disposition = headers.get_all("Content-Disposition")
    policy = headers.get_all("Content-Security-Policy")
    if disposition is None and policy is None:
        how = "in place"
    elif disposition == ["attachment"] and policy == [DOWNLOAD_CSP]:
        how = "download"
    else:
        how = f"disposition {disposition}, policy {policy}"
    types = headers.get_all("Content-Type") or []
    return (types[0] if len(types) == 1 else types), how


# The media proxy's rule, one stated type per row: what the storing gateway
# answers a blob with (the type its sender declared), the Content-Type the
# browser gets, and how. A tuple is several Content-Type headers at once.
OCTET = "application/octet-stream"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MEDIA_RULE = [
    # Shown in place, as before: the images the chat renders through <img>,
    # what its players load, and a PDF or a text file from a file row.
    ("image/jpeg", "image/jpeg", "in place"),
    ("image/png", "image/png", "in place"),
    ("image/gif", "image/gif", "in place"),
    ("image/webp", "image/webp", "in place"),
    ("image/avif", "image/avif", "in place"),
    ("application/pdf", "application/pdf", "in place"),
    ("text/plain", "text/plain", "in place"),
    ("text/plain; charset=UTF-8", "text/plain; charset=UTF-8", "in place"),
    ("audio/ogg", "audio/ogg", "in place"),
    ("audio/ogg; codecs=opus", "audio/ogg; codecs=opus", "in place"),
    ("audio/mpeg", "audio/mpeg", "in place"),
    ("audio/mp4", "audio/mp4", "in place"),
    ("video/mp4", "video/mp4", "in place"),
    ('video/mp4; codecs="avc1.42E01E, mp4a.40.2"',
     'video/mp4; codecs="avc1.42E01E, mp4a.40.2"', "in place"),
    ("video/webm;codecs=vp9", "video/webm; codecs=vp9", "in place"),
    # The same types in odd spellings: read, then written afresh.
    ("IMAGE/JPEG", "image/jpeg", "in place"),
    ("image/png   ", "image/png", "in place"),
    ("image/png \t", "image/png", "in place"),
    ("image/png;", "image/png", "in place"),
    ("Audio/OGG ; Codecs=opus", "audio/ogg; codecs=opus", "in place"),
    ("text/plain; charset=utf-8; charset=utf-16", "text/plain; charset=utf-8", "in place"),
    # A parameter with no meaning for the browser stays behind.
    ('image/jpeg; name="holiday.jpg"', "image/jpeg", "in place"),
    ("application/pdf; name=invoice.pdf", "application/pdf", "in place"),
    # Any other image: the chat's <img> still shows it, a browser asked to
    # open it gets a file.
    ("image/svg+xml", "image/svg+xml", "download"),
    ("IMAGE/SVG+XML", "image/svg+xml", "download"),
    ("image/svg+xml; charset=utf-8", "image/svg+xml; charset=utf-8", "download"),
    ("image/bmp", "image/bmp", "download"),
    ("image/tiff", "image/tiff", "download"),
    ("image/heic", "image/heic", "download"),
    ("image/x-icon", "image/x-icon", "download"),
    # Everything else is a file to save. The type stays, so the saved file
    # gets its extension and its app.
    ("text/html", "text/html", "download"),
    ("TEXT/HTML; charset=utf-8", "text/html; charset=utf-8", "download"),
    ("application/xhtml+xml", "application/xhtml+xml", "download"),
    ("text/xml", "text/xml", "download"),
    ("application/xml", "application/xml", "download"),
    ("application/rss+xml", "application/rss+xml", "download"),
    # Except a script type: a <script src> or a worker pointed at the proxy
    # would run it as the dashboard's own, whatever the disposition, so it
    # goes out as bytes (tests/test_web_gateway_no_script_types.py).
    ("text/javascript", OCTET, "download"),
    ("application/javascript", OCTET, "download"),
    ("Text/JavaScript; charset=utf-8", OCTET, "download"),
    ("text/css", "text/css", "download"),
    ("text/csv", "text/csv", "download"),
    ("application/json", "application/json", "download"),
    ("multipart/related", "multipart/related", "download"),
    ("message/rfc822", "message/rfc822", "download"),
    (DOCX, DOCX, "download"),
    ("application/zip", "application/zip", "download"),
    ("application/x-msdownload", "application/x-msdownload", "download"),
    ("application/x-something-new", "application/x-something-new", "download"),
    (OCTET, OCTET, "download"),
    # An XML type is a document to a browser whatever it is filed under.
    ("audio/example+xml", "audio/example+xml", "download"),
    ("video/example+xml", "video/example+xml", "download"),
    # Not exactly one media type: says nothing, so it is a file of no
    # particular kind.
    ("", OCTET, "download"),
    ((), OCTET, "download"),
    ("text/html, image/png", OCTET, "download"),
    ("image/png, text/html", OCTET, "download"),
    ("image/png,image/jpeg", OCTET, "download"),
    (("image/png", "text/html"), OCTET, "download"),
    (("image/png", "image/png"), OCTET, "download"),
    ("image/png\ttext/html", OCTET, "download"),
    ("image/png;\tcharset=utf-8", OCTET, "download"),
    ("image/png text/html", OCTET, "download"),
    ("image/png\x0b", OCTET, "download"),
    ("image/png\x00", OCTET, "download"),
    ("image/png\xa0", OCTET, "download"),
    ("text/html\xe9", OCTET, "download"),
    ("image", OCTET, "download"),
    ("image/", OCTET, "download"),
    ("/png", OCTET, "download"),
    ("image/png/extra", OCTET, "download"),
    ("*/*", OCTET, "download"),
    ("image/*", OCTET, "download"),
    ('"image/png"', OCTET, "download"),
    ("image/png; charset", OCTET, "download"),
    ("image/png; charset=", OCTET, "download"),
    ("image/png; charset = utf-8", OCTET, "download"),
    ('image/png; codecs="unterminated', OCTET, "download"),
    ("image/png; codecs=a b", OCTET, "download"),
    ("image/" + "p" * 128, OCTET, "download"),
]


def test_media_proxy_serves_by_stated_type(base, wg):
    """A file from a contact is shown in place or handed over as a download.

    The gateway that stored a blob answers with the content type its sender
    declared; the proxy relays the bytes on the dashboard's own origin. So
    the stated type is read strictly and only decides how the file is served:
    the inline-safe images, audio, video, PDF and plain text in place, as the
    chat page shows them; everything else as a download that a browser saves
    and does not render. The type sent is written from what was read, with
    the parameters a browser decodes by, and nothing is left to sniffing."""
    wrong = []
    for n, (stated, want_type, want_how) in enumerate(MEDIA_RULE):
        values = stated if isinstance(stated, tuple) else (stated,)
        status, headers, data = _media_get(base, _stated_blob(n, *values))
        got_type, got_how = _served_as(headers)
        row = (f"{stated!r}: {got_type!r}, {got_how}"
               f" (expected {want_type!r}, {want_how})")
        if (status, data) != (200, b"JPEGBYTES"):
            wrong.append(f"{stated!r}: answered {status} with {data[:40]!r}")
        elif (got_type, got_how) != (want_type, want_how):
            wrong.append(row)
        elif headers.get_all("X-Content-Type-Options") != ["nosniff"]:
            wrong.append(f"{stated!r}: sniffing is not forbidden")
        elif headers.get_all("Cache-Control") != ["private, max-age=86400"]:
            wrong.append(f"{stated!r}: Cache-Control {headers.get_all('Cache-Control')}")
    assert not wrong, "served otherwise than the rule says:\n  " + "\n  ".join(wrong)

    # A miss is relayed as the gateway answered it, under the same rule: no
    # sniffing, and nothing of it rendered or cached.
    status, headers, data = _media_get(base, MID_NONE)
    assert status == 404 and json.loads(data) == {"error": "not found"}, (status, data)
    assert headers.get_all("X-Content-Type-Options") == ["nosniff"], headers.items()
    assert _served_as(headers) == ("application/json", "download"), headers.items()
    assert headers.get("Cache-Control") is None
    # So is any other answer of a gateway, here its refusal of a bad token.
    registry = wg._CHANNEL_GATEWAYS["127.0.0.1"]
    wg._CHANNEL_GATEWAYS["127.0.0.1"] = dict(registry, token="not-the-token")
    try:
        status, headers, _ = _media_get(base, MID_ATT)
    finally:
        wg._CHANNEL_GATEWAYS["127.0.0.1"] = registry
    assert status == 401, status
    assert headers.get_all("X-Content-Type-Options") == ["nosniff"], headers.items()
    assert _served_as(headers) == ("application/json", "download"), headers.items()

    # What cannot cross a header line at all is read the same way: a line
    # break, a value that is no text, one of absurd length.
    for stated in (["image/png\r\nX-Other: 1"], ["image/png\n"], ["text/html\r"],
                   [None], [b"image/png"], None, [],
                   ['video/mp4; codecs="' + "a" * 2000 + '"']):
        assert wg._chat_media_headers(stated) == {
            "Content-Type": OCTET, "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "attachment",
            "Content-Security-Policy": DOWNLOAD_CSP}, stated
    print("PASS test_media_proxy_serves_by_stated_type")


def test_media_is_asked_for_not_guessed(base, wg, sib_port):
    """Two inbox accounts on a channel: unsendable chats stay readable.

    A legacy record names the blob, never the account that stored it. With
    two inbox accounts the send resolver rightly refuses — it cannot tell
    whose chat this is — but serving a picture needs no identity, only a
    gateway that has it. So the proxy asks the named gateway and, on its
    404, the channel's others in turn: the reader never reads another
    service's store and never guesses; each gateway states what it holds."""
    sib_slug = "signal-gateway-personal"
    wg._CHANNEL_GATEWAYS[sib_slug] = {"base_url": f"http://127.0.0.1:{sib_port}",
                                      "token": "sib-secret",
                                      "label": "Signal (personal)"}
    wg._gw_identity.clear()

    def media(slug, mid):
        req = urllib.request.Request(base + f"/chats/media/{slug}/{mid}")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type"), \
                    resp.read(), resp.headers.get("Cache-Control")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers.get("Content-Type"), exc.read(), \
                exc.headers.get("Cache-Control")

    def asked(log, mid):
        return [r for r in log if r[1] == f"/media/{mid}"]

    try:
        # The legacy chat is now unsendable ...
        STATE["sent"].clear()
        status, body = _http(base, "POST", "/chats/" + _quote(CHAT1) + "/send",
                             {"text": "whose account?"})
        assert status == 409 and "cannot tell which account" in body["error"], body
        assert STATE["sent"] == []
        # ... and still lists its messages, media routed to a gateway to ask.
        status, body = _http(base, "GET", "/chats/" + _quote(CHAT1) + "/messages")
        assert status == 200, body
        m_att = next(m for m in body["messages"] if m["id"] == "903")
        atts = {a["id"]: a for a in m_att["attachments"]}
        assert atts[MID_ATT]["url"] == f"/chats/media/127.0.0.1/{MID_ATT}"
        assert atts[MID_ATT3]["url"] == f"/chats/media/127.0.0.1/{MID_ATT3}"

        # Named gateway lacks it → the sibling is asked → served, with its
        # own token and its own content type. Order: the named one first.
        STATE["gw_requests"].clear(); STATE["sib_requests"].clear()
        status, ctype, data, cache = media("127.0.0.1", MID_SIB)
        assert (status, ctype, data) == (200, "audio/ogg", b"OGGBYTES"), (status, ctype)
        assert cache and "max-age" in cache
        assert asked(STATE["gw_requests"], MID_SIB) and asked(STATE["sib_requests"], MID_SIB)
        assert asked(STATE["sib_requests"], MID_SIB)[0][2] == "Bearer sib-secret"
        # What the sibling holds goes out under the same rule as the rest,
        # by the type the sibling stated: a voice note, in place.
        _, headers, _ = _media_get(base, MID_SIB)
        assert _served_as(headers) == ("audio/ogg", "in place"), headers.items()
        assert headers.get_all("X-Content-Type-Options") == ["nosniff"], headers.items()
        # And the other way round.
        STATE["gw_requests"].clear(); STATE["sib_requests"].clear()
        status, ctype, data, _ = media(sib_slug, MID_ATT)
        assert (status, ctype, data) == (200, "image/jpeg", b"JPEGBYTES"), (status, ctype)
        assert asked(STATE["sib_requests"], MID_ATT) and asked(STATE["gw_requests"], MID_ATT)
        # A blob nobody holds: both asked, an honest 404, and no day-long
        # cache on a miss.
        STATE["gw_requests"].clear(); STATE["sib_requests"].clear()
        status, _, _, cache = media("127.0.0.1", MID_NONE)
        assert status == 404 and not cache, (status, cache)
        assert asked(STATE["gw_requests"], MID_NONE) and asked(STATE["sib_requests"], MID_NONE)
        status, headers, _ = _media_get(base, MID_NONE)
        assert status == 404, status
        assert headers.get_all("X-Content-Type-Options") == ["nosniff"], headers.items()

        # A control-mode sibling is never asked: ledger media is inbox-only,
        # and a prompt channel is not a place to look for the user's pictures.
        STATE["sib_mode"] = "control"
        wg._gw_identity.clear()
        STATE["gw_requests"].clear(); STATE["sib_requests"].clear()
        status, _, _, _ = media("127.0.0.1", MID_SIB)
        assert status == 404
        assert asked(STATE["gw_requests"], MID_SIB) and not asked(STATE["sib_requests"], MID_SIB)
        assert media(sib_slug, MID_ATT)[0] == 404, "named control gateway refused outright"
        assert not asked(STATE["sib_requests"], MID_ATT)
        # The proxy's own refusals forbid sniffing like a relayed answer: the
        # control-mode gateway refused, and a gateway nobody knows.
        status, headers, _ = _media_get(base, MID_ATT, slug=sib_slug)
        assert status == 404, status
        assert headers.get_all("X-Content-Type-Options") == ["nosniff"], headers.items()
        status, headers, _ = _media_get(base, MID_ATT, slug="no-such-gateway")
        assert status == 404, status
        assert headers.get_all("X-Content-Type-Options") == ["nosniff"], headers.items()

        # The sibling being down is not a 404: the named gateway's answer
        # stands, and only when nobody could answer at all is it a 502.
        STATE["sib_mode"] = "inbox"
        wg._gw_identity.clear()
        wg._CHANNEL_GATEWAYS[sib_slug]["base_url"] = "http://127.0.0.1:1"
        assert media("127.0.0.1", MID_ATT)[0] == 200
        assert media("127.0.0.1", MID_SIB)[0] == 404
        wg._CHANNEL_GATEWAYS["127.0.0.1"] = dict(wg._CHANNEL_GATEWAYS["127.0.0.1"],
                                                base_url="http://127.0.0.1:1")
        assert media("127.0.0.1", MID_ATT)[0] == 502
        # The proxy's own answer when nobody could be asked forbids sniffing too.
        status, headers, _ = _media_get(base, MID_ATT)
        assert status == 502, status
        assert headers.get_all("X-Content-Type-Options") == ["nosniff"], headers.items()
    finally:
        wg._CHANNEL_GATEWAYS["127.0.0.1"] = dict(wg._CHANNEL_GATEWAYS["127.0.0.1"],
                                                base_url=f"http://127.0.0.1:{STATE['gw_port']}")
        wg._CHANNEL_GATEWAYS.pop(sib_slug, None)
        STATE["sib_mode"] = "inbox"
        wg._gw_identity.clear()
    print("PASS test_media_is_asked_for_not_guessed")


def test_archive_and_mute(base, wg):
    """The two shelf flags, and what an arrival does to each.

    A chat behaves like a dashboard conversation: archiving is "out of my way
    until it speaks again", so the next inbound message brings it back. Muting
    is the stronger wish — "out of my way, and do not let it speak" — so it
    archives in the same breath and the chat stays gone however busy it gets.
    Un-muting deliberately leaves it archived: quiet was the ask, not
    attention, and the next message is what returns it.

    On a chat of its own: this test posts arrivals, which reorder the list, and
    the rail test asserts what sorts first."""
    cid = "telegram:900900"
    rail = "/internal/chats/inbound"
    event = {"direction": "in", "channel": "telegram", "chat": "900900",
             "sender": "900900", "sender_name": "Neighbourhood association",
             "group": True, "message_id": "h1", "text": "Summer party on the 30th.",
             "gateway": "127.0.0.1", "gate": {"forward": True, "reason": "open"}}
    _http(base, "POST", rail, event)
    flags_path = "/chats/" + _quote(cid) + "/flags"

    status, body = _http(base, "GET", "/chats")
    c = next(c for c in body["chats"] if c["id"] == cid)
    assert not c.get("archived"), "a new chat starts visible"

    # Archive alone: the chat leaves the list, and stays a place that can speak.
    status, body = _http(base, "POST", flags_path, {"archived": True})
    assert status == 200 and body["archived"] is True and body["muted"] is False, body
    status, body = _http(base, "GET", "/chats")
    c = next(c for c in body["chats"] if c["id"] == cid)
    assert c["archived"] is True and c["muted"] is False, c

    # ... and an arrival undoes it. That is the whole point of archiving.
    _http(base, "POST", rail, dict(event, message_id="h2", text="one more thing"))
    status, body = _http(base, "GET", "/chats")
    c = next(c for c in body["chats"] if c["id"] == cid)
    assert c["archived"] is False, "archived alone is undone by an arrival"

    # Mute archives too — the user never has to ask for both.
    status, body = _http(base, "POST", flags_path, {"muted": True})
    assert status == 200 and body["muted"] is True and body["archived"] is True, body
    status, body = _http(base, "GET", "/chats")
    c = next(c for c in body["chats"] if c["id"] == cid)
    assert c["archived"] is True and c["muted"] is True, c

    # ... and it holds: a muted chat does not come back on a new message.
    _http(base, "POST", rail, dict(event, message_id="h3", text="and another"))
    status, body = _http(base, "GET", "/chats")
    c = next(c for c in body["chats"] if c["id"] == cid)
    assert c["archived"] is True, "a muted chat must not return on a new message"

    # Un-muting lets it speak again without pulling it back by itself: it is
    # still archived, and the next message is what returns it.
    status, body = _http(base, "POST", flags_path, {"muted": False})
    assert status == 200 and body["muted"] is False and body["archived"] is True, body
    _http(base, "POST", rail, dict(event, message_id="h4", text="still here"))
    status, body = _http(base, "GET", "/chats")
    c = next(c for c in body["chats"] if c["id"] == cid)
    assert c["archived"] is False, "un-muted, the next arrival restores the chat"

    # Restore clears both at once — the dashboard's Restore button, which a
    # muted chat needs because no arrival will ever return it.
    _http(base, "POST", flags_path, {"muted": True})
    status, body = _http(base, "POST", flags_path, {"archived": False, "muted": False})
    assert status == 200 and body["archived"] is False and body["muted"] is False, body
    status, body = _http(base, "GET", "/chats")
    c = next(c for c in body["chats"] if c["id"] == cid)
    assert c["archived"] is False and c["muted"] is False, c

    # Either flag alone is a legitimate body; neither of them is not.
    status, _ = _http(base, "POST", flags_path, {"muted": True})
    assert status == 200
    status, _ = _http(base, "POST", flags_path, {"muted": False})
    assert status == 200
    status, _ = _http(base, "POST", flags_path, {"archived": False})
    assert status == 200
    status, _ = _http(base, "POST", flags_path, {})
    assert status == 400, "a body with no flag is refused"
    status, _ = _http(base, "POST", flags_path, {"archived": "yes"})
    assert status == 400, "a non-boolean flag is refused"

    # The star: the user's mark, sorting the chat first in its list. It
    # rides through mute, an arrival and restore untouched, and is no
    # attention signal — starring an archived chat settles nothing anew.
    status, body = _http(base, "POST", flags_path, {"starred": True})
    assert status == 200 and body["starred"] is True, body
    status, body = _http(base, "POST", flags_path, {"muted": True})
    assert body["starred"] is True, "muting keeps the star"
    _http(base, "POST", flags_path, {"muted": False})
    _http(base, "POST", rail, dict(event, message_id="h5", text="starred and back"))
    status, body = _http(base, "POST", flags_path, {"archived": False, "muted": False})
    assert body["starred"] is True, "restoring keeps the star"
    status, body = _http(base, "GET", "/chats")
    c = next(c for c in body["chats"] if c["id"] == cid)
    assert c["starred"] is True, c
    status, body = _http(base, "POST", flags_path, {"starred": "yes"})
    assert status == 400, "a non-boolean star is refused"
    status, body = _http(base, "POST", flags_path, {"starred": False})
    assert status == 200 and body["starred"] is False, body
    print("PASS test_archive_and_mute")


def test_whose_turn(base, wg):
    """Issue #505: a read chat whose newest message is the user's waits on
    the other side (`waiting`, the Shelf) — a word beside `list_group`,
    which stays `read`; an expected answer that did not come by its date
    puts it back on the Desk (`no_answer`); an arrival clears what was
    expected; the user sets or clears the date with POST /chats/<id>/expect."""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    soon = (now + timedelta(days=2)).isoformat()
    past = (now - timedelta(hours=1)).isoformat()
    w = wg._chat_waiting
    assert w("read", True) and w("read", True, soon)
    assert not w("read", True, past), "no answer in time: the user's turn"
    assert not w("unread", True) and not w("read", False) and not w("archived", True)
    f = wg._chat_waiting_fields
    last = {"direction": "out", "ts": "2026-12-01T10:00:00Z"}
    assert f({"expect_by": soon}, "read", last) == \
        {"waiting": True, "waiting_since": "2026-12-01T10:00:00Z", "expect_by": soon, "kept": False, "no_answer": False}
    late = f({"expect_by": past}, "read", last)
    assert late["waiting"] is False and late["no_answer"] is True, late
    assert f({"expect_by": past}, "read", {"direction": "in"}) == \
        {"waiting": False, "waiting_since": None, "expect_by": None, "kept": False, "no_answer": False}

    rail = "/internal/chats/inbound"
    key = "+41790007777"
    cid = "signal:" + key
    event = {"direction": "in", "channel": "signal", "chat": key, "sender": key,
             "sender_name": "Someone", "message_id": "t1", "text": "hi",
             "gateway": "127.0.0.1", "gate": {"forward": True, "reason": "open"}}
    _http(base, "POST", rail, event)
    expect = "/chats/" + _quote(cid) + "/expect"
    for bad in ({"days": 0}, {"days": True}, {"days": 400}, {}):
        status, _ = _http(base, "POST", expect, bad)
        assert status == 400, (bad, status)
    status, body = _http(base, "POST", expect, {"days": 4})
    assert status == 200 and body["expect_by"], body
    due = datetime.fromisoformat(body["expect_by"].replace("Z", "+00:00"))
    assert timedelta(days=3, hours=23) < due - now < timedelta(days=4, hours=1), due
    assert wg._CHAT_STATE.get(cid)["expect_by"] == body["expect_by"]
    # Desk while it waits: kept there, the answer-by untouched; Shelf
    # ({kept: false}) waits again until that same date.
    flags = "/chats/" + _quote(cid) + "/flags"
    by = wg._CHAT_STATE.get(cid)["expect_by"]
    status, body = _http(base, "POST", flags, {"archived": False, "muted": False, "binned": False,
                                               "kept": True})
    assert status == 200 and body["kept"] is True, body
    doc = wg._CHAT_STATE.get(cid)
    assert doc["expect_by"] == by and doc["kept"], doc
    out_before = {"direction": "out", "ts": "2026-12-01T10:00:00Z"}
    fields = wg._chat_waiting_fields(doc, "read", out_before)
    assert fields["waiting"] is False and fields["kept"] is True and fields["no_answer"] is False, fields
    # A message of the user's sent after the keeping (any device): a new wait.
    later = {"direction": "out", "ts": "2099-01-01T10:00:00Z"}
    assert wg._chat_waiting_fields(doc, "read", later)["waiting"] is True
    # Shelf on a kept chat — {kept: false} or the plain archive — is the
    # Shelf a waiting chat lives on: not archived, waiting until the same date.
    for shelve in ({"kept": False}, {"archived": True}):
        status, body = _http(base, "POST", flags, shelve)
        assert status == 200 and body["kept"] is False and body["archived"] is False, (shelve, body)
        doc = wg._CHAT_STATE.get(cid)
        assert doc["expect_by"] == by, "the answer-by stays"
        assert wg._chat_waiting_fields(doc, "read", out_before)["waiting"] is True
        _http(base, "POST", flags, {"archived": False, "kept": True})
    status, body = _http(base, "POST", flags, {"muted": True})
    assert body["kept"] is False and body["muted"] is True, "muted: no longer kept"
    _http(base, "POST", flags, {"archived": False, "muted": False})
    status, body = _http(base, "POST", expect, {"days": None})
    assert status == 200 and body["expect_by"] is None, body
    _http(base, "POST", expect, {"days": 1})
    status, _ = _http(base, "POST", expect, {"days": 1}, headers={"Sec-Fetch-Site": "cross-site"})
    assert status == 403, "the user's act, same origin"
    _http(base, "POST", rail, dict(event, message_id="t2", text="answer"))
    assert wg._CHAT_STATE.get(cid)["expect_by"] is None, "an answer meets what was expected"
    assert wg._CHAT_STATE.get(cid)["kept"] is False, "an answer ends the keeping"
    wg._chats_cache_clear()
    _status, listing = _http(base, "GET", "/chats")
    assert isinstance(listing.get("waiting"), int), "the Shelf's share of the read chats"
    assert set(listing["counts"]) == {"unread", "read", "archived", "bin"}, listing["counts"]
    print("PASS test_whose_turn")


def test_threads_are_chats_with_ara(base, wg):
    """Issue #505, step 4b: a dashboard thread (kind chat) is a row of the
    Chats page — channel "ara", id "ara:<thread id>", linking to its page —
    with the same places; its row's flags, read and delete are the
    thread's own. Edit and companion threads are hidden; and only GET /chats
    lists them — triage and the attention list read the messengers alone."""
    status, opened = _http(base, "POST", "/internal/conversations",
                           {"title": "Cancel the gym", "message": "Shall I cancel it?"},
                           headers={"X-Conversation-Backend-Token": "agent-token"})
    assert status == 201, (status, opened)
    tid = opened["id"]
    edit = wg._new_conv("user", "web", "Edit", "user", "rename", kind="edit")["id"]
    _status, listing = _http(base, "GET", "/chats")
    row = next((c for c in listing["chats"] if c["id"] == "ara:" + tid), None)
    assert row is not None, [c["id"] for c in listing["chats"]]
    assert row["channel"] == "ara" and row["name"] == "Cancel the gym", row
    assert row["href"] == f"/conversations.html#conversation-{tid}", row
    assert row["list_group"] == "unread" and row["unread"] == 1, row
    assert not any(c["id"] == "ara:" + edit for c in listing["chats"]), "an edit thread is hidden"
    assert sum(listing["counts"].values()) == len(listing["chats"]), listing["counts"]
    assert not any(c["channel"] == "ara" for c in wg._chats_payload()["chats"]), \
        "triage and the attention list do not see them"
    # The mode filter: a thread's row is asked the home's admission rule like
    # a chat's, never assumed in focus. Under Focused on customers a thread
    # declared for customers passes, one declared for nothing (admin) not,
    # and the user's own thread while Ara's reply lies unread does.
    status, _ = _http(base, "POST", "/attention/mode", {"mode": "focused", "subject": "customers"})
    assert status == 200
    try:
        status, cust = _http(base, "POST", "/internal/conversations",
                             {"title": "Quote for Acme", "message": "They want it today.",
                              "attention": {"importance": 4, "sphere": "customers"}},
                             headers={"X-Conversation-Backend-Token": "agent-token"})
        assert status == 201, cust
        mine = wg._new_conv("user", "web", "A question", "user", "What time is it?")
        mine = wg._conv_set_flags(mine["id"], unread=True) or mine
        _status, listing = _http(base, "GET", "/chats")
        rows = {c["id"]: c for c in listing["chats"]}
        assert listing["focus"]["label"] == "Focused on customers", listing["focus"]
        assert rows["ara:" + cust["id"]]["in_focus"] is True, rows["ara:" + cust["id"]]
        assert rows["ara:" + tid]["in_focus"] is False, rows["ara:" + tid]
        assert rows["ara:" + mine["id"]]["in_focus"] is True, rows["ara:" + mine["id"]]
        _http(base, "POST", f"/chats/{_quote('ara:' + cust['id'])}/delete")
        _http(base, "POST", f"/chats/{_quote('ara:' + mine['id'])}/delete")
    finally:
        _http(base, "POST", "/attention/mode", {"mode": None})

    cid = _quote("ara:" + tid)
    status, body = _http(base, "POST", f"/chats/{cid}/read", {"seen": 0})
    assert status == 200 and body["unread"] == 0 and body["list_group"] == "read", body
    assert wg._load_conv(tid)["unread"] is False
    status, body = _http(base, "POST", f"/chats/{cid}/flags", {"archived": True})
    assert status == 200 and body["archived"] is True, body
    assert wg._load_conv(tid)["archived"] is True
    status, body = _http(base, "POST", f"/chats/{cid}/flags", {"binned": True})
    assert status == 200 and body["binned_at"], body
    _status, listing = _http(base, "GET", "/chats")
    row = next(c for c in listing["chats"] if c["id"] == "ara:" + tid)
    assert row["list_group"] == "bin" and row["shred_at"], row
    status, body = _http(base, "POST", f"/chats/{cid}/delete")
    assert status == 200 and body.get("deleted") is True, (status, body)
    assert wg._load_conv(tid) is None
    assert wg._ara_chat_rewrite("/chats/" + _quote("ara:" + "x" * 32) + "/flags") == \
        ("/chats/" + _quote("ara:" + "x" * 32) + "/flags", None), "not a thread id: not rewritten"
    assert wg._ara_chat_rewrite("/chats/" + _quote("ara:" + tid) + "/draft")[1] is None, \
        "only flags, read and delete are the thread's"
    print("PASS test_threads_are_chats_with_ara")


def test_the_bin(base, wg):
    """Issue #505: Bin is a flag, not an erase. A binned chat is listed in
    the Bin with when the Shredder takes it; an arrival brings a person's
    chat back and leaves anyone else's binned; the Shredder erases a chat
    past the grace period, with the same erase as the user's own."""
    rail = "/internal/chats/inbound"
    key = "+41790008888"
    cid = "signal:" + key
    event = {"direction": "in", "channel": "signal", "chat": key,
             "sender": key, "sender_name": "A person",
             "message_id": "b1", "text": "thanks!",
             "gateway": "127.0.0.1", "gate": {"forward": True, "reason": "open"}}
    _http(base, "POST", rail, event)
    flags = "/chats/" + _quote(cid) + "/flags"
    status, body = _http(base, "POST", flags, {"binned": True})
    assert status == 200 and body["archived"] is True and body["binned_at"], body
    wg._chats_cache_clear()
    _status, listing = _http(base, "GET", "/chats")
    row = next(c for c in listing["chats"] if c["id"] == cid)
    assert row["list_group"] == "bin" and row["binned_at"] and row["shred_at"], row
    assert listing["counts"]["bin"] >= 1, listing["counts"]
    # The chat page's place buttons (docs/dashboard.md, "Desk · Shelf · Bin on
    # every conversation"), as they send them: Shelf from the Bin, Desk from
    # the Bin (unmuted too), and Bin of a starred chat, which unstars it.
    status, body = _http(base, "POST", flags, {"archived": True, "binned": False})
    assert status == 200 and body["archived"] is True and not body["binned_at"], body
    _http(base, "POST", flags, {"muted": True})
    _http(base, "POST", flags, {"binned": True})
    status, body = _http(base, "POST", flags, {"binned": False, "archived": False, "muted": False})
    assert status == 200 and not body["archived"] and not body["muted"] and not body["binned_at"], body
    _http(base, "POST", flags, {"starred": True})
    status, body = _http(base, "POST", flags, {"binned": True})
    assert status == 200 and body["binned_at"] and body["starred"] is False, body
    # A person's new message brings it back out of the Bin.
    _http(base, "POST", rail, dict(event, message_id="b2", text="one more"))
    doc = wg._CHAT_STATE.get(cid)
    assert not doc.get("binned_at") and not doc.get("archived"), doc
    # A group nobody took part in stays binned.
    gkey = "group:adsbin"
    gid = "signal:" + gkey
    gevent = dict(event, chat=gkey, group=True, sender="+41790009999",
                  sender_name="Shop", message_id="g1", text="Sale!")
    _http(base, "POST", rail, gevent)
    _http(base, "POST", "/chats/" + _quote(gid) + "/flags", {"binned": True})
    wg._chats_cache_clear()
    PUSHES.clear()
    attention_before = wg._CHAT_STATE.get(gid).get("attention")
    status, body = _http(base, "POST", rail, dict(gevent, message_id="g2", text="Sale again!"))
    doc = wg._CHAT_STATE.get(gid)
    assert doc.get("binned_at"), "an advertiser writing again stays binned"
    # … and is as quiet as a muted chat: no push, no attention arrival.
    assert status == 200 and body["pushed"] is False and not PUSHES, (body, PUSHES)
    assert doc.get("attention") == attention_before, (attention_before, doc.get("attention"))
    # A VIP's message in it rings nothing either.
    _http(base, "POST", rail, dict(gevent, message_id="g3", text="From the boss",
                                   gate={"forward": True, "reason": "vip", "vip": True}))
    assert wg._CHAT_STATE.get(gid).get("binned_at") and not PUSHES, PUSHES
    # The Shredder: nothing before the grace period ends, the erase after.
    wg.CHAT_ERASE_TOKEN = "erase-cap"
    STATE["deleted"] = []
    assert wg._bin_shred_due() == [], "not due yet"
    later = datetime.now(timezone.utc) + timedelta(days=wg.CHAT_BIN_DAYS + 1)
    assert gid in wg._bin_shred_due(later), "past the grace period: erased"
    assert not wg._CHAT_STATE.exists(gid)
    print("PASS test_the_bin")


def test_delete_chat(base, wg):
    """Delete erases a chat from the system, and the peer can start over.

    The ledger is the gateways' to erase, so the web-gateway asks them (with
    their token) and drops only its own traces once one has: the chat state,
    the companion thread, the live overlay. A gateway that cannot erase
    leaves everything as it was — a half-deleted chat is worse than none.
    Afterwards the next message from the same peer is a new chat: no archive
    flag, no companion, nothing carried over."""
    key = "+41790007777"
    cid = "signal:" + key
    rail = "/internal/chats/inbound"
    event = {"direction": "in", "channel": "signal", "chat": key,
             "sender": key, "sender_name": "Old acquaintance",
             "message_id": "d1", "text": "Remember me?",
             "gateway": "127.0.0.1", "gate": {"forward": True, "reason": "open"}}
    _http(base, "POST", rail, event)
    status, body = _http(base, "POST", "/chats/" + _quote(cid) + "/companion")
    assert status in (200, 201), body
    conv_id = body["id"]
    assert (wg.CONVERSATIONS_DIR / f"{conv_id}.json").exists()
    _http(base, "POST", "/chats/" + _quote(cid) + "/flags", {"muted": True})
    delete_path = "/chats/" + _quote(cid) + "/delete"

    # Without the erase capability configured, nothing is attempted.
    wg.CHAT_ERASE_TOKEN = ""
    STATE["deleted"] = []
    status, body = _http(base, "POST", delete_path)
    assert status == 503 and "CHAT_ERASE_TOKEN" in body["error"], (status, body)
    assert STATE["deleted"] == [], "a gateway was asked without the capability"
    wg.CHAT_ERASE_TOKEN = "erase-cap"

    # A gateway that cannot erase the messages — failing outright, or
    # answering 200 but reporting a file it could not remove: nothing else is
    # touched, so the chat stays whole enough to retry.
    for mode in ("http", "partial"):
        STATE["gw_delete_fail"] = mode
        try:
            status, body = _http(base, "POST", delete_path)
        finally:
            STATE["gw_delete_fail"] = None
        assert status == 502, (mode, status, body)
        status, body = _http(base, "GET", "/chats")
        assert any(c["id"] == cid for c in body["chats"]), (mode, "the chat stays")
        assert (wg.CONVERSATIONS_DIR / f"{conv_id}.json").exists(), mode
        assert wg._CHAT_STATE.get(cid)["muted"] is True, mode

    STATE["deleted"] = []
    STATE["gw_requests"].clear()
    status, body = _http(base, "POST", delete_path)
    assert status == 200 and body.get("deleted") is True, body
    assert STATE["deleted"] == [{"chat": key, "account": ""}], STATE["deleted"]
    auth = [a for m, p, a in STATE["gw_requests"] if p == "/chats/delete"]
    assert auth and auth[0].startswith("Bearer "), "the gateway hop carries its token"
    assert STATE["erase_tokens"][-1] == "erase-cap", "and the erase capability"
    assert body.get("companion") is True, body

    status, body = _http(base, "GET", "/chats")
    assert not any(c["id"] == cid for c in body["chats"]), "a deleted chat is gone"
    assert cid not in wg._CHAT_STATE.all(), "its state document is gone"
    assert not (wg.CONVERSATIONS_DIR / f"{conv_id}.json").exists(), \
        "its companion thread is gone"
    status, body = _http(base, "GET", "/chats/" + _quote(cid) + "/messages")
    assert status == 200 and not [m for m in body["messages"]
                                  if m.get("text") == "Remember me?"], body

    # The store may still serve the erased rows for a moment; the tombstone
    # hides exactly those records, by the identities the gateway reported —
    # not by time, so nothing that arrives afterwards is caught by it.
    assert wg._chat_record_erased(cid, "urn:retinue:inbound:signal:erased1")
    assert wg._chat_record_erased(cid, message_id="d1")
    assert not wg._chat_record_erased(cid, "urn:retinue:inbound:signal:new", "d2")
    assert not wg._chat_record_erased("signal:+41790000000", message_id="d1")
    # A late rail event for an erased message does not bring it back, nor
    # recreate any state: it is accepted (the gateway must not forward it to
    # triage) and dropped.
    status, body = _http(base, "POST", rail, dict(event, handover=True))
    assert status == 200 and body.get("erased") and body.get("accepted"), body
    status, body = _http(base, "GET", "/chats")
    assert not any(c["id"] == cid for c in body["chats"]), "an erased message came back"
    assert cid not in wg._CHAT_STATE.all(), "a late event recreated the chat state"

    # A companion request left over from before the delete is refused, not
    # answered with a fresh thread for the erased chat.
    status, body = _http(base, "POST", "/chats/" + _quote(cid) + "/companion")
    assert status == 404, (status, body)
    assert cid not in wg._CHAT_STATE.all()

    # The same peer writing again — in the same second, even — is a new chat,
    # with nothing carried over.
    _http(base, "POST", rail, dict(event, message_id="d2", text="Hello again"))
    status, body = _http(base, "GET", "/chats")
    c = next(c for c in body["chats"] if c["id"] == cid)
    assert c["archived"] is False and c["muted"] is False, c
    assert c["companion"] is None, c
    assert c["last"]["text"] == "Hello again", c
    status, body = _http(base, "POST", "/chats/" + _quote(cid) + "/companion")
    assert status == 201, "the new chat may have a companion of its own"

    # A companion turn still running when the chat was deleted ends by
    # recording its session: that write is refused and its transcript erased,
    # so the deleted chat's Claude history cannot come back.
    sid = "0f0e0d0c-0b0a-4908-8706-050403020100"
    with tempfile.TemporaryDirectory() as cfg:
        transcript = Path(cfg) / "projects" / "-workspace" / f"{sid}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("{}")
        old_cfg = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = cfg
        try:
            wg._update_session_entry(wg.CONV_SESSION_KEY_PREFIX + conv_id,
                                     {"session_id": sid, "last_activity": 0})
        finally:
            if old_cfg is None:
                os.environ.pop("CLAUDE_CONFIG_DIR", None)
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old_cfg
        assert (wg.CONV_SESSION_KEY_PREFIX + conv_id) not in wg._load_state()
        assert not transcript.exists(), "the late turn's transcript is erased"

    status, _ = _http(base, "POST", "/chats/not-a-chat/delete")
    assert status == 404
    print("PASS test_delete_chat")


def test_mute_races_an_arrival(base, wg):
    """A Mute landing while a message arrives is never half-applied.

    The rail brings an archived chat back unless it is muted. Decided from a
    snapshot read a moment earlier, a Mute (which archives too) landing in
    between is read back stale: the arrival clears `archived` from what it saw
    while `muted` stays, and a chat the user just muted is in the active list
    again. The decision belongs under the state lock.

    The precondition is a chat archived but NOT muted, which is the ordinary
    soft state; the bad end state is archived=False with muted=True, which no
    ordering of the two requests can legitimately produce."""
    cid = "telegram:900901"
    rail = "/internal/chats/inbound"
    flags_path = "/chats/" + _quote(cid) + "/flags"
    event = {"direction": "in", "channel": "telegram", "chat": "900901",
             "sender": "900901", "sender_name": "Club", "group": True,
             "message_id": "r0", "text": "hello", "gateway": "127.0.0.1",
             "gate": {"forward": True, "reason": "open"}}
    _http(base, "POST", rail, event)

    for i in range(40):
        # Archived but unmuted: what the arrival would legitimately undo.
        _http(base, "POST", flags_path, {"archived": True, "muted": False})
        out = []
        def mute():
            out.append(_http(base, "POST", flags_path, {"muted": True}))
        def arrive():
            out.append(_http(base, "POST", rail, dict(event, message_id=f"r{i}")))
        threads = [threading.Thread(target=mute), threading.Thread(target=arrive)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        _, body = _http(base, "GET", "/chats")
        c = next(c for c in body["chats"] if c["id"] == cid)
        assert not (c["archived"] is False and c["muted"] is True), (
            f"round {i}: a mute was half-applied — archived cleared from a stale "
            f"read while muted stayed: {c}")
    print("PASS test_mute_races_an_arrival")


def test_store_down_serves_recent_list(base, wg):
    """A store that cannot answer a rebuild does not blank the phone: the last
    good skeleton is served while it is recent. Expiry (what every rail event,
    read and send does) keeps it as the fallback; the fallback then counts as
    fresh for one cache window, so the polls behind it do not each wait out a
    store timeout; a read made meanwhile still clears the badge; and only age
    beyond CHAT_LIST_STALE_SECONDS makes the failure a 502 again."""
    STATE["list_rows"] = [
        _lit_row(chat=STALE_PEER, channel="signal", ts=TS3, type=T_IN,
                 text="noch ungelesen", sender=STALE_PEER, atts=""),
    ]
    chat_id = "signal:" + STALE_PEER
    wg._chats_cache_clear()
    try:
        status, before = _http(base, "GET", "/chats")
        assert status == 200, before
        assert next(c for c in before["chats"] if c["id"] == chat_id)["unread"] == 3
        wg._chats_cache_invalidate()
        STATE["fail"] = True
        wg.CHAT_LIST_CACHE_SECONDS = 30.0
        status, body = _http(base, "GET", "/chats")
        assert status == 200, body
        assert [c["id"] for c in body["chats"]] == [c["id"] for c in before["chats"]]
        assert next(c for c in body["chats"] if c["id"] == chat_id)["unread"] == 3
        # The polls behind it reuse the fallback: nothing reaches the store.
        seen = len(STATE["queries"])
        status, body = _http(base, "GET", "/chats")
        assert status == 200 and len(STATE["queries"]) == seen
        # A read while the store is down still clears the badge.
        status, _ = _http(base, "POST", "/chats/" + _quote(chat_id) + "/read",
                          {"ts": TS3})
        assert status == 200
        status, body = _http(base, "GET", "/chats")
        assert status == 200, body
        assert next(c for c in body["chats"] if c["id"] == chat_id)["unread"] == 0
        # Too old to be honest: the same failure is a 502 again.
        wg._chats_cache_invalidate()
        wg._chats_cache["built"] -= wg.CHAT_LIST_STALE_SECONDS + 1
        status, body = _http(base, "GET", "/chats")
        assert status == 502 and "life store" in body["error"]
    finally:
        STATE["fail"] = False
        STATE["list_rows"] = None
        wg.CHAT_LIST_CACHE_SECONDS = 0.0
        wg._chats_cache_clear()
    print("PASS test_store_down_serves_recent_list")


def test_write_during_rebuild_is_not_lost(base, wg):
    """A write that expires the cache while a rebuild is querying the store is
    not in that rebuild's result — so the result is published already expired
    (kept as the fallback, rebuilt on the next poll) rather than served as
    fresh for a whole window."""
    fetch = wg._fetch_chats_skeleton

    def fetch_and_race(deadline=None):
        skeleton = fetch(deadline)
        wg._chats_cache_invalidate()  # a rail event landing mid-flight
        return skeleton

    wg.CHAT_LIST_CACHE_SECONDS = 30.0
    wg._fetch_chats_skeleton = fetch_and_race
    try:
        wg._chats_cache_clear()
        wg._chats_skeleton_and_unread()
        assert wg._chats_cache["skeleton"] is not None
        assert wg._chats_cache["at"] == 0.0, "raced result published as fresh"
        wg._fetch_chats_skeleton = fetch
        wg._chats_skeleton_and_unread()
        assert wg._chats_cache["at"] > 0.0
    finally:
        wg._fetch_chats_skeleton = fetch
        wg.CHAT_LIST_CACHE_SECONDS = 0.0
        wg._chats_cache_clear()
    print("PASS test_write_during_rebuild_is_not_lost")


def test_empty_store_is_an_empty_list(base, wg):
    """No messages at all is an empty list, not an error: the heads query
    returns nothing and no records query is sent (an empty VALUES block is
    not a query)."""
    STATE["list_rows"] = []
    wg._chats_cache_clear()
    try:
        seen = len(STATE["queries"])
        status, body = _http(base, "GET", "/chats")
        assert status == 200, body
        assert not any("VALUES ?m {" in q for q in STATE["queries"][seen:])
        # Every chat left comes from the overlay, none from the store.
        assert all(c["last"]["ts"] for c in body["chats"])
    finally:
        STATE["list_rows"] = None
        wg._chats_cache_clear()
    print("PASS test_empty_store_is_an_empty_list")


def test_rebuild_deadline_bounds_a_stalling_store(base, wg):
    """One rebuild works to a total deadline across its round trips: once it
    has passed, no further store call is made and the fallback is served.
    (The store here is fine — the budget is set to zero, so the very first
    call is already over the deadline.)"""
    status, before = _http(base, "GET", "/chats")
    assert status == 200, before
    wg._chats_cache_invalidate()
    wg.CHAT_LIST_REBUILD_TIMEOUT = 0.0
    try:
        seen = len(STATE["queries"])
        status, body = _http(base, "GET", "/chats")
        assert status == 200, body
        assert len(STATE["queries"]) == seen, "deadline passed but the store was queried"
        assert [c["id"] for c in body["chats"]] == [c["id"] for c in before["chats"]]
    finally:
        wg.CHAT_LIST_REBUILD_TIMEOUT = 20.0
        wg._chats_cache_clear()
    print("PASS test_rebuild_deadline_bounds_a_stalling_store")


def test_store_down_is_502(base, wg):
    """With nothing cached to fall back on, a store failure is an honest 502 —
    and the requests that follow within CHAT_LIST_FAILURE_BACKOFF share that
    verdict without asking the store again; past it, the store is retried."""
    wg._chats_cache_clear()
    STATE["fail"] = True
    try:
        status, body = _http(base, "GET", "/chats")
        assert status == 502 and "life store" in body["error"]
        seen = len(STATE["queries"])
        status, body = _http(base, "GET", "/chats")
        assert status == 502 and "not retried" in body["detail"], body
        assert len(STATE["queries"]) == seen, "store asked again inside the backoff"
        wg._chats_cache["failed_at"] -= wg.CHAT_LIST_FAILURE_BACKOFF + 1
        status, body = _http(base, "GET", "/chats")
        assert status == 502 and len(STATE["queries"]) > seen, body
        status, body = _http(base, "GET", "/chats/" + _quote(CHAT1) + "/messages")
        assert status == 502
    finally:
        STATE["fail"] = False
        wg._chats_cache_clear()
    print("PASS test_store_down_is_502")


def test_accounts_do_not_merge(base, wg):
    """Two accounts of one channel writing to the SAME peer are two chats.

    The defect this closes: a chat key identifies a peer only within an
    account, and one channel's message volume is shared by every account on it,
    so grouping by the key alone put a second account's messages into the first
    account's conversation — timeline, unread badge and all.
    """
    STATE["list_rows"] = [
        # One peer (MARA), two accounts, plus the same peer's unattributed
        # history from before kb:account existed. Three chats, not one.
        _lit_row(chat=MERGE_PEER, account=ACCT_A, channel="signal", ts=TS3,
                 type=T_IN, text="von A", sender=MERGE_PEER, atts=""),
        _lit_row(chat=MERGE_PEER, account=ACCT_B, channel="signal", ts=TS2,
                 type=T_OUT, text="von B", author="agent", atts=""),
        _lit_row(chat=MERGE_PEER, account="", channel="signal", ts=TS1,
                 type=T_IN, text="ohne Konto", sender=MERGE_PEER, atts=""),
    ]
    try:
        wg._chats_cache_invalidate()
        _, body = _http(base, "GET", "/chats")
        rows = {c["id"]: c for c in body["chats"]}
        id_a = wg.chat_state_mod.make_chat_id("signal", MERGE_PEER, ACCT_A)
        id_b = wg.chat_state_mod.make_chat_id("signal", MERGE_PEER, ACCT_B)
        id_legacy = "signal:" + MERGE_PEER
        assert set(rows) >= {id_a, id_b, id_legacy}, sorted(rows)
        # Each shows only its own account's last message …
        assert rows[id_a]["last"]["text"] == "von A"
        assert rows[id_b]["last"]["text"] == "von B"
        assert rows[id_legacy]["last"]["text"] == "ohne Konto"
        # … carries the account so the UI can tell same-named rows apart …
        assert rows[id_a]["account"] == ACCT_A
        assert rows[id_b]["account"] == ACCT_B
        assert rows[id_legacy]["account"] is None
        # … and counts unread apart: the canned store gives A two and B one,
        # so a merged count would show three on either row.
        assert rows[id_a]["unread"] == 2, rows[id_a]["unread"]
        assert rows[id_b]["unread"] == 1, rows[id_b]["unread"]

        # The messages query asks for one account's records, never the key's.
        # Serving a page also refreshes the chat summary, so pick the messages
        # query by its own shape rather than taking whatever ran last.
        def _last_messages_query():
            return [q for q in STATE["queries"] if "ORDER BY DESC(?ts)" in q][-1]

        _http(base, "GET", "/chats/" + _quote(id_a) + "/messages")
        q = _last_messages_query()
        assert f'"{ACCT_A}"' in q and f'k:chat "{MERGE_PEER}"' in q, q
        # An unattributed chat asks for exactly the records carrying no
        # account — the empty literal — not for every record of that key.
        _http(base, "GET", "/chats/" + _quote(id_legacy) + "/messages")
        q = _last_messages_query()
        assert 'COALESCE(?acc0, "") = ""' in q, q

        # Sending goes out as the chat's own account. A's is the mock gateway's;
        # B's is not in the registry, so it is refused rather than sent as A.
        doc_a = wg._CHAT_STATE.get(id_a)
        assert wg._chat_gateway(doc_a, "signal", ACCT_A)[0] == "127.0.0.1"
        slug, gw_, err = wg._chat_gateway(wg._CHAT_STATE.get(id_b), "signal", ACCT_B)
        assert gw_ is None and slug is None and ACCT_B in err, err
    finally:
        STATE["list_rows"] = None
        wg._chats_cache_invalidate()
    print("PASS test_accounts_do_not_merge")


def test_full_text_search(base, wg):
    """GET /chats/search: per word, the chats whose messages hold it — a
    thread's later messages and attachment names, not only its title and
    last message, and the store's messenger and mail chats (text, subject,
    attachment file name, asked one word at a time). A word the store could
    not be asked about still carries the threads, with `partial` set."""
    conv = wg._new_conv("user", "web", "Text to speech in the browser", "user", "read the book aloud")
    tid = conv["id"]
    conv = wg._load_conv(tid)
    conv["messages"].append({"role": "assistant", "text": "Chapter one is ready as MP3.",
                             "ts": "2026-12-28T10:00:00Z", "id": "m-late"})
    conv["messages"].append({"role": "assistant", "text": "Here it is.", "ts": "2026-12-28T10:01:00Z",
                             "id": "m-att", "attachments": [{"id": "a1", "filename": "Chapter-02.mp3"}]})
    conv["messages"].append({"role": "user", "text": "Thanks, the epub was long.",
                             "ts": "2026-12-28T10:02:00Z", "id": "m-last"})
    (wg.CONVERSATIONS_DIR / f"{tid}.json").write_text(json.dumps(conv))
    asked = []

    def fake(query, timeout=None):
        asked.append(query)
        if '"mp3"' in query:
            return [{"chat": {"value": "+41790000000"}, "channel": {"value": "signal"},
                     "account": {"value": "+41780000000"}},
                    {"chat": {"value": "root@mail.example"}, "channel": {"value": "email"},
                     "account": {"value": ""}}]
        return []

    real = wg._sparql_bindings
    wg._sparql_bindings = fake
    try:
        status, body = _http(base, "GET", "/chats/search?q=" + urllib.parse.quote("MP3 chapter x"))
        assert status == 200, (status, body)
        assert body["words"] == ["mp3", "chapter"], "lower-cased, one-letter words dropped"
        assert body["partial"] is False, body
        mp3 = set(body["hits"]["mp3"])
        assert "ara:" + tid in mp3, "a later message and an attachment name are searched"
        assert wg.chat_state_mod.make_chat_id("signal", "+41790000000", "+41780000000") in mp3, mp3
        assert "email:root@mail.example" in mp3, mp3
        assert body["hits"]["chapter"] == ["ara:" + tid], body
        assert len(asked) == 2 and all("CONTAINS(LCASE" in q for q in asked), asked
        assert all("SELECT DISTINCT ?chat ?account ?channel" in q for q in asked), \
            "one row per chat, not per message"
        # A deleted chat's records not reindexed away yet match nothing: its
        # matching records are asked for (only for a tombstoned chat) and
        # passed to the erased check as the subject.
        erased_id = wg.chat_state_mod.make_chat_id("signal", "+41790000000", "+41780000000")
        real_erased, real_stoned = wg._chat_record_erased, wg._chat_tombstoned
        wg._chat_tombstoned = lambda cid: cid == erased_id
        wg._chat_record_erased = lambda cid, subject=None, message_id=None: (
            cid == erased_id and subject == "urn:msg:old")
        chat_row = {"chat": {"value": "+41790000000"}, "channel": {"value": "signal"},
                    "account": {"value": "+41780000000"}}
        records = []

        def store(msgs):
            def answer(query, timeout=None):
                if "SELECT DISTINCT ?m " in query:
                    records.append(query)
                    return [{"m": {"value": m}} for m in msgs]
                return [chat_row]
            return answer
        try:
            wg._sparql_bindings = store(["urn:msg:old"])
            assert wg._chat_search_store("mp3") == set(), "the erased record is passed as the subject"
            assert records and '"+41780000000"' in records[-1], "asked for that chat and account"
            wg._sparql_bindings = store(["urn:msg:old", "urn:msg:new"])
            assert wg._chat_search_store("mp3") == {erased_id}, "a message since still matches"
            wg._chat_tombstoned = lambda cid: False
            records.clear()
            assert wg._chat_search_store("mp3") == {erased_id}
            assert not records, "no tombstone: no per-message query"
        finally:
            wg._chat_record_erased, wg._chat_tombstoned = real_erased, real_stoned
            wg._sparql_bindings = fake
        assert any("k:fileName" in q and "k:subject" in q for q in asked), "subjects and file names too"
        # A quote in a word cannot break out of the literal.
        _http(base, "GET", "/chats/search?q=" + urllib.parse.quote('a"b'))
        assert '"a\\"b"' in asked[-1], asked[-1]

        down_calls = []

        def down(query, timeout=None):
            down_calls.append(timeout)
            raise OSError("store down")
        wg._sparql_bindings = down
        status, body = _http(base, "GET", "/chats/search?q=" + urllib.parse.quote("mp3 chapter epub"))
        assert status == 200 and body["partial"] is True, body
        assert body["hits"]["mp3"] == ["ara:" + tid], "the threads still answer"
        assert body["hits"]["epub"] == ["ara:" + tid], "every word still gets the threads"
        assert len(down_calls) == 1, "the first failure ends the store's part, not one timeout per word"
        assert down_calls[0] is not None and down_calls[0] <= wg.QLEVER_TIMEOUT, down_calls
        # The haystack cache: a thread is read again only once its file changed.
        loads = []
        real_load = wg._load_conv
        wg._load_conv = lambda cid: (loads.append(cid), real_load(cid))[1]
        try:
            wg._chat_search_threads(["mp3"])
            assert tid not in loads, "unchanged since the last search: not read again"
            conv = real_load(tid)
            conv["messages"].append({"role": "user", "text": "Now as podcast feed xyzzy.",
                                     "ts": "2026-12-28T11:00:00Z", "id": "m-new"})
            (wg.CONVERSATIONS_DIR / f"{tid}.json").write_text(json.dumps(conv))
            assert wg._chat_search_threads(["xyzzy"])["xyzzy"] == {"ara:" + tid}, "a new message is found"
            assert tid in loads, "a changed file is read again"
        finally:
            wg._load_conv = real_load
        status, body = _http(base, "GET", "/chats/search?q=")
        assert body == {"words": [], "hits": {}, "partial": False}, body
        # A newer search supersedes one in flight: it stops asking the store.
        seen = []

        def slow(query, timeout=None):
            seen.append(query)
            if len(seen) == 1:
                wg._chat_search_gen += 1  # a newer search arrived meanwhile
            return []
        wg._sparql_bindings = slow
        body = wg._chat_search_payload("one two three")
        assert len(seen) == 1 and body["partial"] is True, (len(seen), body)
        # Saving a thread drops its cached haystack, whatever the clock says.
        wg._sparql_bindings = lambda query, timeout=None: []
        wg._chat_search_threads(["mp3"])
        assert tid in wg._chat_search_hay
        wg._save_conv(wg._load_conv(tid))
        assert tid not in wg._chat_search_hay, "a save forgets the cached text"
        # One bad thread file does not cost the search.
        wg._sparql_bindings = lambda query, timeout=None: []
        bad = "f" * 32
        (wg.CONVERSATIONS_DIR / f"{bad}.json").write_bytes(b'{"kind": "chat", "messages": 5}')
        odd = "e" * 32
        (wg.CONVERSATIONS_DIR / f"{odd}.json").write_bytes(b"\xff\xfe not utf-8")
        status, body = _http(base, "GET", "/chats/search?q=mp3")
        assert status == 200 and "ara:" + tid in body["hits"]["mp3"], (status, body)
        (wg.CONVERSATIONS_DIR / f"{bad}.json").unlink()
        (wg.CONVERSATIONS_DIR / f"{odd}.json").unlink()
        # And anything else failing answers JSON, not a dropped connection.
        real_payload = wg._chat_search_payload
        wg._chat_search_payload = lambda q: 1 / 0
        try:
            status, body = _http(base, "GET", "/chats/search?q=mp3")
            assert status == 500 and body == {"error": "search failed"}, (status, body)
        finally:
            wg._chat_search_payload = real_payload
    finally:
        wg._sparql_bindings = real
    print("PASS test_full_text_search")


def main():
    sparql = _serve(_MockSparql)
    gw = _serve(_MockGateway)
    STATE["gw_port"] = gw.server_address[1]
    sib = _serve(_MockSibling)
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp), sparql.server_address[1],
                           gw.server_address[1])
        # Capture pushes instead of talking to a push service.
        wg.push_notify.enabled = lambda: True
        wg.push_notify.notify_async = lambda *a, **k: PUSHES.append((a, k))
        # A forwarded arrival runs a companion turn (see
        # test_arrival_starts_a_companion_turn); no test may spawn `claude`.
        wg.send_message = _stub_send_message
        server = ThreadingHTTPServer(("127.0.0.1", 0), wg.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        test_chat_list_contract(base, wg)
        # What the gateway stated about the blob rides on the shaped
        # attachment — type, size, and the intrinsic size sniffed at ingest.
        status, body = _http(base, "GET", "/chats/" + _quote(CHAT1) + "/messages")
        att = next(a for a in body["messages"][-1]["attachments"]
                   if a["id"] == MID_ATT)
        assert att.get("type") == "image/jpeg" and att.get("size") == 717
        assert att.get("width") == 320 and att.get("height") == 420
        test_chat_list_shows_media_preview(base, wg)
        test_chat_list_filter_facts(base, wg)
        test_contact_chats(base, wg)
        test_chat_messages_contract(base, wg)
        test_chat_messages_carry_lang(base, wg)
        test_lang_detection_is_serialised(base, wg)
        test_messages_before_paging(base, wg)
        test_read_watermark(base, wg)
        test_draft_guard(base, wg)
        test_draft_undo_endpoint(base, wg)
        test_rail_auth_and_notifications(base, wg)
        test_rail_references_that_are_no_media(base, wg)
        test_send_user_direct(base, wg)
        test_send_images(base, wg)
        test_send_under_verify_is_queued_then_approved(base, wg)

        test_unconfirmed_send_is_not_rendered_twice(base, wg)
        test_companion_endpoint(base, wg)

        test_control_gateway_refused(base, wg)
        test_rail_attributes_by_account(base, wg)
        test_accounts_do_not_merge(base, wg)
        test_media_proxy(base, wg)
        test_media_proxy_serves_by_stated_type(base, wg)
        test_media_is_asked_for_not_guessed(base, wg, sib.server_address[1])
        test_arrival_starts_a_companion_turn(base, wg)
        test_instructed_arrival(base, wg)
        test_archive_and_mute(base, wg)
        test_mute_races_an_arrival(base, wg)
        test_the_bin(base, wg)
        test_whose_turn(base, wg)
        test_threads_are_chats_with_ara(base, wg)
        test_full_text_search(base, wg)
        test_delete_chat(base, wg)
        test_store_down_serves_recent_list(base, wg)
        test_write_during_rebuild_is_not_lost(base, wg)
        test_empty_store_is_an_empty_list(base, wg)
        test_rebuild_deadline_bounds_a_stalling_store(base, wg)
        test_store_down_is_502(base, wg)
        server.shutdown()
    sparql.shutdown()
    gw.shutdown()
    sib.shutdown()
    print("all chat-api tests passed")


if __name__ == "__main__":
    main()
