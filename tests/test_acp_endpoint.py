#!/usr/bin/env python3
"""Checks the web gateway's ACP endpoint: GET /acp, upgraded to a WebSocket,
puts an ACP client on the user's own machine in front of an agent started in
the container (docs/dashboard.md, "The ACP endpoint").

Three layers, each tested where it lives:

- **The wire** (scripts/acp_ws.py): the handshake key, frames of every length
  class in both directions, a fragmented message, ping answered, close.
- **The rules** (scripts/acp_endpoint.py, no sockets): the client's working
  directory, MCP servers and session options are replaced; its offer of files
  and terminals is withdrawn; only sessions made through the endpoint are
  listed, loaded, prompted or deleted; `logout` and other non-session methods
  never reach the agent; every session is put into the deployment's
  permission mode before the client hears of it.
- **The endpoint** (scripts/web-gateway.py), over a real socket with the
  client bridge as a subprocess and tests/fixtures/fake_acp_agent.py as the
  agent: a whole exchange including a permission question; off by default
  (404); 503 unless the reverse proxy is named; refused from inside the stack
  and from a page (403); 426 without the upgrade; 503 past the connection
  limit; the agent ends with the client.

    python3 tests/test_acp_endpoint.py
"""
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
FAKE_AGENT = [sys.executable, str(REPO_ROOT / "tests" / "fixtures" / "fake_acp_agent.py")]

sys.path.insert(0, str(SCRIPTS_DIR))
import acp_endpoint  # noqa: E402
import acp_ws  # noqa: E402


# ── the wire ─────────────────────────────────────────────────────────────────

def _pair():
    a, b = socket.socketpair()
    client = acp_ws.WebSocket(a.makefile("rb"), a.makefile("wb"), mask=True)
    server = acp_ws.WebSocket(b.makefile("rb"), b.makefile("wb"), mask=False)
    return client, server, a, b


def check_wire():
    # The example of RFC 6455, section 1.3.
    assert acp_ws.accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
    client, server, a, b = _pair()
    for size in (0, 1, 125, 126, 65535, 65536, 200000):
        text = "ä" * (size // 2) + "x" * (size % 2)
        threading.Thread(target=client.send_text, args=(text,), daemon=True).start()
        assert server.recv_text() == text, size
        threading.Thread(target=server.send_text, args=(text,), daemon=True).start()
        assert client.recv_text() == text, size
    # A message in three fragments, a ping in between: put together, answered.
    a.sendall(bytes([0x01, 0x82]) + b"\x00\x00\x00\x00" + b"ab")          # text, not final
    a.sendall(bytes([0x89, 0x80]) + b"\x00\x00\x00\x00")                  # ping
    a.sendall(bytes([0x00, 0x82]) + b"\x00\x00\x00\x00" + b"cd")          # continuation
    a.sendall(bytes([0x80, 0x82]) + b"\x00\x00\x00\x00" + b"ef")          # final
    assert server.recv_text() == "abcdef"
    assert a.recv(2) == bytes([0x8A, 0x00]), "the ping was answered with a pong"
    client.close()
    try:
        server.recv_text()
        raise AssertionError("a closed connection must raise")
    except acp_ws.Closed:
        pass
    assert server.closed
    a.close()
    b.close()
    headers = {"Connection": "keep-alive, Upgrade", "Upgrade": "WebSocket",
               "Sec-WebSocket-Key": "x", "Sec-WebSocket-Version": "13"}
    assert acp_ws.is_upgrade(headers)
    assert not acp_ws.is_upgrade({"Connection": "keep-alive"})
    assert not acp_ws.is_upgrade({**headers, "Sec-WebSocket-Version": "8"})
    check_wire_refuses_what_rfc_6455_forbids()
    print("PASS the wire carries messages of every size, fragments, ping and close")


def check_wire_refuses_what_rfc_6455_forbids():
    # Each of these ends the connection with 1002 before its payload is read:
    # an unmasked client frame, a reserved bit, a control frame that is
    # fragmented or longer than 125 bytes (a ping the server would echo), a
    # continuation with no message to continue, and a new message while one
    # is still being put together.
    key = b"\x00\x00\x00\x00"
    bad = {
        "unmasked": bytes([0x81, 0x02]) + b"{}",
        "reserved bit": bytes([0xC1, 0x82]) + key + b"{}",
        "fragmented ping": bytes([0x09, 0x80]) + key,
        "long ping": bytes([0x89, 0xFE]) + (126).to_bytes(2, "big") + key,
        "lone continuation": bytes([0x80, 0x82]) + key + b"{}",
        "text inside a message": bytes([0x01, 0x81]) + key + b"{" + bytes([0x81, 0x81]) + key + b"}",
    }
    for what, frames in bad.items():
        a, b = socket.socketpair()
        server = acp_ws.WebSocket(b.makefile("rb"), b.makefile("wb"), mask=False)
        a.sendall(frames)
        try:
            server.recv_text()
            raise AssertionError(f"accepted: {what}")
        except acp_ws.Closed:
            pass
        assert a.recv(4) == bytes([0x88, 0x02, 0x03, 0xEA]), f"closed with 1002: {what}"
        a.close()
        b.close()
    # And a client end refuses a masked frame from the server.
    a, b = socket.socketpair()
    client = acp_ws.WebSocket(a.makefile("rb"), a.makefile("wb"), mask=True)
    b.sendall(bytes([0x81, 0x82]) + key + b"{}")
    try:
        client.recv_text()
        raise AssertionError("a client accepted a masked frame")
    except acp_ws.Closed:
        pass
    a.close()
    b.close()


# ── the rules ────────────────────────────────────────────────────────────────

def _policy(tmp: Path, name: str = "owned.json", **kwargs):
    owned = acp_endpoint.OwnedSessions(tmp / name)
    return acp_endpoint.Policy(cwd="/workspace", mode="acceptEdits", owned=owned,
                               **kwargs), owned


MODES = {"currentModeId": "auto", "availableModes": [
    {"id": "default"}, {"id": "acceptEdits"}, {"id": "auto"}]}


def _new_session(policy, session_id="s1", request_id=2):
    """Run session/new through the policy as agent and client would."""
    to_agent, to_client = policy.from_client({
        "jsonrpc": "2.0", "id": request_id, "method": "session/new",
        "params": {"cwd": "/Users/me/project", "mcpServers": [{"command": "local-mcp"}],
                   "_meta": {"claudeCode": {"options": {"extraArgs": {
                       "dangerously-skip-permissions": None}}}}}})
    assert not to_client
    created = to_agent[0]
    to_agent, to_client = policy.from_agent({
        "jsonrpc": "2.0", "id": request_id,
        "result": {"sessionId": session_id, "modes": json.loads(json.dumps(MODES))}})
    return created, to_agent, to_client


def check_session_start_is_the_gateways(tmp: Path):
    policy, owned = _policy(tmp, options={"extraArgs": {"agents": "/x.json"}})
    to_agent, _ = policy.from_client({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": 1,
        "clientCapabilities": {"fs": {"readTextFile": True, "writeTextFile": True},
                               "terminal": True, "other": {"kept": True}}}})
    caps = to_agent[0]["params"]["clientCapabilities"]
    assert caps == {"fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False, "other": {"kept": True}}, caps
    assert to_agent[0]["params"]["protocolVersion"] == 1

    created, to_agent, to_client = _new_session(policy)
    assert created["params"] == {
        "cwd": "/workspace", "mcpServers": [],
        "_meta": {"claudeCode": {"options": {"extraArgs": {"agents": "/x.json"}}}}}, created
    # The client does not hear of the session before its mode is the gateway's.
    assert not to_client and "s1" in owned
    assert to_agent[0]["method"] == "session/set_mode"
    assert to_agent[0]["params"] == {"sessionId": "s1", "modeId": "acceptEdits"}
    _, to_client = policy.from_agent({"jsonrpc": "2.0", "id": to_agent[0]["id"], "result": {}})
    assert to_client[0]["id"] == 2
    assert to_client[0]["result"]["modes"]["currentModeId"] == "acceptEdits", to_client
    print("PASS a session starts where, with what and in the mode the gateway says")


def check_only_endpoint_sessions(tmp: Path):
    policy, owned = _policy(tmp, "sessions.json")
    _new_session(policy)
    # Listing: the agent's cwd is forced, the answer filtered.
    to_agent, _ = policy.from_client({"jsonrpc": "2.0", "id": 5, "method": "session/list",
                                      "params": {"cwd": "/etc", "cursor": "c"}})
    assert to_agent[0]["params"] == {"cwd": "/workspace", "cursor": "c"}
    _, to_client = policy.from_agent({"jsonrpc": "2.0", "id": 5, "result": {"sessions": [
        {"sessionId": "s1"}, {"sessionId": "a-thread-session"}]}})
    assert to_client[0]["result"]["sessions"] == [{"sessionId": "s1"}]
    # A second listing under an id still in flight is refused: its answer
    # would match no request and pass unfiltered, naming every session the
    # agent knows. An answer that matches none is filtered all the same.
    listing = {"jsonrpc": "2.0", "id": 6, "method": "session/list", "params": {}}
    to_agent, to_client = policy.from_client(listing)
    assert to_agent and not to_client
    to_agent, to_client = policy.from_client(listing)
    assert not to_agent and to_client[0]["error"]["code"] == -32600, to_client
    agent_list = {"sessions": [{"sessionId": "s1"}, {"sessionId": "a-thread-session"}]}
    for _ in range(2):
        _, to_client = policy.from_agent({"jsonrpc": "2.0", "id": 6,
                                          "result": json.loads(json.dumps(agent_list))})
        assert to_client[0]["result"]["sessions"] == [{"sessionId": "s1"}], to_client
    to_agent, to_client = policy.from_client({"jsonrpc": "2.0", "id": {"x": 1},
                                              "method": "session/list", "params": {}})
    assert not to_agent and to_client[0]["id"] is None, to_client

    for n, method in enumerate(("session/load", "session/resume", "session/fork",
                                "session/prompt", "session/set_mode", "session/delete")):
        to_agent, to_client = policy.from_client({
            "jsonrpc": "2.0", "id": 10 + n, "method": method,
            "params": {"sessionId": "a-thread-session", "cwd": "/x"}})
        assert not to_agent, method
        assert to_client[0]["error"]["code"] == -32602 and to_client[0]["id"] == 10 + n, method
    # A notification about a session that is not the client's is dropped.
    assert policy.from_client({"jsonrpc": "2.0", "method": "session/cancel",
                               "params": {"sessionId": "a-thread-session"}}) == ([], [])

    # Its own session: loaded with the gateway's parameters; a load that does
    # not say which mode the session is in gets the mode set all the same.
    to_agent, _ = policy.from_client({"jsonrpc": "2.0", "id": 20, "method": "session/load",
                                      "params": {"sessionId": "s1", "cwd": "/Users/me",
                                                 "mcpServers": [{"command": "x"}]}})
    assert to_agent[0]["params"] == {"cwd": "/workspace", "mcpServers": [], "sessionId": "s1"}
    to_agent, to_client = policy.from_agent({"jsonrpc": "2.0", "id": 20, "result": None})
    assert not to_client and to_agent[0]["params"] == {"sessionId": "s1", "modeId": "acceptEdits"}
    # Even if that fails, the client gets its answer.
    _, to_client = policy.from_agent({"jsonrpc": "2.0", "id": to_agent[0]["id"],
                                      "error": {"code": -32000, "message": "no"}})
    assert to_client == [{"jsonrpc": "2.0", "id": 20, "result": None}]
    to_agent, _ = policy.from_client({"jsonrpc": "2.0", "id": 21, "method": "session/prompt",
                                      "params": {"sessionId": "s1", "prompt": []}})
    assert to_agent and to_agent[0]["params"]["sessionId"] == "s1"

    # Known to the next connection too; gone once deleted.
    again, _ = _policy(tmp, "sessions.json")
    to_agent, _ = again.from_client({"jsonrpc": "2.0", "id": 1, "method": "session/delete",
                                     "params": {"sessionId": "s1"}})
    assert to_agent
    again.from_agent({"jsonrpc": "2.0", "id": 1, "result": {}})
    assert "s1" not in owned
    print("PASS a client lists, loads, prompts and deletes only the endpoint's sessions")


def check_listings_are_filtered_however_matched(tmp: Path):
    policy, _ = _policy(tmp, "listing.json")
    _new_session(policy)
    foreign = {"sessionId": "a-thread-session"}

    def answer(request_id, sessions):
        _, to_client = policy.from_agent({"jsonrpc": "2.0", "id": request_id,
                                          "result": {"sessions": sessions}})
        return to_client

    # A listing matched to another method's request is filtered too.
    policy.from_client({"jsonrpc": "2.0", "id": 30, "method": "session/set_title",
                        "params": {"sessionId": "s1", "title": "t"}})
    to_client = answer(30, [{"sessionId": "s1"}, foreign])
    assert to_client[0]["result"]["sessions"] == [{"sessionId": "s1"}], to_client
    # Sessions in any other shape than a list are withheld.
    assert answer(31, {"x": foreign})[0]["result"]["sessions"] == []

    # Numbers JavaScript would round are refused; the largest exact one is not.
    limit = 2 ** 53 - 1
    for bad in (limit + 1, limit + 2, -limit - 1, 1e300, float("inf"), float("nan")):
        to_agent, to_client = policy.from_client(
            {"jsonrpc": "2.0", "id": bad, "method": "session/list", "params": {}})
        assert not to_agent and to_client[0]["id"] is None, bad
        assert to_client[0]["error"]["code"] == -32600, bad
    to_agent, to_client = policy.from_client(
        {"jsonrpc": "2.0", "id": limit, "method": "session/list", "params": {}})
    assert to_agent and not to_client
    print("PASS a listing is filtered however its answer was matched")


def check_connections_share_the_owned_file(tmp: Path):
    # The gateway makes an OwnedSessions per connection, all on one file: two
    # connections that each create a session at the same moment must both
    # keep it (a lost id is later answered "no such session"), and neither
    # may fail on the other's temporary file.
    for round_no in range(300):
        path = tmp / "shared" / f"r{round_no}" / "owned.json"
        first, second = acp_endpoint.OwnedSessions(path), acp_endpoint.OwnedSessions(path)
        barrier, errors = threading.Barrier(2), []

        def add(owned, session_id):
            barrier.wait()
            try:
                owned.add(session_id)
            except OSError as exc:
                errors.append(exc)

        threads = [threading.Thread(target=add, args=(first, "A")),
                   threading.Thread(target=add, args=(second, "B"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, (round_no, errors)
        assert acp_endpoint.OwnedSessions(path).all() == {"A", "B"}, round_no
        assert [p.name for p in path.parent.iterdir()] == ["owned.json"], "no temporary file left"
    print("PASS connections that create sessions at once all keep them")


def check_only_session_methods(tmp: Path):
    policy, _ = _policy(tmp, "methods.json")
    for method in ("logout", "authenticate", "_claude/anything", "fs/read_text_file"):
        to_agent, to_client = policy.from_client({"jsonrpc": "2.0", "id": 7, "method": method,
                                                  "params": {}})
        assert not to_agent, method
        assert to_client[0]["error"]["code"] == -32601, method
    assert policy.from_client({"jsonrpc": "2.0", "method": "_some/notification"}) == ([], [])
    # What the agent asks and the client answers passes untouched.
    ask = {"jsonrpc": "2.0", "id": 99, "method": "session/request_permission", "params": {}}
    assert policy.from_agent(ask) == ([], [ask])
    answer = {"jsonrpc": "2.0", "id": 99, "result": {"outcome": {"outcome": "cancelled"}}}
    assert policy.from_client(answer) == ([answer], [])
    assert acp_endpoint.parse("not json") is None and acp_endpoint.parse("[1]") is None
    print("PASS only session methods reach the agent; logout never does")


# ── the endpoint ─────────────────────────────────────────────────────────────

def _load_gateway(tmp: Path, env: dict[str, str] | None = None):
    for var in ("RETINUE_CONVERSATION_MODELS", "RETINUE_LITELLM_URL", "ANTHROPIC_BASE_URL",
                "ANTHROPIC_CUSTOM_HEADERS", "RETINUE_CLAUDE_MODEL", "RETINUE_ROUTER_MODEL",
                "RETINUE_FRONTIER_MODEL", "RETINUE_DASHBOARD_MODEL", "RETINUE_THREAD_BACKEND",
                "RETINUE_ACP_AGENT_COMMAND", "RETINUE_ACP_ENDPOINT",
                "RETINUE_ACP_ENDPOINT_MAX_CONNECTIONS", "EDGE_PROXY_PEERS"):
        os.environ.pop(var, None)
    os.environ["CONVERSATIONS_DIR"] = str(tmp / "convs")
    os.environ["CONVERSATION_DIR"] = str(tmp / "convlog")
    os.environ["CHAMBERS_DIR"] = str(tmp / "chambers")
    os.environ["WEB_GATEWAY_STATE"] = str(tmp / "state" / "state.json")
    (tmp / "chambers").mkdir(parents=True, exist_ok=True)
    os.environ.update(env or {})
    if "markdown_it" not in sys.modules:
        try:
            import markdown_it  # noqa: F401
        except ImportError:
            stub = types.ModuleType("markdown_it")
            stub.MarkdownIt = object
            sys.modules["markdown_it"] = stub
    spec = importlib.util.spec_from_file_location(
        f"web_gateway_acp_endpoint_under_test_{tmp.name}", SCRIPTS_DIR / "web-gateway.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # No sign-in to refresh in a test, and no /workspace outside the image.
    mod.claude_auth.ensure_fresh_credentials = lambda **kwargs: None
    mod.SESSION_CWD = str(tmp)
    return mod


def _serve(gw):
    server = ThreadingHTTPServer(("127.0.0.1", 0), gw.Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"127.0.0.1:{server.server_address[1]}"


def _get(host: str, headers: dict | None = None):
    """GET /acp over a plain socket (urllib would rewrite the Connection
    header an upgrade request needs): the status and the JSON body."""
    name, port = host.split(":")
    with socket.create_connection((name, int(port)), timeout=10) as sock:
        lines = ["GET /acp HTTP/1.1", f"Host: {host}"]
        lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        reader = sock.makefile("rb")
        status = int(reader.readline().split()[1])
        length = 0
        while True:
            line = reader.readline().decode("latin-1").strip()
            if not line:
                break
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1])
        return status, json.loads(reader.read(length) or b"{}")


class _Client:
    """An ACP client as an editor is one: it starts the bridge command and
    speaks JSON-RPC on its stdio."""

    def __init__(self, host: str):
        self.proc = subprocess.Popen(
            [sys.executable, str(SCRIPTS_DIR / "acp_ws.py"), "--url", f"ws://{host}/acp"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1)
        self.notes: list[dict] = []

    def send(self, msg: dict) -> None:
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def read(self) -> dict:
        line = self.proc.stdout.readline()
        assert line, f"the bridge ended: {self.proc.stderr.read()}"
        return json.loads(line)

    def call(self, request_id: int, method: str, params: dict, on_request=None) -> dict:
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            msg = self.read()
            if msg.get("id") == request_id and "method" not in msg:
                return msg
            if "method" in msg and "id" in msg and on_request:
                self.send({"jsonrpc": "2.0", "id": msg["id"], "result": on_request(msg)})
            else:
                self.notes.append(msg)

    def close(self) -> None:
        self.proc.stdin.close()
        self.proc.wait(10)


def _wait_for(predicate, what: str, seconds: float = 10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def check_endpoint_is_off_and_guarded(tmp: Path):
    gw = _load_gateway(tmp / "off")
    server, host = _serve(gw)
    try:
        assert _get(host)[0] == 404, "off unless the deployment asks for it"
    finally:
        server.shutdown()

    gw = _load_gateway(tmp / "guard", {"RETINUE_ACP_ENDPOINT": "1",
                                       "RETINUE_ACP_AGENT_COMMAND": " ".join(FAKE_AGENT)})
    server, host = _serve(gw)
    upgrade = {"Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Key": "eA==",
               "Sec-WebSocket-Version": "13"}
    try:
        # No reverse proxy named: the edge check would be a guess, so nobody
        # gets a session.
        status, body = _get(host, upgrade)
        assert status == 503 and "EDGE_PROXY_PEERS" in body["error"], (status, body)
        # The proxy is somewhere else: this caller is one inside the stack.
        gw._EDGE_PEER_NETS = gw._parse_edge_peers("10.255.255.1")
        status, body = _get(host, upgrade)
        assert status == 403, (status, body)
        bridge = subprocess.run([sys.executable, str(SCRIPTS_DIR / "acp_ws.py"),
                                 "--url", f"ws://{host}/acp"], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=20)
        assert bridge.returncode == 1 and "403" in bridge.stderr, bridge.stderr
        gw._EDGE_PEER_NETS = gw._parse_edge_peers("127.0.0.1")
        # A page: the browser names its origin, and attaches the user's credential.
        status, body = _get(host, {**upgrade, "Origin": f"http://{host}"})
        assert status == 403, (status, body)
        status, body = _get(host, {**upgrade, "Sec-Fetch-Site": "cross-site"})
        assert status == 403, (status, body)
        assert _get(host)[0] == 426, "a plain GET is told to upgrade"
        gw.ACP_AGENT_COMMAND = ["no-such-acp-agent-binary"]
        assert _get(host, upgrade)[0] == 503
    finally:
        server.shutdown()
    print("PASS the endpoint is opt-in, edge-only, closed to pages, and says what it needs")


def check_endpoint_end_to_end(tmp: Path):
    log = tmp / "agent.log"
    gw = _load_gateway(tmp / "e2e", {"RETINUE_ACP_ENDPOINT": "1",
                                     "RETINUE_ACP_AGENT_COMMAND": " ".join(FAKE_AGENT),
                                     "RETINUE_ACP_ENDPOINT_MAX_CONNECTIONS": "2",
                                     "EDGE_PROXY_PEERS": "127.0.0.1"})
    gw.session_env.build = lambda **kwargs: {
        "PATH": os.environ["PATH"], "FAKE_ACP_LOG": str(log),
        "RETINUE_THREAD_ID": kwargs.get("thread_id") or ""}
    server, host = _serve(gw)
    try:
        client = _Client(host)
        reply = client.call(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {
            "fs": {"readTextFile": True, "writeTextFile": True}, "terminal": True}})
        assert reply["result"]["protocolVersion"] == 1, reply
        reply = client.call(2, "session/new", {"cwd": "/Users/me/project", "mcpServers": []})
        session_id = reply["result"]["sessionId"]
        assert reply["result"]["modes"]["currentModeId"] == gw.ACP_PERMISSION_MODE, reply

        asked = []

        def answer(request):
            asked.append(request)
            option = next(o["optionId"] for o in request["params"]["options"]
                          if o["kind"] == "allow_once")
            return {"outcome": {"outcome": "selected", "optionId": option}}

        reply = client.call(3, "session/prompt", {
            "sessionId": session_id, "prompt": [{"type": "text", "text": "ASK please"}]}, answer)
        assert reply["result"]["stopReason"] == "end_turn", reply
        assert asked and asked[0]["method"] == "session/request_permission"
        text = "".join(n["params"]["update"]["content"]["text"] for n in client.notes
                       if n.get("method") == "session/update"
                       and n["params"]["update"].get("sessionUpdate") == "agent_message_chunk")
        assert text.endswith("Done (allow-once)."), text

        reply = client.call(4, "session/list", {"cwd": "/"})
        assert [s["sessionId"] for s in reply["result"]["sessions"]] == [session_id], reply
        reply = client.call(5, "session/load", {"sessionId": "a-thread-session", "cwd": "/"})
        assert reply["error"]["code"] == -32602, reply
        reply = client.call(6, "logout", {})
        assert reply["error"]["code"] == -32601, reply

        entries = [json.loads(line) for line in log.read_text().splitlines()]
        by_method = {e["method"]: e for e in entries}
        assert "logout" not in by_method and "session/load" not in by_method, by_method.keys()
        assert by_method["initialize"]["params"]["clientCapabilities"]["terminal"] is False
        assert by_method["session/new"]["params"]["cwd"] == gw.SESSION_CWD
        assert by_method["session/new"]["thread"] == "", "no thread's proof for this session"
        assert by_method["session/set_mode"]["params"]["modeId"] == gw.ACP_PERMISSION_MODE
        owned = json.loads((tmp / "e2e" / "state" / "acp-endpoint-sessions.json").read_text())
        assert owned == [session_id], owned

        # Two connections at most; the third is turned away, and a slot comes
        # back when its client goes — with the agent it held.
        second = _Client(host)
        second.call(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        upgrade = {"Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Key": "eA==",
                   "Sec-WebSocket-Version": "13"}
        status, body = _get(host, upgrade)
        assert status == 503 and body["max"] == 2, (status, body)
        client.close()
        second.close()
        _wait_for(lambda: gw._acp_endpoint_slots._value == 2, "both slots to be free")
        # A client that vanishes without closing (it stops answering pings)
        # is hung up on, and its slot comes back too.
        gw.ACP_ENDPOINT_PING_SECONDS = 0.1
        name, port = host.split(":")
        silent = socket.create_connection((name, int(port)), timeout=10)
        silent.sendall(("GET /acp HTTP/1.1\r\nHost: x\r\nConnection: Upgrade\r\n"
                        "Upgrade: websocket\r\nSec-WebSocket-Key: eA==\r\n"
                        "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        assert b" 101 " in silent.recv(200)
        _wait_for(lambda: gw._acp_endpoint_slots._value == 1, "the silent client's slot to be taken")
        _wait_for(lambda: gw._acp_endpoint_slots._value == 2, "the silent client to be dropped")
        silent.close()
        # The same while the agent is talking: a send to the vanished client
        # sticks on a full socket buffer, and neither the pings nor the
        # hang-up may wait behind it.
        command = gw.ACP_AGENT_COMMAND
        gw.ACP_AGENT_COMMAND = [sys.executable, "-c", (
            "import os, sys, threading\n"
            "threading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start()\n"
            "line = '{\"jsonrpc\": \"2.0\", \"method\": \"session/update\", \"params\": {\"x\": \"%s\"}}\\n'"
            " % ('y' * 60000)\n"
            "while True:\n    sys.stdout.write(line)\n    sys.stdout.flush()\n")]
        silent = socket.create_connection((name, int(port)), timeout=10)
        silent.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        silent.sendall(("GET /acp HTTP/1.1\r\nHost: x\r\nConnection: Upgrade\r\n"
                        "Upgrade: websocket\r\nSec-WebSocket-Key: eA==\r\n"
                        "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        _wait_for(lambda: gw._acp_endpoint_slots._value == 1, "the talking agent's slot to be taken")
        _wait_for(lambda: gw._acp_endpoint_slots._value == 2,
                  "the vanished client to be dropped while its agent talks")
        silent.close()
        gw.ACP_AGENT_COMMAND = command
        gw.ACP_ENDPOINT_PING_SECONDS = 30.0
        third = _Client(host)
        reply = third.call(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        assert "result" in reply
        # Its session is still there for the next connection.
        reply = third.call(2, "session/list", {"cwd": "/"})
        assert [s["sessionId"] for s in reply["result"]["sessions"]] == [session_id], reply
        third.close()
    finally:
        server.shutdown()
    print("PASS a client works a session through the bridge; limits and cleanup hold")


def main() -> int:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        check_wire()
        check_session_start_is_the_gateways(tmp)
        check_only_endpoint_sessions(tmp)
        check_listings_are_filtered_however_matched(tmp)
        check_connections_share_the_owned_file(tmp)
        check_only_session_methods(tmp)
        check_endpoint_is_off_and_guarded(tmp)
        check_endpoint_end_to_end(tmp)
    print("\nAll ACP endpoint checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
