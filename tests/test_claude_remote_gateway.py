#!/usr/bin/env python3
"""Checks for the Claude Code remote gateway (scripts/claude-remote-gateway.py).

- the server's environment: the session allowlist minus every ANTHROPIC_*
  variable and the per-session leftovers, on the remote config dir, with the
  Anthropic hosts added to NO_PROXY, and never the control token;
- the server command: `claude remote-control` in server mode, under `script`,
  which passes the server's own exit code;
- the account profile (organization) is recorded before a start, once per
  sign-in, and a failed fetch keeps the one on record;
- the default name carries the instance's name; compose fixes the hostname;
- the config dir is seeded for an unattended start (the "Enable Remote
  Control?" answer, folder trust, onboarding), keeps Claude Code's own keys,
  merges the main settings and links the plugin cache — idempotently;
- the credential guard: backup, restore after a sustained clear with the
  marker, no second restore of a rejected backup, marker cleared by a refresh;
- the supervisor (real child processes, a fake clock): idles without a
  sign-in, starts once there is one, restarts with backoff, restarts on
  request and on a newly installed sign-in, stops when the sign-in is gone;
- the control API: 401 without or with a wrong token on every endpoint, and
  the gateway refuses to start without a token;
- the wiring: the entrypoint starts it only when enabled and mints the token
  before the web gateway forks; compose passes its settings to retinue.

    python3 tests/test_claude_remote_gateway.py
"""
import http.client
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

spec = importlib.util.spec_from_file_location(
    "claude_remote_gateway_under_test", SCRIPTS_DIR / "claude-remote-gateway.py")
crg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(crg)
ca = crg.claude_auth

DAY_MS = 24 * 3600 * 1000


def _creds(path: Path, refresh="rt-1", expires_at=None, refresh_days=30) -> None:
    now = int(time.time() * 1000)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"claudeAiOauth": {
        "accessToken": "at", "refreshToken": refresh,
        "expiresAt": expires_at if expires_at is not None else now + 3600 * 1000,
        "refreshTokenExpiresAt": now + refresh_days * DAY_MS}}))


# ── environment and command ──────────────────────────────────────────────────

def test_build_env():
    source = {
        "PATH": "/usr/bin", "HOME": "/root",
        "ANTHROPIC_BASE_URL": "http://litellm:4000", "ANTHROPIC_API_KEY": "sk-x",
        "ANTHROPIC_AUTH_TOKEN": "tok", "ANTHROPIC_CUSTOM_HEADERS": "x: y",
        "ANTHROPIC_MODEL": "m", "ANTHROPIC_DEFAULT_OPUS_MODEL": "litellm-opus",
        "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s", "CLAUDE_CODE_CHILD_SESSION": "1",
        "CLAUDE_CODE_MESSAGING_SOCKET": "/tmp/s", "CLAUDE_CODE_MESSAGING_TOKEN": "t",
        "CLAUDE_EFFORT": "high", "RETINUE_THREAD_ID": "c1",
        "CLAUDE_CRED_FILE": "/root/.claude/.credentials.json",
        "CLAUDE_CONFIG_DIR": "/root/.claude",
        "CLAUDE_REMOTE_GATEWAY_TOKEN": "control", "EMAIL_PASS": "pw",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CONVERSATION_BACKEND_TOKEN": "conv", "HTTP_PROXY": "http://egress-audit:8080",
        "NO_PROXY": "localhost,127.0.0.1,claude.ai",
    }
    env = crg.build_env(source, Path("/cfg"))
    leaked = sorted(n for n in env if n.startswith("ANTHROPIC_"))
    assert not leaked, leaked
    for name in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
                 "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
                 "CLAUDE_EFFORT", "RETINUE_THREAD_ID", "CLAUDE_CRED_FILE",
                 "CLAUDE_REMOTE_GATEWAY_TOKEN", "EMAIL_PASS"):
        assert name not in env, name
    assert "control" not in "\n".join(env.values())
    assert env["CLAUDE_CONFIG_DIR"] == "/cfg"
    parts = env["NO_PROXY"].split(",")
    assert parts[:2] == ["localhost", "127.0.0.1"]
    for host in ("api.anthropic.com", "claude.ai", ".anthropic.com", ".claude.ai"):
        assert parts.count(host) == 1, (host, parts)
    assert env["no_proxy"] == env["NO_PROXY"]
    # What sessions need stays: the proxy for everything else, the backend
    # token, the framework's own Claude settings.
    assert env["HTTP_PROXY"] == "http://egress-audit:8080"
    assert env["CONVERSATION_BACKEND_TOKEN"] == "conv"
    assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert env["TERM"]
    # No NO_PROXY at all: the Anthropic hosts alone.
    env = crg.build_env({"PATH": "/usr/bin"}, Path("/cfg"))
    assert env["NO_PROXY"] == "api.anthropic.com,claude.ai,.anthropic.com,.claude.ai"
    print("ok: server env is the allowlist, direct to Anthropic, outside the audit proxy")


def test_command():
    settings = {"name": "Retinue", "capacity": 8, "permission_mode": "acceptEdits"}
    cmd = crg.server_command(settings, "/usr/bin/claude")
    assert cmd == ["/usr/bin/claude", "remote-control", "--name", "Retinue",
                   "--remote-control-session-name-prefix", "Retinue",
                   "--spawn", "same-dir", "--capacity", "8",
                   "--permission-mode", "acceptEdits"], cmd
    pty = crg.pty_command(cmd, Path("/log"))
    assert pty[:4] == ["script", "-q", "-e", "-c"] and pty[-1] == "/log"
    settings["name"] = "Ara's box; rm -rf /"
    pty = crg.pty_command(crg.server_command(settings, "claude"), Path("/log"))
    assert "'Ara'\"'\"'s box; rm -rf /'" in pty[4], pty[4]
    print("ok: server-mode command under a pty, the name shell-quoted")


def test_pty_passes_the_exit_code():
    with tempfile.TemporaryDirectory() as d:
        pty = crg.pty_command([sys.executable, "-c", "import sys; sys.exit(3)"],
                              Path(d) / "tty.log")
        code = subprocess.run(pty, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=30).returncode
    assert code == 3, code
    print("ok: the pty wrapper exits with the server's own code")


def test_settings():
    os.environ["RETINUE_INSTANCE_FILE"] = "/nonexistent/instance.json"
    os.environ.pop("RETINUE_INSTANCE_NAME", None)
    s = crg.load_settings({})
    assert (s["name"], s["capacity"], s["permission_mode"]) == ("Retinue", 8, "acceptEdits")
    s = crg.load_settings({"CLAUDE_REMOTE_GATEWAY_CAPACITY": "999",
                           "CLAUDE_REMOTE_GATEWAY_PERMISSION_MODE": "yolo",
                           "CLAUDE_REMOTE_GATEWAY_NAME": "  Home  "})
    assert (s["name"], s["capacity"], s["permission_mode"]) == ("Home", 8, "acceptEdits")
    s = crg.load_settings({"CLAUDE_REMOTE_GATEWAY_CAPACITY": "3",
                           "CLAUDE_REMOTE_GATEWAY_PERMISSION_MODE": "plan"})
    assert (s["capacity"], s["permission_mode"]) == (3, "plan")
    # The default name carries the instance's name.
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "instance.json"
        f.write_text(json.dumps({"name": "Hedgehog"}))
        os.environ["RETINUE_INSTANCE_FILE"] = str(f)
        assert crg.load_settings({})["name"] == "Retinue (Hedgehog)"
        assert crg.load_settings({"CLAUDE_REMOTE_GATEWAY_NAME": "Home"})["name"] == "Home"
    os.environ["RETINUE_INSTANCE_FILE"] = "/nonexistent/instance.json"
    print("ok: settings default (the instance's name), and a bad value falls back")


# ── account profile ──────────────────────────────────────────────────────────

PROFILE = {"account": {"uuid": "acc", "email": "a@example.org", "display_name": "A",
                       "full_name": "A B", "created_at": "2026-01-01T00:00:00Z",
                       "has_claude_max": True},
           "organization": {"uuid": "org", "name": "Org", "organization_type": "claude_max",
                            "billing_type": "stripe", "rate_limit_tier": "max_20x",
                            "seat_tier": None, "has_extra_usage_enabled": False,
                            "plan_display_name": "Max"},
           "scopes": []}


def test_ensure_account():
    with tempfile.TemporaryDirectory() as d:
        cfg = Path(d)
        calls = []

        def fetch(token):
            calls.append(token)
            return PROFILE
        # No credentials: nothing to fetch with.
        assert crg.ensure_account(cfg, fetch=fetch) is None and calls == []
        _creds(cfg / ".credentials.json")
        (cfg / ".claude.json").write_text(json.dumps({"remoteDialogSeen": True}))
        assert crg.ensure_account(cfg, fetch=fetch, now=lambda: 1.5) == "account profile recorded"
        state = json.loads((cfg / ".claude.json").read_text())
        acct = state["oauthAccount"]
        assert state["remoteDialogSeen"] is True, "Claude Code's other keys stay"
        assert (acct["organizationUuid"], acct["accountUuid"], acct["emailAddress"],
                acct["organizationRateLimitTier"], acct["profileFetchedAt"]) == \
            ("org", "acc", "a@example.org", "max_20x", 1500)
        assert calls == ["at"]
        # Present: not fetched again.
        assert crg.ensure_account(cfg, fetch=fetch) is None and calls == ["at"]
        # A new sign-in may be another account: fetched again, once.
        other = json.loads(json.dumps(PROFILE))
        other["organization"]["uuid"] = "org-2"
        stamp = ca.signin_stamp(cfg / ".credentials.json")
        stamp.write_text("1700000000.000\n")

        def boom(token):
            raise OSError("down")
        # A failed fetch keeps the block, and the next start tries again.
        said = crg.ensure_account(cfg, fetch=boom)
        assert said.startswith("profile fetch failed") and "keeping" in said, said
        assert json.loads((cfg / ".claude.json").read_text())["oauthAccount"] \
            ["organizationUuid"] == "org"
        assert crg.ensure_account(cfg, fetch=lambda t: other) == \
            "account profile refreshed for the new sign-in"
        state = json.loads((cfg / ".claude.json").read_text())
        assert state["oauthAccount"]["organizationUuid"] == "org-2"
        assert state["remoteDialogSeen"] is True
        assert crg.ensure_account(cfg, fetch=boom) is None, "same sign-in: no fetch"
        # A new sign-in without an organization: the old block must go.
        stamp.write_text("1800000000.000\n")
        said = crg.ensure_account(cfg, fetch=lambda t: {"account": {}})
        assert said.startswith("profile names no organization; dropped"), said
        state = json.loads((cfg / ".claude.json").read_text())
        assert "oauthAccount" not in state and state["remoteDialogSeen"] is True
        # A failing or org-less answer leaves the file alone and says so.
        (cfg / ".claude.json").write_text("{}")
        assert crg.ensure_account(cfg, fetch=boom) == "profile fetch failed: down"
        assert crg.ensure_account(cfg, fetch=lambda t: {"account": {}}) == \
            "profile names no organization"
        assert json.loads((cfg / ".claude.json").read_text()) == {}
    print("ok: the account's organization is recorded before a start, once per sign-in")


# ── config dir ───────────────────────────────────────────────────────────────

def test_prepare_config_dir():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        main = d / "main"
        (main / "plugins").mkdir(parents=True)
        (main / "skills").mkdir()
        (main / "settings.json").write_text(json.dumps(
            {"enabledPlugins": {"x@retinue": True}, "extraKnownMarketplaces": {"retinue": {}},
             "disableClaudeAiConnectors": True}))
        cfg = d / "remote" / "config"
        cfg.mkdir(parents=True)
        (cfg / ".claude.json").write_text(json.dumps(
            {"userID": "keep", "projects": {"/workspace": {"allowedTools": ["Bash"]}}}))
        (cfg / "settings.json").write_text(json.dumps(
            {"own": 1, "enabledPlugins": {"old@retinue": True}}))
        changes = crg.prepare_config_dir(cfg, Path("/workspace"), main)
        assert set(changes) == {".claude.json", "settings.json", "plugins", "skills"}, changes
        state = json.loads((cfg / ".claude.json").read_text())
        assert state["remoteDialogSeen"] is True and state["hasCompletedOnboarding"] is True
        assert state["userID"] == "keep"
        assert state["projects"]["/workspace"] == {"allowedTools": ["Bash"],
                                                   "hasTrustDialogAccepted": True}
        settings = json.loads((cfg / "settings.json").read_text())
        # The agents' connector switch is not inherited: connectors are on here.
        assert settings == {"own": 1, "enabledPlugins": {"x@retinue": True},
                            "extraKnownMarketplaces": {"retinue": {}},
                            "disableClaudeAiConnectors": False}, settings
        assert (cfg / "plugins").resolve() == (main / "plugins").resolve()
        assert oct((cfg / ".claude.json").stat().st_mode & 0o777) == "0o600"
        assert crg.prepare_config_dir(cfg, Path("/workspace"), main) == []
        # A fresh dir, no main settings: seeded all the same.
        fresh = d / "fresh"
        assert crg.prepare_config_dir(fresh, Path("/workspace"), d / "none") == [".claude.json"]
    print("ok: config dir seeded for an unattended start, idempotently")


# ── credential guard ─────────────────────────────────────────────────────────

def test_credential_guard():
    with tempfile.TemporaryDirectory() as d:
        cred = Path(d) / ".credentials.json"
        bak = Path(d) / ".credentials.json.bak"
        marker = Path(d) / ".credentials.json.restored-expiry"
        _creds(cred, refresh="rt-1", expires_at=1000)
        g = crg.CredentialGuard(cred, cleared_ticks=3)
        assert g.startup() is None and bak.read_bytes() == cred.read_bytes()
        cred.write_text("{}")  # Claude Code cleared it
        assert [g.tick(), g.tick()] == [None, None], "short gaps are not a clear"
        assert g.tick() == "restored"
        assert json.loads(cred.read_text())["claudeAiOauth"]["refreshToken"] == "rt-1"
        assert marker.read_text().strip() == "1000"
        assert ca.credential_status(cred_file=cred)["state"] in ("ok", "stale")
        # Cleared again, the same backup: rejected once, never restored again.
        cred.write_text("{}")
        results = [g.tick() for _ in range(8)]
        assert results.count("rejected") == 1 and "restored" not in results, results
        st = ca.credential_status(cred_file=cred)
        assert st["state"] == "needs_login" and st["backup_rejected"], st
        # A new sign-in: backed up, marker cleared once its expiry differs.
        _creds(cred, refresh="rt-2", expires_at=2000)
        assert g.tick() is None
        assert not marker.exists()
        assert json.loads(bak.read_text())["claudeAiOauth"]["refreshToken"] == "rt-2"
        # Start with a cleared file and a good backup: restored before the start.
        cred.write_text("")
        g2 = crg.CredentialGuard(cred)
        assert g2.startup() == "restored" and crg._refresh_token(cred) == "rt-2"
    print("ok: credential guard follows the entrypoint watcher's protocol")


# ── supervisor ───────────────────────────────────────────────────────────────

class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class _Popen:
    """Records the call and runs a harmless real process in its place."""

    def __init__(self):
        self.calls = []
        self.exit_at_once = False

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        code = "pass" if self.exit_at_once else "import time; time.sleep(60)"
        kwargs = dict(kwargs)
        kwargs.pop("env", None)
        kwargs["cwd"] = None
        return subprocess.Popen([sys.executable, "-c", code], **kwargs)


def _supervisor(tmp: Path):
    settings = {"name": "Retinue", "capacity": 4, "permission_mode": "acceptEdits",
                "token": "t", "port": 0, "config_dir": tmp / "config",
                "workdir": tmp, "main_config_dir": tmp / "main"}
    popen = _Popen()
    clock = _Clock()
    sup = crg.Supervisor(settings, environ={"PATH": "/usr/bin", "NO_PROXY": "localhost"},
                         popen=popen, clock=clock, claude_bin="claude",
                         log_file=tmp / "tty.log", refresh=lambda: {"action": "fresh"},
                         fetch_profile=lambda token: PROFILE)
    return sup, popen, clock


def _wait_exit(sup):
    for _ in range(100):
        if sup.proc.poll() is not None:
            return
        time.sleep(0.05)
    raise AssertionError("child did not exit")


def test_supervisor_lifecycle():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        sup, popen, clock = _supervisor(tmp)
        try:
            # No sign-in: idle, and /health says why.
            sup.tick()
            assert popen.calls == [] and sup.blocked == "no sign-in"
            h = sup.health()
            assert h["running"] is False and h["blocked"] == "no sign-in" and h["ok"]
            # Signed in: started, in the workdir, its own process group, with
            # the remote config dir, and the config seeded.
            _creds(tmp / "config" / ".credentials.json")
            sup.tick()
            assert len(popen.calls) == 1 and sup.running() and sup.blocked is None
            cmd, kw = popen.calls[0]
            assert cmd[0] == "script" and "remote-control" in cmd[4]
            assert kw["cwd"] == str(tmp) and kw["start_new_session"] is True
            assert kw["stdin"] == subprocess.PIPE
            assert kw["env"]["CLAUDE_CONFIG_DIR"] == str(tmp / "config")
            assert "api.anthropic.com" in kw["env"]["NO_PROXY"]
            state = json.loads((tmp / "config" / ".claude.json").read_text())
            assert state["remoteDialogSeen"]
            assert state["oauthAccount"]["organizationUuid"] == "org"
            sup.tick()
            assert len(popen.calls) == 1, "a running server is left alone"
            # Restart on request.
            sup.request_restart("test")
            sup.tick()
            assert len(popen.calls) == 2 and sup.running() and sup.restarts == 1
            # A newly installed sign-in restarts it, without any request.
            stamp = ca.signin_stamp(tmp / "config" / ".credentials.json")
            stamp.write_text("x")
            future = time.time() + 5
            os.utime(stamp, (future, future))
            sup.tick()
            assert len(popen.calls) == 3 and sup.restarts == 2
            sup.tick()
            assert len(popen.calls) == 3, "a stamp is acted on once, even one dated ahead"
            # The server exits: backoff 5 s, then 10 s.
            popen.exit_at_once = True
            sup._stop("test")
            sup.proc = popen(["x"], stdin=subprocess.PIPE, start_new_session=True)
            sup.started_at = clock.t
            _wait_exit(sup)
            sup.tick()
            assert sup.last_exit and sup.last_exit["code"] == 0 and sup.proc is None
            assert sup.next_start == clock.t + 5
            clock.t += 5
            sup.tick()
            n = len(popen.calls)
            _wait_exit(sup)
            sup.tick()
            assert sup.next_start == clock.t + 10, (sup.next_start, clock.t)
            clock.t += 10
            sup.tick()
            assert len(popen.calls) == n + 1
            popen.exit_at_once = False
            _wait_exit(sup)
            clock.t += 3600
            sup.tick()  # exit noticed, backoff
            clock.t += 3600
            sup.tick()  # started again
            assert sup.running()
            # The sign-in is gone (no file, no backup): stopped and idle.
            for name in (".credentials.json", ".credentials.json.bak"):
                (tmp / "config" / name).unlink()
            sup.tick()
            assert not sup.running() and sup.blocked == "no sign-in"
        finally:
            sup.stop()
    print("ok: supervisor idles, starts, backs off, restarts on request and new sign-in")


# ── control API ──────────────────────────────────────────────────────────────

def _call(port, method, path, token=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Content-Length": "0"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    try:
        conn.request(method, path, headers=headers)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"{}")
    finally:
        conn.close()


def test_control_api_requires_the_token():
    with tempfile.TemporaryDirectory() as d:
        sup, _popen, _clock = _supervisor(Path(d))
        server = crg.serve(sup, "s3cret", 0)
        port = server.server_address[1]
        try:
            for method, path in (("GET", "/health"), ("POST", "/restart")):
                for token in (None, "", "wrong", "s3cret "):
                    status, _ = _call(port, method, path, token)
                    assert status == 401, (method, path, token, status)
            assert sup.restart_requested is None, "a refused restart changed nothing"
            status, body = _call(port, "GET", "/health", "s3cret")
            assert status == 200 and body["capacity"] == 4 and body["name"] == "Retinue"
            status, body = _call(port, "POST", "/restart", "s3cret")
            assert status == 200 and body == {"ok": True}
            assert sup.restart_requested
            assert _call(port, "GET", "/other", "s3cret")[0] == 404
            assert server.server_address[0] == "127.0.0.1"
        finally:
            server.shutdown()
    print("ok: /health and /restart answer 401 without the right token")


def test_main_refuses_without_token_and_exits_when_off():
    saved = {k: os.environ.pop(k, None) for k in
             ("CLAUDE_REMOTE_GATEWAY_ENABLED", "CLAUDE_REMOTE_GATEWAY_TOKEN")}
    try:
        assert crg.main() == 0, "not enabled: nothing to do"
        os.environ["CLAUDE_REMOTE_GATEWAY_ENABLED"] = "true"
        os.environ["CLAUDE_REMOTE_GATEWAY_TOKEN"] = "  "
        assert crg.main() == 1, "enabled without a token: refuses to serve"
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
    print("ok: the gateway never serves an unauthenticated control API")


# ── wiring ───────────────────────────────────────────────────────────────────

def test_wiring():
    entry = (SCRIPTS_DIR / "entrypoint.sh").read_text(encoding="utf-8")
    start = entry.index("python3 /workspace/scripts/claude-remote-gateway.py &")
    web = entry.index("python3 /workspace/scripts/web-gateway.py &")
    assert start < web, "token minted and gateway forked before the web gateway"
    block = entry[entry.rindex('case "${CLAUDE_REMOTE_GATEWAY_ENABLED:-}" in', 0, start):start]
    assert "export CLAUDE_REMOTE_GATEWAY_TOKEN" in block and "token_hex" in block
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    retinue = compose[compose.index("\n  retinue:"):compose.index("\n  litellm:")]
    for name in ("CLAUDE_REMOTE_GATEWAY_ENABLED", "CLAUDE_REMOTE_GATEWAY_NAME",
                 "CLAUDE_REMOTE_GATEWAY_CAPACITY", "CLAUDE_REMOTE_GATEWAY_PERMISSION_MODE",
                 "CLAUDE_REMOTE_GATEWAY_PORT", "CLAUDE_REMOTE_GATEWAY_TOKEN",
                 "CLAUDE_REMOTE_CONFIG_DIR", "CLAUDE_OAUTH_PROFILE_URL"):
        assert f"      - {name}\n" in retinue, name
    assert "    hostname: ${RETINUE_HOSTNAME:-retinue}\n" in retinue
    # claude.ai connectors: off for the agents via the main config dir's user
    # settings (set before any session is forked), never in the project
    # settings, which remote sessions share and could not override.
    project = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert "disableClaudeAiConnectors" not in project
    switch = entry.index('data["disableClaudeAiConnectors"] = True')
    assert switch < start and switch < web
    print("ok: entrypoint and compose wire the gateway into the retinue container")


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - report and continue
            failed += 1
            import traceback
            traceback.print_exc()
            print(f"FAIL {test.__name__}: {exc!r}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
