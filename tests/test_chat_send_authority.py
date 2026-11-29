#!/usr/bin/env python3
"""Checks that no message reaches the wire without the user releasing it.

A message once went out under a `verify` policy that the user never pressed
send on. The guarantee is now structural and lives at the messenger gateways:
**no caller-supplied field skips an account's send policy.** `author == "user"`
used to be an unconditional bypass, on the reasoning that only the dashboard
sets it — but it is a JSON field any caller can write, and it describes who
composed a message rather than who authorised it. Under `verify` every send is
now queued, the dashboard's own press included; the press satisfies the policy
by releasing the queued send through the gateway's approve endpoint in the same
request, so it feels immediate without anything going around the mechanism.
That combination is covered in tests/test_signal_send_policy.py and, end to
end, in tests/test_chat_api.py.

What is covered here is the second, lesser layer: POST /chats/<id>/send and the
/sends approve action — and a chat's delete and its flags — refuse a request
that did not arrive through the reverse proxy, decided on the TCP peer address and failing closed on anything it cannot
classify, and one another site's page made the browser send through it
(Sec-Fetch-Site). This was once meant to be the guarantee and is not — the endpoint's
old justification ("it sits behind the edge auth") was simply false, since that
auth is a forward-auth Traefik consults and an in-container caller is never
asked for it. It is kept as defence in depth: it closes the obvious path and
makes an attempt visible in the log.

Neither layer is a boundary against a determined agent: the agents share a
container with the web-gateway and hold the gateways' tokens, so an agent can
make the approve call itself. That is a deliberate simulation of the button
press, not an accident, and no arrangement inside one container prevents it.
These tests pin behaviour, not a security guarantee.

    python3 tests/test_chat_send_authority.py
"""
import importlib.util
import ipaddress
import json
import os
import sys
import tempfile
import threading
import types
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"

CHAT = "signal:+41794456312"
GW_SEEN: list = []
# What the gateway was asked besides a send: (path, body).
GW_OTHER: list = []


class _MockGateway(BaseHTTPRequestHandler):
    """Just enough channel gateway: an inbox-mode identity and a /send that
    records what the web-gateway asked it to do."""

    def log_message(self, fmt, *args):
        pass

    def _json(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/health"):
            self._json(200, {"status": "ok", "mode": "inbox",
                             "account": "+41791112233", "configured": True})
            return
        self._json(404, {"error": "nope"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        if self.path.rstrip("/") != "/send":
            # As every messenger gateway answers a route it does not have —
            # the mailbox hooks among them (POST /chats/read after a reply):
            # a messenger has no mailbox, and says so.
            GW_OTHER.append((self.path, payload))
            self._json(404, {"error": "not found"})
            return
        GW_SEEN.append(payload)
        self._json(200, {"status": "sent", "message_id": "1", "ts": 1756000000.0})


def _serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _load_gateway(tmp: Path, gw_port: int):
    os.environ["SIGNAL_GATEWAY_BASE_URL"] = f"http://127.0.0.1:{gw_port}"
    os.environ["SIGNAL_GATEWAY_TOKEN"] = "gw-secret"
    for var in ("WHATSAPP_GATEWAY_BASE_URL", "TELEGRAM_GATEWAY_BASE_URL",
                "MESSENGER_GATEWAYS", "RETINUE_CONVERSATION_MODELS",
                "RETINUE_LITELLM_URL", "ANTHROPIC_BASE_URL",
                "ANTHROPIC_CUSTOM_HEADERS", "EDGE_PROXY_PEERS"):
        os.environ.pop(var, None)
    os.environ["QLEVER_LIFE_URL"] = "http://127.0.0.1:1"  # unused by these paths
    os.environ["CHAT_STATE_DIR"] = str(tmp / "chat-state")
    os.environ["CHAT_LIST_CACHE_SECONDS"] = "0"
    os.environ["CONVERSATIONS_DIR"] = str(tmp / "convs")
    os.environ["CONVERSATION_DIR"] = str(tmp / "convlog")
    os.environ["CHAMBERS_DIR"] = str(tmp / "chambers")
    os.environ["WEB_GATEWAY_STATE"] = str(tmp / "state.json")
    os.environ["PUSH_DIR"] = str(tmp / "push")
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
        "web_gateway_authority_under_test", SCRIPTS_DIR / "web-gateway.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _http(base, method, path, body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _quote(chat_id):
    import urllib.parse
    return urllib.parse.quote(chat_id, safe="")


def test_peer_classification(wg):
    """The discriminator itself, over every shape a peer address takes."""
    assert wg._EDGE_PEER_NETS == [], "harness expects the default rule"
    edge = wg._classify_request_origin("172.19.0.4", "172.19.0.9")
    assert edge == (True, ""), edge

    # An in-container caller reaches us on loopback…
    ok, why = wg._classify_request_origin("127.0.0.1", "127.0.0.1")
    assert ok is False and "loopback" in why, why
    ok, why = wg._classify_request_origin("::1", "::1")
    assert ok is False and "loopback" in why, why
    # …including through a dual-stack listener, where a v4 client shows up
    # v6-mapped and reports itself as neither loopback nor private unmapped.
    ok, why = wg._classify_request_origin("::ffff:127.0.0.1", "::ffff:127.0.0.1")
    assert ok is False and "loopback" in why, why

    # …or by dialling this container's own address, which is not loopback but
    # is the very address this socket is bound to.
    ok, why = wg._classify_request_origin("172.19.0.9", "172.19.0.9")
    assert ok is False and "own address" in why, why

    # Fail closed on anything unclassifiable — "cannot tell" is not "allowed".
    for bad in (None, "", "not-an-address", "localhost"):
        ok, why = wg._classify_request_origin(bad, "172.19.0.9")
        assert ok is False and "unclassifiable" in why, (bad, why)
    # A missing local address must not turn a real peer into a refusal.
    assert wg._classify_request_origin("172.19.0.4", None) == (True, "")
    print("PASS test_peer_classification")


def test_configured_peers_are_the_whole_rule(wg):
    """EDGE_PROXY_PEERS pins the proxy explicitly; nothing else is accepted."""
    nets = wg._parse_edge_peers("10.0.0.0/8, 172.19.0.4 , , bogus")
    assert nets == [ipaddress.ip_network("10.0.0.0/8"),
                    ipaddress.ip_network("172.19.0.4/32")], nets
    saved = wg._EDGE_PEER_NETS
    try:
        wg._EDGE_PEER_NETS = nets
        assert wg._classify_request_origin("10.1.2.3", "172.19.0.9")[0] is True
        ok, why = wg._classify_request_origin("172.19.0.5", "172.19.0.9")
        assert ok is False and "EDGE_PROXY_PEERS" in why, why
        # An allowlisted loopback is a deployment's explicit choice (host
        # networking), so it is honoured — and only then.
        wg._EDGE_PEER_NETS = wg._parse_edge_peers("127.0.0.1")
        assert wg._classify_request_origin("127.0.0.1", "127.0.0.1")[0] is True
    finally:
        wg._EDGE_PEER_NETS = saved
    print("PASS test_configured_peers_are_the_whole_rule")


def test_peer_host_names(wg):
    """A host name in EDGE_PROXY_PEERS (the shipped Traefik: `traefik`)."""
    assert wg._parse_edge_peer_hosts("traefik, 10.0.0.1, bad_name!, Edge.local") \
        == ["traefik", "edge.local"]
    assert wg._parse_edge_peers("traefik, 10.0.0.1") == [ipaddress.ip_network("10.0.0.1/32")]
    # A mistyped address is no host name: it stays an unusable entry.
    assert wg._parse_edge_peer_hosts("10.0.0.300, 172.30.2, 10.0.0.1/33, 1.2.3.4.") == []
    assert wg._parse_edge_peer_hosts("proxy-1, 9gag.example") == ["proxy-1", "9gag.example"]
    saved = (wg._EDGE_PEER_NETS, wg._EDGE_PEER_HOSTS, wg._edge_peer_host_addrs)
    table = {"traefik": {"172.19.0.4"}, "evil": {"127.0.0.1", "172.19.0.9"}}
    try:
        wg._EDGE_PEER_NETS = []
        wg._edge_peer_host_addrs = lambda h: frozenset(
            ipaddress.ip_address(a) for a in table.get(h, ()))
        wg._EDGE_PEER_HOSTS = ["traefik"]
        assert wg._classify_request_origin("172.19.0.4", "172.19.0.9") == (True, "")
        ok, why = wg._classify_request_origin("172.19.0.5", "172.19.0.9")
        assert ok is False and "EDGE_PROXY_PEERS" in why, why
        # A name mapped (say, through /etc/hosts) to loopback or to this
        # container's own address never lets an in-container caller pass.
        wg._EDGE_PEER_HOSTS = ["evil"]
        assert wg._classify_request_origin("127.0.0.1", "127.0.0.1")[0] is False
        assert wg._classify_request_origin("172.19.0.9", "172.19.0.9")[0] is False
        # A name that resolves to nothing accepts nothing.
        wg._EDGE_PEER_HOSTS = ["nowhere"]
        assert wg._classify_request_origin("172.19.0.4", "172.19.0.9")[0] is False
    finally:
        wg._EDGE_PEER_NETS, wg._EDGE_PEER_HOSTS, wg._edge_peer_host_addrs = saved
    print("PASS test_peer_host_names")


def test_a_mistyped_peer_list_fails_closed(wg):
    """A peer list that parses to nothing is a typo, not a decision.

    Both an unset value and a wholly unparseable one leave _EDGE_PEER_NETS
    empty, so without a separate flag the second would silently buy the
    permissive heuristic — the exact fallback a deployment that pinned its
    proxy was trying to replace, and it would do so quietly.
    """
    saved_nets, saved_bad = wg._EDGE_PEER_NETS, wg._EDGE_PEERS_INVALID
    saved_raw = wg.EDGE_PROXY_PEERS
    try:
        wg.EDGE_PROXY_PEERS = "not-an-address!, also_bad"
        wg._EDGE_PEER_NETS = wg._parse_edge_peers(wg.EDGE_PROXY_PEERS)
        assert wg._EDGE_PEER_NETS == [], wg._EDGE_PEER_NETS
        wg._EDGE_PEERS_INVALID = True
        # The peer an unset list would have accepted is now refused, and the
        # reason names the configuration rather than the caller.
        ok, why = wg._classify_request_origin("203.0.113.9", "172.19.0.9")
        assert ok is False, "a mistyped peer list still accepted a peer"
        assert "EDGE_PROXY_PEERS" in why and "no usable" in why, why
        # Nothing gets through, not even what the heuristic would have refused
        # anyway — the state is "cannot tell", and that never reads as allowed.
        assert wg._classify_request_origin("127.0.0.1", "127.0.0.1")[0] is False
        # Correcting it restores normal service without a restart of the logic.
        wg.EDGE_PROXY_PEERS = "10.0.0.0/8"
        wg._EDGE_PEER_NETS = wg._parse_edge_peers(wg.EDGE_PROXY_PEERS)
        wg._EDGE_PEERS_INVALID = False
        assert wg._classify_request_origin("10.1.2.3", "172.19.0.9")[0] is True
    finally:
        wg.EDGE_PROXY_PEERS = saved_raw
        wg._EDGE_PEER_NETS, wg._EDGE_PEERS_INVALID = saved_nets, saved_bad
    print("PASS test_a_mistyped_peer_list_fails_closed")


def test_send_from_inside_the_container_is_refused(base, wg):
    """The incident, end to end: an in-container caller asking for a send."""
    GW_SEEN.clear()
    status, body = _http(base, "POST", f"/chats/{_quote(CHAT)}/send",
                         {"text": "geht raus"})
    assert status == 403, (status, body)
    answer = json.loads(body)
    assert "reverse proxy" in answer["error"]
    assert "loopback" in answer["detail"], answer
    # Naming the legitimate route matters: this is read by an agent.
    assert "chat-draft.py" in answer["remedy"]
    assert GW_SEEN == [], "the gateway was asked to send anyway"
    print("PASS test_send_from_inside_the_container_is_refused")


def test_delete_from_inside_the_container_is_refused(base, wg):
    """Erasing a chat is the user's act too: an agent may archive or mute a
    chat through /flags, but a delete from inside the container is refused
    before any gateway is asked to erase anything."""
    GW_SEEN.clear()
    status, body = _http(base, "POST", f"/chats/{_quote(CHAT)}/delete")
    assert status == 403, (status, body)
    answer = json.loads(body)
    assert "reverse proxy" in answer["error"] and "loopback" in answer["detail"], answer
    assert GW_SEEN == [], "a gateway was asked to erase anyway"
    print("PASS test_delete_from_inside_the_container_is_refused")


def test_flags_from_inside_the_container_are_refused(base, wg):
    """A chat's archive, mute and star on POST /chats/<id>/flags are the
    user's own, like a send (decision AT): from inside the container the
    call is refused and changes nothing — an agent has the internal
    endpoint (scripts/chat-flags.py), whose rules decide who it is — and
    through the reverse proxy it is the user's, as it always was. A
    messenger chat's endpoint is the same handler as a mail thread's."""
    GW_SEEN.clear()
    for sent in ({"archived": True}, {"muted": True}, {"starred": True},
                 {"archived": False, "muted": False}):
        status, body = _http(base, "POST", f"/chats/{_quote(CHAT)}/flags", sent)
        assert status == 403, (sent, status, body)
        answer = json.loads(body)
        assert "reverse proxy" in answer["error"] and "loopback" in answer["detail"], answer
        assert "chat-flags.py" in answer["remedy"], answer
        doc = wg._CHAT_STATE.get(CHAT)
        assert not (doc.get("archived") or doc.get("muted") or doc.get("starred")), doc
    saved = wg._EDGE_PEER_NETS
    try:
        wg._EDGE_PEER_NETS = wg._parse_edge_peers("127.0.0.1")
        for starred in (True, False):
            status, body = _http(base, "POST", f"/chats/{_quote(CHAT)}/flags",
                                 {"starred": starred})
            assert status == 200 and json.loads(body)["starred"] is starred, (status, body)
    finally:
        wg._EDGE_PEER_NETS = saved
    assert GW_SEEN == [], GW_SEEN
    print("PASS test_flags_from_inside_the_container_are_refused")


def test_approving_a_pending_send_is_refused(base, wg):
    """Otherwise an agent queues its own send and approves it."""
    status, body = _http(base, "POST", "/sends/signal-gateway/deadbeef/approve")
    assert status == 403, (status, body)
    assert "user&#x27;s own decision" in body or "user's own decision" in body
    status, body = _http(base, "POST", "/sends/signal-gateway/deadbeef/reject")
    assert status == 403, (status, body)
    print("PASS test_approving_a_pending_send_is_refused")


def test_dashboard_send_still_works(base, wg):
    """The press that arrives through the proxy sends.

    Driven by allowlisting this harness's own peer, which is the same code
    path a deployment uses to pin its proxy. The mock account is `allow`, so
    the send completes on the first hop; the queue-and-approve path a stricter
    account takes is covered in tests/test_chat_api.py."""
    GW_SEEN.clear()
    saved = wg._EDGE_PEER_NETS
    try:
        wg._EDGE_PEER_NETS = wg._parse_edge_peers("127.0.0.1")
        status, body = _http(base, "POST", f"/chats/{_quote(CHAT)}/send",
                             {"text": "geht raus"})
        assert status == 200, (status, body)
        assert json.loads(body)["text"] == "geht raus"
    finally:
        wg._EDGE_PEER_NETS = saved
    assert len(GW_SEEN) == 1, GW_SEEN
    sent = GW_SEEN[0]
    # `author` is what it always meant — who composed the words — and the body
    # carries nothing that asks the gateway to skip its policy.
    assert sent["author"] == "user", sent
    assert "edge_verified" not in sent and "user_approved" not in sent, sent
    # A reply is passed on to the chat's gateway as "read" (the mailbox
    # hook, generic by contract). A messenger gateway has no such route:
    # its 404 is no error, the send stands, and it is not asked again for a
    # while.
    wg._mailbox_wait()
    assert GW_OTHER == [("/chats/read", {"chat": "+41794456312", "account": ""})], GW_OTHER
    assert not wg._mailbox_owed, "a gateway without a mailbox is owed nothing"
    print("PASS test_dashboard_send_still_works")


def test_another_sites_request_is_refused(base, wg):
    """A page on another site the user happens to visit can make the browser
    POST here through the proxy, with the user's ambient credentials (a
    text/plain form whose body is valid JSON needs no preflight). The peer is
    then the proxy's, so the edge gate alone would let it send, release or
    drop a pending send, or erase a chat in the user's name. Sec-Fetch-Site
    tells it apart from the dashboard's own page."""
    GW_SEEN.clear()
    saved = wg._EDGE_PEER_NETS
    try:
        wg._EDGE_PEER_NETS = wg._parse_edge_peers("127.0.0.1")
        for site in ("cross-site", " Same-Site "):
            cross = {"Sec-Fetch-Site": site}
            status, body = _http(base, "POST", f"/chats/{_quote(CHAT)}/send",
                                 {"text": "geht raus"}, cross)
            assert status == 403, (site, status, body)
            assert json.loads(body)["error"] == "cross-site request rejected", body
            for verb in ("approve", "reject"):
                status, body = _http(base, "POST",
                                     f"/sends/signal-gateway/deadbeef/{verb}",
                                     None, cross)
                assert status == 403, (site, verb, status, body)
            status, body = _http(base, "POST", f"/chats/{_quote(CHAT)}/delete",
                                 None, cross)
            assert status == 403, (site, status, body)
            # The read mark and the flags are the user's word about their
            # chat too — and, on a mail chat, reach the real mailbox — and
            # so is taking a failed send out of it.
            for path, sent in (("read", {}), ("flags", {"archived": True, "muted": True}),
                               ("pending/deadbeef/dismiss", {})):
                status, body = _http(base, "POST", f"/chats/{_quote(CHAT)}/{path}", sent, cross)
                assert status == 403, (site, path, status, body)
                assert json.loads(body)["error"] == "cross-site request rejected", body
            doc = wg._CHAT_STATE.get(CHAT)
            assert not doc.get("archived") and not doc.get("muted"), doc
        assert GW_SEEN == [], "a gateway was asked to act for another site"
        # The dashboard's own page still sends.
        status, body = _http(base, "POST", f"/chats/{_quote(CHAT)}/send",
                             {"text": "geht raus"}, {"Sec-Fetch-Site": "same-origin"})
        assert status == 200, (status, body)
        # Starting a conversation is the user's own act too.
        compose = {"channel": "email", "to": ["a@x.org"], "subject": "s", "text": "t"}
        status, body = _http(base, "POST", "/chats/compose", compose,
                             {"Sec-Fetch-Site": "cross-site"})
        assert status == 403 and json.loads(body)["error"] == "cross-site request rejected", body
    finally:
        wg._EDGE_PEER_NETS = saved
    # ... and, like a send, only through the reverse proxy.
    status, body = _http(base, "POST", "/chats/compose", compose)
    assert status == 403 and "reverse proxy" in json.loads(body)["error"], (status, body)
    assert len(GW_SEEN) == 1, GW_SEEN
    # The second reply's hook found the gateway known to have no mailbox.
    wg._mailbox_wait()
    assert len(GW_OTHER) == 1, GW_OTHER
    print("PASS test_another_sites_request_is_refused")


def main():
    gw = _serve(_MockGateway)
    with tempfile.TemporaryDirectory() as tmp:
        wg = _load_gateway(Path(tmp), gw.server_address[1])
        wg.push_notify.enabled = lambda: False
        test_peer_classification(wg)
        test_configured_peers_are_the_whole_rule(wg)
        test_a_mistyped_peer_list_fails_closed(wg)
        test_peer_host_names(wg)

        server = ThreadingHTTPServer(("127.0.0.1", 0), wg.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            test_send_from_inside_the_container_is_refused(base, wg)
            test_delete_from_inside_the_container_is_refused(base, wg)
            test_flags_from_inside_the_container_are_refused(base, wg)
            test_approving_a_pending_send_is_refused(base, wg)
            test_dashboard_send_still_works(base, wg)
            test_another_sites_request_is_refused(base, wg)
        finally:
            server.shutdown()
    gw.shutdown()
    print("all chat-send-authority tests passed")


if __name__ == "__main__":
    main()
