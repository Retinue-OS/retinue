#!/usr/bin/env python3
"""The Claude Code remote gateway: Remote Control sessions with the full
Retinue context, on a Claude sign-in of their own.

Started by the entrypoint beside the web gateway when the deployment sets
CLAUDE_REMOTE_GATEWAY_ENABLED=true (docs/claude-auth.md, "The second
sign-in"). It supervises one process,

    claude remote-control --name <name> \\
        --remote-control-session-name-prefix <name> --spawn same-dir \\
        --capacity <N> --permission-mode <mode>

run from /workspace under a pty (`script`), so the Claude app and
claude.ai/code list this deployment as a server on which the owner starts up
to N sessions at a time. Each session is a child of that process, in the same
/workspace with the same CLAUDE.md, plugins and chambers as every agent.

Why it runs in the retinue container and not as a compose service of its own:
a session here is meant to work like the main session, and what it needs is
bound to this container. The backend tokens the dashboard scripts present
(CONVERSATION_BACKEND_TOKEN, EMAIL_BACKEND_TOKEN) are minted by the
entrypoint at start; those scripts address the web gateway on localhost; the
git-serialize locks that keep parallel agents from racing on the chambers are
per container; and the web gateway tells an in-container caller from the
reverse proxy by its loopback peer address, so a session calling it from
another container would be taken for the user's browser.

What this process does differently from every other Claude process here:

- **Its own sign-in.** CLAUDE_CONFIG_DIR is the remote config dir
  (claude_auth.remote_config_dir(), default /root/.retinue/claude-remote/
  config), never /root/.claude: a long-lived remote-control server rotates its
  token family, and on the shared file it would sooner or later rotate every
  agent out (docs/claude-auth.md, mechanisms 2 and 3). The sign-in is made on
  /claude-auth (second card). Until one exists the gateway idles and its
  /health says "no sign-in".
- **Straight to api.anthropic.com.** Remote Control is served there only, so
  every ANTHROPIC_* variable (base URL, key, auth token, headers, model and
  family pins — all of them describe the Claude-compatible gateway) is
  dropped, as are the per-session variables a parent Claude process may have
  left behind. The rest is the session allowlist (scripts/session_env.py),
  like every session the framework spawns.
- **Around the egress audit.** The audit proxy holds back the event stream
  Remote Control receives its messages on, so NO_PROXY/no_proxy gain
  api.anthropic.com, claude.ai, .anthropic.com and .claude.ai — for this
  process tree only (SECURITY.md).
- **Enabled once, by seed.** A fresh config dir makes Claude Code ask
  "Enable Remote Control? (y/n)" and exit when nobody answers; the answer is
  recorded as `remoteDialogSeen` in <config dir>/.claude.json, which is
  seeded here before every start, together with the folder trust for
  /workspace and the finished onboarding. The plugins and skills directories
  are the main config dir's (symlinks), and its settings.json (enabled
  plugins, the marketplace) is merged in before every start.

Supervision: a server that exits is started again with backoff (5 s doubling
to 5 min; reset after 10 min of uptime). A credential guard ports the
entrypoint watcher's protocol to the remote file: every valid write is
backed up to .credentials.json.bak, a file cleared for ~15 s is restored from
that backup and the server restarted, and the `.restored-expiry` marker stops
a rejected backup from looping — so claude_auth.credential_status() reads the
remote file exactly as it reads the main one. A sign-in installed on
/claude-auth (claude_auth.note_signin) restarts the server even when the web
gateway's restart request never arrives: the old process would otherwise
refresh with the old family and write it back over the new sign-in.

Control API, on loopback only (CLAUDE_REMOTE_GATEWAY_PORT, default 8790) and
behind CLAUDE_REMOTE_GATEWAY_TOKEN on every request — the gateway refuses to
start without one (the entrypoint mints it when the deployment sets none;
scripts/session_env.py keeps it out of every session):

    GET  /health    {"ok", "running", "pid", "blocked", "name", "capacity",
                     "sessions", "restarts", "last_exit", "signin_state"}
    POST /restart   restart the server now (open remote sessions end)

Settings, all optional: CLAUDE_REMOTE_GATEWAY_NAME (the server's name in the
app, default the instance's display name: "Retinue", or "Retinue (<name>)"
when the instance is named, scripts/instance_branding.py), CLAUDE_REMOTE_GATEWAY_CAPACITY (default 8),
CLAUDE_REMOTE_GATEWAY_PERMISSION_MODE (default acceptEdits),
CLAUDE_REMOTE_CONFIG_DIR, CLAUDE_REMOTE_GATEWAY_PORT.
"""
from __future__ import annotations

import hmac
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_auth  # noqa: E402
import instance_branding  # noqa: E402
import session_env  # noqa: E402

LOG = "[claude-remote-gateway]"

WORKDIR_DEFAULT = "/workspace"
NAME_DEFAULT = "Retinue"
CAPACITY_DEFAULT = 8
PERMISSION_MODE_DEFAULT = "acceptEdits"
# The modes `claude --permission-mode` accepts; anything else would make the
# server exit at once and the supervisor loop on it.
PERMISSION_MODES = ("acceptEdits", "auto", "bypassPermissions", "default",
                    "dontAsk", "plan")

# Dropped from the server's environment on top of the session allowlist.
# ANTHROPIC_* as a whole: base URL, key, auth token, custom headers, model and
# the family pins all describe the Claude-compatible gateway, and Remote
# Control only works with an OAuth sign-in straight to api.anthropic.com.
STRIP_PREFIXES = ("ANTHROPIC_",)
STRIP_NAMES = frozenset({
    # Left behind by a parent Claude process; a server that inherits them
    # takes itself for a child session.
    "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_EFFORT",
    # A dashboard turn's thread: no remote session answers one.
    "RETINUE_THREAD_ID",
    # Would point claude_auth at the main sign-in's file from inside a
    # session that runs on the remote one.
    "CLAUDE_CRED_FILE",
    # The control token (session_env excludes it already; kept here so the
    # guarantee does not hang on one list).
    "CLAUDE_REMOTE_GATEWAY_TOKEN",
})
# The audit proxy buffers Remote Control's inbound event stream.
NO_PROXY_HOSTS = ("api.anthropic.com", "claude.ai", ".anthropic.com", ".claude.ai")

# Supervision timing (seconds).
TICK_SECONDS = 3.0
BACKOFF_FIRST = 5.0
BACKOFF_MAX = 300.0
STABLE_UPTIME = 600.0
STOP_GRACE = 10.0
# Consecutive ticks with a cleared credential file before the guard restores
# the backup: Claude Code's own atomic refresh writes leave short gaps.
CLEARED_TICKS = 5


def _log(msg: str) -> None:
    print(f"{LOG} {msg}", flush=True)


def _env_int(env, name: str, default: int, low: int, high: int) -> int:
    raw = (env.get(name, "") or "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        _log(f"{name}={raw!r} is not a number; using {default}")
        return default
    if not low <= value <= high:
        _log(f"{name}={value} is outside {low}..{high}; using {default}")
        return default
    return value


def default_name() -> str:
    """The server's name when CLAUDE_REMOTE_GATEWAY_NAME sets none: the
    instance's display name ("Retinue", or "Retinue (Hedgehog)" when the
    dashboard's Settings › Instance or RETINUE_INSTANCE_NAME names one), so
    two instances on one account are told apart in the Claude app."""
    try:
        return instance_branding.display_name() or NAME_DEFAULT
    except Exception as exc:  # noqa: BLE001 - a name is never worth a crash
        _log(f"instance name unreadable ({exc}); using {NAME_DEFAULT!r}")
        return NAME_DEFAULT


def load_settings(environ=None) -> dict:
    env = os.environ if environ is None else environ
    mode = (env.get("CLAUDE_REMOTE_GATEWAY_PERMISSION_MODE", "") or "").strip() \
        or PERMISSION_MODE_DEFAULT
    if mode not in PERMISSION_MODES:
        _log(f"CLAUDE_REMOTE_GATEWAY_PERMISSION_MODE={mode!r} is not a permission "
             f"mode; using {PERMISSION_MODE_DEFAULT}")
        mode = PERMISSION_MODE_DEFAULT
    return {
        "name": (env.get("CLAUDE_REMOTE_GATEWAY_NAME", "") or "").strip() or default_name(),
        "capacity": _env_int(env, "CLAUDE_REMOTE_GATEWAY_CAPACITY", CAPACITY_DEFAULT, 1, 64),
        "permission_mode": mode,
        "token": (env.get("CLAUDE_REMOTE_GATEWAY_TOKEN", "") or "").strip(),
        "port": claude_auth.remote_gateway_port(),
        "config_dir": claude_auth.remote_config_dir(),
        "workdir": Path(WORKDIR_DEFAULT),
        "main_config_dir": Path.home() / ".claude",
    }


# ── The server's environment and command ─────────────────────────────────────

def _merge_no_proxy(value: str | None) -> str:
    parts = [p.strip() for p in (value or "").split(",") if p.strip()]
    for host in NO_PROXY_HOSTS:
        if host not in parts:
            parts.append(host)
    return ",".join(parts)


def build_env(source, config_dir: Path) -> dict[str, str]:
    """The remote-control server's environment: the session allowlist, minus
    the model-gateway and per-session variables, on the remote config dir,
    with the Anthropic hosts outside the audit proxy."""
    env = session_env.build(source)
    for name in list(env):
        if name in STRIP_NAMES or name.startswith(STRIP_PREFIXES):
            del env[name]
    env["CLAUDE_CONFIG_DIR"] = str(config_dir)
    no_proxy = _merge_no_proxy(source.get("NO_PROXY") or source.get("no_proxy"))
    env["NO_PROXY"] = no_proxy
    env["no_proxy"] = no_proxy
    # The pty `script` opens needs a terminal type; a daemon may have none.
    env.setdefault("TERM", "xterm-256color")
    return env


def server_command(settings: dict, claude_bin: str = "claude") -> list[str]:
    # The name doubles as the prefix of the names Claude Code gives the
    # sessions started on this server (its default is the hostname — a
    # container id here).
    return [claude_bin, "remote-control",
            "--name", settings["name"],
            "--remote-control-session-name-prefix", settings["name"],
            "--spawn", "same-dir",
            "--capacity", str(settings["capacity"]),
            "--permission-mode", settings["permission_mode"]]


def pty_command(cmd: list[str], log_file: Path) -> list[str]:
    """Remote Control wants a terminal; `script` gives it one and keeps a
    transcript of the server's screen (its status, never a session's
    conversation) for diagnosis. `-e` makes `script` exit with the server's
    own code; without it every exit reads as 0 and /health hides a crash."""
    return ["script", "-q", "-e", "-c", shlex.join(cmd), str(log_file)]


# ── The config dir ───────────────────────────────────────────────────────────

def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def prepare_config_dir(config_dir: Path, workdir: Path, main_config_dir: Path) -> list[str]:
    """Make the remote config dir ready for an unattended start. Idempotent;
    returns what it changed. Only ever called while the server is stopped —
    Claude Code rewrites .claude.json while it runs.

    - .claude.json: `remoteDialogSeen` (the recorded answer to "Enable Remote
      Control? (y/n)"), the folder trust for the workdir and the finished
      onboarding — the three questions an unattended start cannot answer.
      Anything else in the file is Claude Code's and stays.
    - settings.json: the main config dir's settings (enabled plugins, the
      marketplace) merged over the remote one's, so a plugin the entrypoint
      enables for the agents is enabled here too — except
      `disableClaudeAiConnectors`, always false here: the claude.ai account
      connectors are on in remote sessions.
    - plugins/, skills/: symlinks to the main config dir's, so the plugin
      cache the entrypoint maintains is shared, not duplicated.
    """
    changes: list[str] = []
    config_dir.mkdir(parents=True, exist_ok=True)
    try:
        config_dir.chmod(0o700)
    except OSError:
        pass

    state_path = config_dir / ".claude.json"
    state = _read_json(state_path) or {}
    before = json.dumps(state, sort_keys=True)
    state["remoteDialogSeen"] = True
    state["hasCompletedOnboarding"] = True
    projects = state.get("projects")
    if not isinstance(projects, dict):
        projects = {}
    project = projects.get(str(workdir))
    if not isinstance(project, dict):
        project = {}
    project["hasTrustDialogAccepted"] = True
    projects[str(workdir)] = project
    state["projects"] = projects
    if json.dumps(state, sort_keys=True) != before:
        _write_json(state_path, state)
        changes.append(".claude.json")

    main_settings = _read_json(main_config_dir / "settings.json")
    if main_settings:
        settings_path = config_dir / "settings.json"
        current = _read_json(settings_path) or {}
        merged = {**current, **main_settings}
        # The agents' sessions keep claude.ai connectors off (entrypoint);
        # remote sessions are interactive, the owner approves each tool call,
        # so the connectors of the claude.ai account are offered here.
        merged["disableClaudeAiConnectors"] = False
        if merged != current:
            _write_json(settings_path, merged)
            changes.append("settings.json")

    for sub in ("plugins", "skills"):
        target = main_config_dir / sub
        link = config_dir / sub
        if link.is_symlink() or link.exists() or not target.is_dir():
            continue
        try:
            link.symlink_to(target)
            changes.append(sub)
        except OSError as exc:
            _log(f"could not link {link} -> {target}: {exc}")
    return changes


# ── The account profile ──────────────────────────────────────────────────────

PROFILE_URL = os.environ.get("CLAUDE_OAUTH_PROFILE_URL", "") \
    or "https://api.anthropic.com/api/oauth/profile"
# The fetch runs under the supervisor's lock, which /health waits on, so it
# gets a shorter leash than the sign-in flow's calls.
PROFILE_TIMEOUT = min(claude_auth.HTTP_TIMEOUT, 10.0)
# Which sign-in the recorded profile belongs to: the content of that sign-in's
# stamp (claude_auth.note_signin), kept beside .claude.json.
PROFILE_SIGNIN_FILE = ".retinue-profile-signin"

# /api/oauth/profile's fields → Claude Code's `oauthAccount` keys in
# .claude.json (as Claude Code 2.1.337 writes them after its own fetch).
_ACCOUNT_KEYS = {"uuid": "accountUuid", "email": "emailAddress",
                 "display_name": "displayName", "full_name": "fullName",
                 "created_at": "accountCreatedAt"}
_ORG_KEYS = {"uuid": "organizationUuid", "name": "organizationName",
             "organization_type": "organizationType",
             "billing_type": "billingType",
             "rate_limit_tier": "organizationRateLimitTier",
             "seat_tier": "seatTier",
             "has_extra_usage_enabled": "hasExtraUsageEnabled",
             "subscription_created_at": "subscriptionCreatedAt",
             "cc_onboarding_flags": "ccOnboardingFlags",
             "claude_code_trial_ends_at": "claudeCodeTrialEndsAt",
             "claude_code_trial_duration_days": "claudeCodeTrialDurationDays",
             "plan_display_name": "planDisplayName"}


def oauth_account(profile: dict, now_ms: int) -> dict | None:
    """The `oauthAccount` block for a /api/oauth/profile answer, or None when
    the answer names no organization."""
    account = profile.get("account") if isinstance(profile.get("account"), dict) else {}
    org = profile.get("organization") if isinstance(profile.get("organization"), dict) else {}
    if not org.get("uuid"):
        return None
    block = {dst: account[src] for src, dst in _ACCOUNT_KEYS.items() if src in account}
    block.update({dst: org[src] for src, dst in _ORG_KEYS.items() if src in org})
    block["profileFetchedAt"] = now_ms
    return block


def _fetch_profile(access_token: str) -> dict:
    req = urllib.request.Request(PROFILE_URL, headers={
        "Authorization": f"Bearer {access_token}",
        "anthropic-beta": "oauth-2025-04-20",
        "Content-Type": "application/json",
        "User-Agent": claude_auth.user_agent()})
    with urllib.request.urlopen(req, timeout=PROFILE_TIMEOUT) as resp:
        data = json.load(resp)
    return data if isinstance(data, dict) else {}


def _signin_id(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def ensure_account(config_dir: Path, fetch=_fetch_profile, now=time.time) -> str | None:
    """Record the signed-in account's organization in .claude.json when it is
    missing, or when it was recorded for an earlier sign-in. Returns what
    happened, or None when nothing was needed.

    `claude remote-control` refuses to start without it ("Unable to determine
    your organization for Remote Control eligibility"), and only Claude Code's
    own login flow — or a first model turn — fetches it; the browser sign-in
    on /claude-auth installs the tokens alone, and leaves .claude.json as it
    was. So a sign-in as another account or organization would pair the new
    token with the previous account's block: the block is fetched again
    whenever the sign-in's stamp is not the one it was recorded for (once,
    too, for a block recorded before this was tracked). Only ever called
    while the server is stopped, like prepare_config_dir."""
    state_path = config_dir / ".claude.json"
    state = _read_json(state_path) or {}
    current = state.get("oauthAccount")
    present = isinstance(current, dict) and bool(current.get("organizationUuid"))
    marker = config_dir / PROFILE_SIGNIN_FILE
    signin = _signin_id(claude_auth.signin_stamp(config_dir / ".credentials.json"))
    if present and signin == _signin_id(marker):
        return None
    creds = _read_json(config_dir / ".credentials.json") or {}
    token = (creds.get("claudeAiOauth") or {}).get("accessToken")
    if not token:
        return None
    # A failed fetch keeps a block already there: the same account in the
    # common case, and the next start tries again.
    kept = "; keeping the recorded one" if present else ""
    try:
        block = oauth_account(fetch(token), int(now() * 1000))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return f"profile fetch failed: {exc}{kept}"
    if block is None:
        if present:
            # A definite answer, unlike a failed fetch: the block on record
            # is another sign-in's, and the server must not run on it.
            del state["oauthAccount"]
            _write_json(state_path, state)
            return "profile names no organization; dropped the previous sign-in's"
        return "profile names no organization"
    state["oauthAccount"] = block
    _write_json(state_path, state)
    try:
        marker.write_text(signin + "\n", encoding="utf-8")
    except OSError as exc:
        _log(f"could not note the profile's sign-in: {exc}")
    return "account profile refreshed for the new sign-in" if present \
        else "account profile recorded"


# ── The credential guard ─────────────────────────────────────────────────────

def _refresh_token(path: Path) -> str:
    block = claude_auth.oauth_block(_read_json(path))
    return str(block.get("refreshToken") or "") if block else ""


def _expiry(path: Path) -> str:
    block = claude_auth.oauth_block(_read_json(path))
    if not block:
        return ""
    value = str(block.get("expiresAt") or "")
    return "" if value in ("", "0") else value


class CredentialGuard:
    """The entrypoint's credential watcher (scripts/entrypoint.sh,
    _start_credential_watcher), for the remote sign-in's file.

    ``tick()`` returns "restored" when it put the backup back (the server must
    restart on it), "rejected" once when the backup it would restore was
    already tried, else None.
    """

    def __init__(self, cred_file: Path, cleared_ticks: int = CLEARED_TICKS):
        self.cred = Path(cred_file)
        self.bak = self.cred.with_name(self.cred.name + ".bak")
        self.marker = self.cred.with_name(self.cred.name + ".restored-expiry")
        self.cleared_ticks = cleared_ticks
        self.empty = 0
        self.gave_up = False
        self.last_expiry = _expiry(self.cred)

    def startup(self) -> str | None:
        """Before the first server start: back a valid file up, or put a
        cleared one back from its backup (the entrypoint does the same)."""
        if _refresh_token(self.cred):
            self._backup()
            return None
        if _refresh_token(self.bak) and not self._backup_rejected():
            shutil.copy2(self.bak, self.cred)
            os.chmod(self.cred, 0o600)
            _log("remote credentials restored from backup at start")
            return "restored"
        return None

    def _backup_rejected(self) -> bool:
        try:
            tried = self.marker.read_text(encoding="utf-8").strip()
        except OSError:
            return False
        return tried != "" and tried == _expiry(self.bak)

    def _backup(self) -> None:
        try:
            if self.bak.exists() and self.bak.read_bytes() == self.cred.read_bytes():
                return
            shutil.copy2(self.cred, self.bak)
            os.chmod(self.bak, 0o600)
        except OSError as exc:
            _log(f"could not back the remote credentials up: {exc}")

    def tick(self) -> str | None:
        if _refresh_token(self.cred):
            self._backup()
            expiry = _expiry(self.cred)
            if expiry and expiry != self.last_expiry:
                # A refresh succeeded: whatever backup was tried before is
                # history.
                self.marker.unlink(missing_ok=True)
                self.last_expiry = expiry
            self.empty = 0
            self.gave_up = False
            return None
        self.empty += 1
        if self.empty < self.cleared_ticks or self.gave_up or not _refresh_token(self.bak):
            return None
        if self._backup_rejected():
            self.gave_up = True
            _log("the remote sign-in's backup was already restored and rejected — "
                 "sign in again on /claude-auth (remote card)")
            return "rejected"
        shutil.copy2(self.bak, self.cred)
        os.chmod(self.cred, 0o600)
        self.marker.write_text(_expiry(self.bak) + "\n", encoding="utf-8")
        self.empty = 0
        _log("remote credentials were cleared — restored from backup, restarting the server")
        return "restored"


# ── The supervisor ───────────────────────────────────────────────────────────

def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def count_sessions(config_dir: Path) -> int:
    """Live sessions on this sign-in: Claude Code keeps one
    <config dir>/sessions/<pid>.json per running session process."""
    count = 0
    for path in (config_dir / "sessions").glob("*.json"):
        try:
            pid = int(path.stem)
        except ValueError:
            continue
        if _pid_alive(pid):
            count += 1
    return count


class Supervisor:
    """Runs and restarts the remote-control server. ``tick()`` is one step of
    the loop and does all the work, so tests drive it with a fake popen and
    a fake clock."""

    def __init__(self, settings: dict, environ=None, popen=subprocess.Popen,
                 clock=time.monotonic, wall=time.time, claude_bin: str | None = None,
                 log_file: Path | None = None, refresh=None, fetch_profile=None):
        self.settings = settings
        self.environ = os.environ if environ is None else environ
        self.popen = popen
        self.clock = clock
        self.wall = wall
        self.claude_bin = claude_bin or shutil.which("claude") or "/usr/bin/claude"
        self.config_dir = Path(settings["config_dir"])
        self.cred_file = self.config_dir / ".credentials.json"
        self.log_file = log_file or self.config_dir.parent / "server-tty.log"
        self.refresh = refresh if refresh is not None else (
            lambda: claude_auth.ensure_fresh_credentials(
                cred_file=self.cred_file, signin=claude_auth.REMOTE_SIGNIN, log=_log))
        self.fetch_profile = fetch_profile or _fetch_profile
        self.guard = CredentialGuard(self.cred_file)
        self.lock = threading.RLock()
        self.proc = None
        self.started_at = 0.0       # monotonic
        self.started_wall = 0.0     # for the sign-in stamp
        self.stamp_seen = 0.0       # the newest stamp already acted on
        self.failures = 0
        self.next_start = 0.0
        self.restarts = 0
        self.last_exit: dict | None = None
        self.blocked: str | None = None
        self.signin_state: str | None = None
        self.restart_requested: str | None = None
        self._started_up = False

    # -- state -----------------------------------------------------------
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def health(self) -> dict:
        with self.lock:
            running = self.running()
            return {
                "ok": True,
                "running": running,
                "pid": self.proc.pid if running else None,
                "blocked": self.blocked,
                "name": self.settings["name"],
                "capacity": self.settings["capacity"],
                "sessions": count_sessions(self.config_dir) if running else 0,
                "restarts": self.restarts,
                "last_exit": self.last_exit,
                "signin_state": self.signin_state,
            }

    def request_restart(self, reason: str) -> None:
        # No lock: a tick may hold it for the seconds a stop takes, and the
        # caller (the web gateway, 3 s timeout) must not wait on that. One
        # attribute store is atomic; the next tick picks it up.
        self.restart_requested = reason

    # -- process control -------------------------------------------------
    def _start(self) -> None:
        changes = prepare_config_dir(self.config_dir, self.settings["workdir"],
                                     self.settings["main_config_dir"])
        if changes:
            _log(f"config dir prepared: {', '.join(changes)}")
        try:
            outcome = self.refresh()
            if outcome.get("action") not in ("fresh", "adopted", "refreshed"):
                _log(f"pre-start refresh: {outcome.get('action')} "
                     f"{outcome.get('reason') or ''}".rstrip())
        except Exception as exc:  # noqa: BLE001 - the server refreshes on its own
            _log(f"pre-start refresh failed: {exc}")
        # After the refresh, so the profile is fetched with a live token.
        account = ensure_account(self.config_dir, fetch=self.fetch_profile)
        if account:
            _log(account)
        cmd = pty_command(server_command(self.settings, self.claude_bin), self.log_file)
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        # stdin stays an open pipe nobody writes to: the server reads its
        # terminal, and an EOF there would end it.
        self.proc = self.popen(cmd, cwd=str(self.settings["workdir"]),
                               env=build_env(self.environ, self.config_dir),
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
        self.started_at = self.clock()
        self.started_wall = self.wall()
        _log(f"server started (pid {self.proc.pid}, name {self.settings['name']!r}, "
             f"capacity {self.settings['capacity']}, "
             f"permission mode {self.settings['permission_mode']})")

    def _stop(self, why: str) -> None:
        proc = self.proc
        if proc is None:
            return
        if proc.poll() is None:
            _log(f"stopping the server (pid {proc.pid}): {why}")
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                proc.terminate()
            try:
                proc.wait(timeout=STOP_GRACE)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
                proc.wait()
        self.proc = None

    def stop(self) -> None:
        with self.lock:
            self._stop("gateway shutting down")

    def _stamp_newer(self) -> bool:
        """Whether a sign-in was installed since the server started. Each
        stamp is acted on once, even one dated ahead by a skewed clock."""
        try:
            mtime = claude_auth.signin_stamp(self.cred_file).stat().st_mtime
        except OSError:
            return False
        if mtime > self.started_wall and mtime > self.stamp_seen:
            self.stamp_seen = mtime
            return True
        return False

    # -- one loop step ---------------------------------------------------
    def tick(self) -> None:
        with self.lock:
            now = self.clock()
            if not self._started_up:
                self._started_up = True
                self.guard.startup()
            restart_why = None
            if self.guard.tick() == "restored":
                restart_why = "credentials restored from backup"
            status = claude_auth.credential_status(cred_file=self.cred_file)
            self.signin_state = status.get("state")
            if status.get("state") == "needs_login":
                self.blocked = ("no sign-in" if not status.get("credentials_present")
                                and not status.get("backup_present")
                                else "sign-in needs renewal")
                if self.running():
                    self._stop(f"{self.blocked}: {status.get('reason')}")
                return
            self.blocked = None

            if self.restart_requested:
                restart_why = self.restart_requested
                self.restart_requested = None
            if (self.running() or self.started_wall) and self._stamp_newer():
                # Also out of a backoff wait: a new sign-in is worth a try now.
                restart_why = "a new sign-in was installed"

            if restart_why:
                if self.running():
                    self._stop(restart_why)
                self.restarts += 1
                self.failures = 0
                self.next_start = now
            elif self.proc is not None and self.proc.poll() is not None:
                code = self.proc.returncode
                uptime = now - self.started_at
                self.proc = None
                self.failures = 1 if uptime >= STABLE_UPTIME else self.failures + 1
                delay = min(BACKOFF_MAX, BACKOFF_FIRST * 2 ** (self.failures - 1))
                self.next_start = now + delay
                self.last_exit = {"code": code, "uptime": round(uptime, 1),
                                  "at": round(self.wall(), 3)}
                _log(f"server exited (code {code}) after {uptime:.0f}s; "
                     f"starting again in {delay:.0f}s")

            if self.proc is None and now >= self.next_start:
                try:
                    self._start()
                except OSError as exc:
                    self.proc = None
                    self.failures += 1
                    delay = min(BACKOFF_MAX, BACKOFF_FIRST * 2 ** (self.failures - 1))
                    self.next_start = now + delay
                    # Counts as a start for the sign-in stamp, or a stamp
                    # would retry it every tick.
                    self.started_wall = self.wall()
                    _log(f"could not start the server: {exc}; retrying in {delay:.0f}s")


# ── Control API ──────────────────────────────────────────────────────────────

def make_handler(supervisor: Supervisor, token: str):
    expected = ("Bearer " + token).encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = "claude-remote-gateway"

        def log_message(self, *args):
            pass

        def _reply(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self) -> bool:
            got = (self.headers.get("Authorization") or "").encode()
            if hmac.compare_digest(got, expected):
                return True
            self._reply(401, {"error": "unauthorized"})
            return False

        def do_GET(self):  # noqa: N802
            if not self._authorised():
                return
            if self.path.split("?", 1)[0] == "/health":
                self._reply(200, supervisor.health())
            else:
                self._reply(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(min(length, 65536))
            if not self._authorised():
                return
            if self.path.split("?", 1)[0] == "/restart":
                supervisor.request_restart("restart requested over the control API")
                self._reply(200, {"ok": True})
            else:
                self._reply(404, {"error": "not found"})

    return Handler


def serve(supervisor: Supervisor, token: str, port: int,
          host: str = "127.0.0.1") -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(supervisor, token))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> int:
    if not claude_auth.remote_gateway_configured():
        _log("CLAUDE_REMOTE_GATEWAY_ENABLED is not set — nothing to do, exiting")
        return 0
    settings = load_settings()
    if not settings["token"]:
        _log("CLAUDE_REMOTE_GATEWAY_TOKEN is empty — refusing to serve an "
             "unauthenticated control API, exiting")
        return 1
    if shutil.which("script") is None:
        _log("`script` (util-linux) is not installed — Remote Control needs a "
             "terminal; exiting")
        return 1
    supervisor = Supervisor(settings)
    serve(supervisor, settings["token"], settings["port"])
    _log(f"control API on 127.0.0.1:{settings['port']}; config dir "
         f"{settings['config_dir']}")

    stopping = threading.Event()

    def _terminate(signum, frame):  # noqa: ARG001
        stopping.set()

    signal.signal(signal.SIGTERM, _terminate)
    signal.signal(signal.SIGINT, _terminate)
    while not stopping.is_set():
        try:
            supervisor.tick()
        except Exception as exc:  # noqa: BLE001 - one bad tick must not end the gateway
            _log(f"tick failed: {exc}")
        stopping.wait(TICK_SECONDS)
    supervisor.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
