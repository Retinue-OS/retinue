#!/usr/bin/env python3
"""The /claude-auth page and its sign-in endpoints, with and without the
Claude Code remote gateway's second sign-in (scripts/web-gateway.py,
webapp/gateway/claude-auth.js, docs/claude-auth.md).

Runs the gateway's real request handler on a loopback port, with a fake remote
gateway beside it (its /health and its restart endpoint), and checks:

- without the remote gateway configured: one card, as before; a start that
  names "remote" is refused, and so is a start that names a path;
- with it configured: a second card with its own flow (ids suffixed
  "-remote", data-signin="remote"), the gateway's health on it, and a
  stopped gateway shown as unreachable rather than breaking the page;
- the remote sign-in is not blocked by the main sign-in's 409 behind a
  Claude-compatible gateway (ANTHROPIC_BASE_URL);
- finishing a remote sign-in writes the remote credential file only (plus
  the sign-in stamp the gateway restarts on), never schedules the container
  restart, and always POSTs the gateway's restart endpoint with its token —
  the remote card offers no opt-out, since a server left on the old token
  family would write it back over the new sign-in; the sign-in comes from
  the attempt, and a body naming another one is refused;
- finishing a main sign-in still writes the main file and restarts the
  container when asked;
- the code fields say why they take no dictation.

Standalone like the rest of the suite:

    python3 tests/test_web_gateway_claude_auth.py
"""
import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
WEBAPP = REPO_ROOT / "webapp"


def _load_gateway(tmp: Path):
    os.environ["CONVERSATIONS_DIR"] = str(tmp / "convs")
    os.environ["CONVERSATION_DIR"] = str(tmp / "convlog")
    os.environ["CHAMBERS_DIR"] = str(tmp / "chambers")
    os.environ["WEB_GATEWAY_STATE"] = str(tmp / "state.json")
    os.environ["RETINUE_INSTANCE_FILE"] = str(tmp / "instance.json")
    os.environ["WEBAPP_DIR"] = str(WEBAPP)
    os.environ["DASHBOARD_DATA_DIR"] = str(tmp / "data")
    os.environ["DOCS_DIR"] = str(REPO_ROOT / "docs")
    os.environ["QLEVER_LIFE_URL"] = "http://127.0.0.1:9"
    os.environ["CLAUDE_CRED_FILE"] = str(tmp / "main" / ".credentials.json")
    os.environ["CLAUDE_REMOTE_CONFIG_DIR"] = str(tmp / "remote")
    (tmp / "chambers").mkdir(parents=True, exist_ok=True)
    (tmp / "data").mkdir(parents=True, exist_ok=True)
    if "markdown_it" not in sys.modules:
        try:
            import markdown_it  # noqa: F401
        except ImportError:
            class _MarkdownIt:
                def __init__(self, *args, **kwargs):
                    pass

                def enable(self, *args, **kwargs):
                    return self

                def render(self, text):
                    return text

            stub = types.ModuleType("markdown_it")
            stub.MarkdownIt = _MarkdownIt
            sys.modules["markdown_it"] = stub
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(
        "web_gateway_claude_auth_under_test", SCRIPTS_DIR / "web-gateway.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeRemoteGateway(BaseHTTPRequestHandler):
    calls: list = []
    health = {"ok": True, "sessions": [{"name": "a"}], "capacity": 8}

    def log_message(self, *args):
        pass

    def _reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.calls.append(("GET", self.path, self.headers.get("Authorization")))
        if self.path == "/health":
            self._reply(200, self.health)
        else:
            self._reply(404, {})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        self.calls.append(("POST", self.path, self.headers.get("Authorization")))
        if self.headers.get("Authorization") != "Bearer gw-token":
            self._reply(401, {"error": "unauthorized"})
        elif self.path == "/restart":
            self._reply(200, {"ok": True})
        else:
            self._reply(404, {})


def _request(port, method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = raw.decode("utf-8", "replace")
        return resp.status, parsed
    finally:
        conn.close()


def main() -> int:
    failures = []

    def check(cond, msg):
        if not cond:
            failures.append(msg)
            print("FAIL", msg)

    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy",
                 "ALL_PROXY", "all_proxy"):
        os.environ.pop(name, None)
    for name in ("ANTHROPIC_BASE_URL", "RETINUE_GATEWAY_USES_CLAUDE_OAUTH",
                 "CLAUDE_REMOTE_GATEWAY_URL", "CLAUDE_REMOTE_GATEWAY_ENABLED",
                 "CLAUDE_REMOTE_GATEWAY_TOKEN", "CLAUDE_REMOTE_GATEWAY_PORT"):
        os.environ.pop(name, None)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        wg = _load_gateway(tmp)
        ca = wg.claude_auth
        main_file = tmp / "main" / ".credentials.json"
        remote_file = tmp / "remote" / ".credentials.json"
        ca.CRED_FILE = main_file  # the module read the env at import already; be sure

        restarts = []
        wg._schedule_container_restart = lambda *a, **k: restarts.append(1)
        exchanged = []

        def fake_exchange(code, attempt):
            if code == "bad":
                raise ca.ClaudeAuthError("invalid code")
            exchanged.append((code, attempt.get("signin")))
            return {"access_token": "at-" + code, "refresh_token": "rt-" + code,
                    "expires_in": 3600, "refresh_token_expires_in": 86400 * 30}
        ca.exchange_code = fake_exchange

        remote_gw = ThreadingHTTPServer(("127.0.0.1", 0), _FakeRemoteGateway)
        threading.Thread(target=remote_gw.serve_forever, daemon=True).start()
        server = ThreadingHTTPServer(("127.0.0.1", 0), wg.Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            # ── Not configured: one card, as before ─────────────────────────
            status, page = _request(port, "GET", "/claude-auth")
            check(status == 200, f"/claude-auth answers 200 (got {status})")
            check("Claude Code remote gateway" not in page,
                  "no remote card when the remote gateway is not configured")
            check('id="start"' in page and 'data-signin="main"' in page,
                  "the main card keeps its ids and names the main sign-in")
            check('data-dictate-exempt="' in page, "the code field says why no dictation")
            status, body = _request(port, "GET", "/claude-auth/status")
            check(status == 200 and "remote" not in body,
                  "status JSON carries no remote entry when not configured")
            status, body = _request(port, "POST", "/claude-auth/login/start",
                                    {"signin": "remote"})
            check(status == 404, f"remote start refused while not configured (got {status})")
            status, body = _request(port, "POST", "/claude-auth/login/start",
                                    {"signin": str(tmp / "evil.json")})
            check(status == 404, f"a path as sign-in name is refused (got {status})")
            # Only an absent or null name means main; a falsy non-string must
            # not slip through as the main sign-in.
            for bad in (7, False, 0, [], {}):
                status, body = _request(port, "POST", "/claude-auth/login/start",
                                        {"signin": bad})
                check(status == 400 and "attempt" not in body,
                      f"a non-string sign-in {bad!r} is refused with 400 (got {status} {body})")
            status, body = _request(port, "POST", "/claude-auth/login/start", {"signin": ""})
            check(status == 404, f"an empty sign-in name is unknown, not main (got {status})")
            status, body = _request(port, "POST", "/claude-auth/login/start", {"signin": None})
            check(status == 200 and body.get("attempt"),
                  f"a null sign-in name means main (got {status} {body})")

            # ── Main sign-in: unchanged behaviour ───────────────────────────
            status, body = _request(port, "POST", "/claude-auth/login/start")
            check(status == 200 and body.get("attempt") and body.get("url"),
                  f"main start without a body works (got {status} {body})")
            attempt = body.get("attempt")
            for bad in (False, 0, [], ""):
                status, body = _request(port, "POST", "/claude-auth/login/finish",
                                        {"attempt": attempt, "code": "m1", "signin": bad})
                check(status == 400 and not main_file.exists(),
                      f"finish naming sign-in {bad!r} is refused (got {status} {body})")
            status, body = _request(port, "POST", "/claude-auth/login/finish",
                                    {"attempt": attempt, "code": "m1", "restart": True})
            check(status == 200 and body.get("ok") and body.get("restarting"),
                  f"main finish ok and restarting (got {status} {body})")
            check(restarts == [1], "main finish with restart schedules the container restart")
            check(main_file.exists() and not remote_file.exists(),
                  "main finish writes the main credential file only")

            # ── Configured, behind a Claude-compatible gateway ──────────────
            os.environ["ANTHROPIC_BASE_URL"] = "http://litellm.invalid:4000"
            os.environ["CLAUDE_REMOTE_GATEWAY_ENABLED"] = "true"
            os.environ["CLAUDE_REMOTE_GATEWAY_URL"] = \
                f"http://127.0.0.1:{remote_gw.server_address[1]}/"
            os.environ["CLAUDE_REMOTE_GATEWAY_TOKEN"] = "gw-token"

            status, page = _request(port, "GET", "/claude-auth")
            check(status == 200, f"/claude-auth answers 200 with the remote card (got {status})")
            check("Claude Code remote gateway" in page, "remote card shown when configured")
            check('id="start-remote"' in page and 'data-signin="remote"' in page
                  and 'id="code-remote"' in page and 'id="finish-remote"' in page,
                  "remote card has its own flow elements")
            check("running, 1 of 8 sessions" in page, "remote card shows the gateway's health")
            check("--signin remote" in page, "the console hint names the remote sign-in")
            check(any(c[:2] == ("GET", "/health") and c[2] == "Bearer gw-token"
                      for c in _FakeRemoteGateway.calls),
                  "health is fetched with the gateway token")
            # Behind the gateway the main card has no flow; the remote one does.
            check('id="code"' not in page, "no main sign-in flow behind a gateway")
            check('<input id="code-remote" autocomplete="off" spellcheck="false" '
                  'data-dictate-exempt=' in page, "the remote code field is dictation-exempt")
            check('id="restart-remote"' not in page,
                  "the remote card offers no opt-out of the gateway restart")

            status, body = _request(port, "GET", "/claude-auth/status")
            check(status == 200 and isinstance(body.get("remote"), dict)
                  and body["remote"].get("health", {}).get("ok") is True
                  and body["remote"].get("state") == "needs_login",
                  f"status JSON carries the remote sign-in and health (got {body.get('remote')})")

            status, body = _request(port, "POST", "/claude-auth/login/start")
            check(status == 409, f"main start still 409 behind a gateway (got {status})")
            status, body = _request(port, "POST", "/claude-auth/login/start",
                                    {"signin": "remote"})
            check(status == 200 and body.get("attempt"),
                  f"remote start not blocked by the gateway 409 (got {status} {body})")
            attempt = body.get("attempt")

            status, body = _request(port, "POST", "/claude-auth/login/finish",
                                    {"attempt": attempt, "code": "r1", "signin": "main"})
            check(status == 400, f"a body naming another sign-in is refused (got {status})")
            status, body = _request(port, "POST", "/claude-auth/login/finish",
                                    {"attempt": attempt, "code": "bad", "signin": "remote"})
            check(status == 400 and "invalid code" in body.get("error", ""),
                  "a bad code fails and keeps the attempt")

            main_before = main_file.read_text()
            restarts.clear()
            _FakeRemoteGateway.calls.clear()
            status, body = _request(port, "POST", "/claude-auth/login/finish",
                                    {"attempt": attempt, "code": "r1", "signin": "remote",
                                     "restart": True})
            check(status == 200 and body.get("ok") and body.get("restarting") is False,
                  f"remote finish ok without a container restart (got {status} {body})")
            check(restarts == [], "remote finish never schedules the container restart")
            check(body.get("gateway_restart") == {"ok": True},
                  f"remote finish restarted the gateway (got {body.get('gateway_restart')})")
            check(("POST", "/restart", "Bearer gw-token") in _FakeRemoteGateway.calls,
                  "the restart request carries the gateway token")
            check(remote_file.exists()
                  and json.loads(remote_file.read_text())["claudeAiOauth"]["accessToken"]
                  == "at-r1", "remote finish writes the remote credential file")
            check(main_file.read_text() == main_before, "remote finish leaves the main file alone")
            check(ca.signin_stamp(remote_file).exists()
                  and not ca.signin_stamp(main_file).exists(),
                  "remote finish stamps the remote sign-in for the gateway's own restart")
            check(("r1", "remote") in exchanged, "the exchange ran for the remote attempt")
            status, body = _request(port, "POST", "/claude-auth/login/finish",
                                    {"attempt": attempt, "code": "r1"})
            check(status == 400, "a completed attempt is gone")

            # restart: false (an old page) does not skip it: not optional.
            _FakeRemoteGateway.calls.clear()
            status, body = _request(port, "POST", "/claude-auth/login/start",
                                    {"signin": "remote"})
            status, body = _request(port, "POST", "/claude-auth/login/finish",
                                    {"attempt": body.get("attempt"), "code": "r2",
                                     "restart": False})
            check(status == 200 and body.get("gateway_restart") == {"ok": True},
                  f"remote finish restarts the gateway even with restart false (got {body})")
            check(("POST", "/restart", "Bearer gw-token") in _FakeRemoteGateway.calls,
                  "the mandatory restart reached the gateway")

            # A wrong token: signed in all the same, the restart reported failed.
            os.environ["CLAUDE_REMOTE_GATEWAY_TOKEN"] = "wrong"
            status, body = _request(port, "POST", "/claude-auth/login/start",
                                    {"signin": "remote"})
            status, body = _request(port, "POST", "/claude-auth/login/finish",
                                    {"attempt": body.get("attempt"), "code": "r3",
                                     "restart": True})
            check(status == 200 and body.get("ok")
                  and body.get("gateway_restart", {}).get("ok") is False,
                  f"a refused restart is reported, the sign-in still succeeds (got {body})")

            # A stopped gateway: the page still renders and says so.
            os.environ["CLAUDE_REMOTE_GATEWAY_URL"] = "http://127.0.0.1:9"
            status, page = _request(port, "GET", "/claude-auth")
            check(status == 200 and "not reachable" in page,
                  "a stopped remote gateway shows as not reachable")

            # An idle gateway (no sign-in yet) says what it waits for.
            _FakeRemoteGateway.health = {"ok": True, "running": False, "sessions": 0,
                                         "capacity": 8, "blocked": "no sign-in"}
            os.environ["CLAUDE_REMOTE_GATEWAY_URL"] = \
                f"http://127.0.0.1:{remote_gw.server_address[1]}"
            status, page = _request(port, "GET", "/claude-auth")
            check("idle — waiting: no sign-in" in page, "an idle gateway shows what it waits for")
            _FakeRemoteGateway.health = {"ok": True, "running": True,
                                         "sessions": [{"name": "a"}], "capacity": 8}

            # Enabled without a URL override: the loopback default port.
            os.environ.pop("CLAUDE_REMOTE_GATEWAY_URL")
            os.environ["CLAUDE_REMOTE_GATEWAY_PORT"] = str(remote_gw.server_address[1])
            _FakeRemoteGateway.calls.clear()
            status, page = _request(port, "GET", "/claude-auth")
            check(status == 200 and "Claude Code remote gateway" in page
                  and "running, 1 of 8 sessions" in page,
                  "enabled without a URL: the gateway is reached on loopback at its port")
        finally:
            server.shutdown()
            remote_gw.shutdown()
            for name in ("ANTHROPIC_BASE_URL", "CLAUDE_REMOTE_GATEWAY_URL",
                         "CLAUDE_REMOTE_GATEWAY_ENABLED", "CLAUDE_REMOTE_GATEWAY_TOKEN",
                         "CLAUDE_REMOTE_GATEWAY_PORT"):
                os.environ.pop(name, None)

    if failures:
        print(f"{len(failures)} failure(s)")
        return 1
    print("ok  /claude-auth: main card unchanged, remote card and its sign-in flow")
    return 0


if __name__ == "__main__":
    sys.exit(main())
