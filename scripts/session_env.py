#!/usr/bin/env python3
"""Environment for the `claude -p` sessions the framework spawns.

Every headless session the framework starts — dashboard turns, the transcript
cleanup and the presentation lint (scripts/web-gateway.py), scheduler prompt
jobs and the sessions the command jobs spawn themselves (scripts/scheduler.py,
agent-self-review.py, news-curate.py, inbox-sweep.py), Ask-Ara answers
(scripts/ara-mcp-server.py) — gets its environment from build() below, never
from a copy of the spawner's os.environ.

Why an allowlist and not a denylist
-----------------------------------
The spawning daemons (the web gateway, the scheduler, the MCP server) are
forked by the entrypoint before it scrubs anything, so they hold the whole
container environment: the mailbox passwords the gateway's IMAP/SMTP backend
needs, the model-gateway keys, whatever else a deployment's .env carried. A
child that inherits a copy of that environment inherits every secret in it
(retinue-os/retinue#15). A denylist — "strip EMAIL_PASS*, strip the API key" —
is what the entrypoint did for the main session, and it rots: every new secret
(a second mailbox, a new gateway's credential, a key added to .env for some
other service) leaks until someone remembers to extend the list, and nothing
fails when they forget. An allowlist names what a session needs; a new secret
is dropped by construction, and a forgotten *non*-secret fails loudly (the
script that reads it reports it unset), which is the failure mode to prefer.

What passes is data, in one place: exact names, name prefixes and name
suffixes below. Deployments whose chamber scripts read variables the framework
does not know about name them in RETINUE_SESSION_ENV_EXTRA (comma-separated;
a trailing `*` admits a prefix) instead of editing this file.

Nine per-session values are never inherited, whatever the source holds:
RETINUE_SESSION_MODEL (the model stamp scripts/memory.py records; a stale one
would mislabel a session), RETINUE_ESCALATE_FILE (Ara junior's escape hatch,
docs/model-routing.md), RETINUE_REPLY_ATTACHMENTS_FILE (the manifest a
dashboard-thread turn lists the files for its own reply in, docs/dashboard.md),
RETINUE_REPLY_SHELL_ACTIONS_FILE (its sibling for the shell actions — text to
type on the user's paired device — the reply carries, scripts/shell-type.py)
RETINUE_THREAD_ID (the thread a dashboard turn answers, which queued sends
are linked to, docs/messaging.md), RETINUE_ARRIVAL_TURN (the token that
tells the web gateway a chat-flags call comes from the arrival turn it was
minted for, docs/dashboard.md) and RETINUE_USER_TURN (its counterpart for a
dashboard thread's turn: the proof that a chat-flags call is on the user's
word), RETINUE_SHELL_HEALTH_SYNC and RETINUE_SHELL_HEALTH_SYNC_DIR (the
phone's health sync the user's message started, and where its record is,
for scripts/health-sync-wait.py) — the spawner sets them per spawn through
the `model`, `escalate_file`, `reply_attachments_file`,
`reply_shell_actions_file`, `thread_id`, `arrival_turn`, `user_turn`,
`shell_health_sync` and `shell_health_sync_dir` arguments, so a session another
session spawns through build() never carries its spawner's.

What this does NOT do: a session runs as the same uid as the daemons, so it can
still read a daemon's /proc/<pid>/environ. Keeping the secrets out of the
daemons' environments altogether (sidecars, a separate uid) is tracked
separately; this module only guarantees that no session *inherits* one.
"""
from __future__ import annotations

import os
import sys
from collections.abc import Mapping

# ── The allowlist ─────────────────────────────────────────────────────────────
# Kept as plain data so the tests (tests/test_session_env.py) and an operator
# reading this file see the same list. Comments say why a group is here, so a
# future entry can be judged by the same standard: a session needs it, and it
# is not a credential — capability tokens (which authorise a request to a
# framework service that then applies its own send policy) are deliberately in,
# credentials (which open a third-party account directly) are deliberately out.

SESSION_ENV_NAMES: frozenset[str] = frozenset({
    # Process basics: where the binaries, the Claude config (/root/.claude) and
    # the temp dir are, and how text is encoded. Claude Code will not start
    # without HOME and PATH.
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "HOSTNAME",
    "LANG", "LANGUAGE", "TERM", "TZ", "TMPDIR",
    # Egress-audit proxy and its CA (docker-compose.yml, the retinue service):
    # without these a session's HTTP traffic bypasses the audit or fails TLS
    # verification against the MITM certificates. Both spellings, since curl
    # and requests read the lower-case ones.
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "no_proxy", "all_proxy",
    "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    # Runtime knobs an operator may set for node (Claude Code runs on it).
    "NODE_OPTIONS",
    # Claude Code's documented switches that do not carry the CLAUDE_ prefix.
    "DISABLE_AUTOUPDATER", "DISABLE_TELEMETRY", "DISABLE_ERROR_REPORTING",
    "DISABLE_BUG_COMMAND", "DISABLE_COST_WARNINGS",
    "DISABLE_NON_ESSENTIAL_MODEL_CALLS", "DISABLE_PROMPT_CACHING",
    "MAX_THINKING_TOKENS", "MAX_MCP_OUTPUT_TOKENS", "API_TIMEOUT_MS",
    "MCP_TIMEOUT", "MCP_TOOL_TIMEOUT", "USE_BUILTIN_RIPGREP",
    "BASH_DEFAULT_TIMEOUT_MS", "BASH_MAX_TIMEOUT_MS", "BASH_MAX_OUTPUT_LENGTH",
    # Where the chambers are (scripts/memory.py, news-fetch.py, refresh.py,
    # triage_policy.py, recurring-projects.py, chamber refresh commands).
    "CHAMBERS_DIR", "CHAMBERS_MANIFEST", "CHAMBERS_ROOT", "CHAMBER_DIR",
    # Where the letterbox is (scripts/letterbox.py), for health-sync-wait.py,
    # which waits for an upload to be filed from it.
    "LETTERBOX_DIR",
    # Capability tokens and the in-container service URLs they authorise
    # against. A token lets a session *ask* a framework service (send this
    # mail, open this thread, file this news item); the service still applies
    # the send policy and holds the credential. That is the whole design of
    # the credential isolation (.env.example, "E-mail credential isolation").
    "EMAIL_BACKEND_TOKEN", "EMAIL_BACKEND_URL",
    "CONVERSATION_BACKEND_TOKEN", "CONVERSATION_BACKEND_URL",
    "CONVERSATION_BACKEND_TIMEOUT", "CONVERSATION_BASE_URL",
    "CONVERSATION_PUSH", "CHAT_DRAFT_BACKEND_URL", "SEND_APPROVAL_BASE_URL",
    "CHATS_INGEST_TOKEN", "CHATS_INGEST_URL",
    "UPDATER_TOKEN", "UPDATER_URL", "UPDATER_TIMEOUT",
    "WEB_GATEWAY_PORT",
    # The attention schedule's zone (scripts/attention_store.py), so
    # attention-week.py in a session names the same "today" as the gateway.
    # RETINUE_DISPLAY_TZ, its fallback, arrives with the RETINUE_ prefix.
    "ATTENTION_TZ",
    # The life store as the gateway's own scripts address it (projects card,
    # recurring-projects.py); the SPARQL_ENDPOINT_ prefix below carries the
    # advertised form.
    "QLEVER_LIFE_URL", "QLEVER_TIMEOUT", "QLEVER_GRAPH_BASE",
    # Where the delivery gate's policy files are, for a session that edits
    # them (scripts/triage_policy.py: a group flag, a hand-set VIP). Named one
    # by one, not by a TRIAGE_ prefix: the prefix used to carry e-mail
    # triage's tunables, which are retired. No mailbox setting is listed
    # either — a session reaches the mailbox through the backend, which holds
    # the settings with the credentials.
    "TRIAGE_MESSENGER_DIR", "TRIAGE_EMAIL_WHITELIST_PATH",
    # The one-time triage migration (scripts/migrate-triage.py), which the
    # boot thread's chips and its report's "for you to do" lines send a
    # session to run: its state directory (marker, snapshot, the retired
    # status store), the user's own addresses (they get no contact; the
    # mailbox variables stay out), its two tunables, and the two verdict
    # timeouts its report states (a session's report must say what the
    # web gateway waits, not the defaults).
    "TRIAGE_STATE_DIR", "MAIL_OWN_ADDRESSES",
    "MIGRATE_TRIAGE_MODEL_TIMEOUT", "MIGRATE_TRIAGE_MIRROR_WAIT",
    "MAIL_INSTRUCTION_TIMEOUT", "CHAT_INSTRUCTION_TIMEOUT",
    "PROJECT_DEADLINE_LEAD_DAYS",
    # No chamber's credentials here: a variable a chamber's own scripts read
    # (a data source's login, say) is the deployment's to name in
    # RETINUE_SESSION_ENV_EXTRA.
})

SESSION_ENV_PREFIXES: tuple[str, ...] = (
    # Locale.
    "LC_",
    # Python and git configuration a deployment may set (PYTHONPATH,
    # PYTHONUNBUFFERED, GIT_AUTHOR_*, GIT_SSL_CAINFO, GIT_SERIALIZE_LOCK_DIR).
    "PYTHON", "GIT_",
    # The model endpoint and credential: ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN,
    # ANTHROPIC_BASE_URL, ANTHROPIC_CUSTOM_HEADERS, ANTHROPIC_MODEL, … Sessions
    # the gateway and the scheduler spawn run in API-key/gateway mode (the
    # entrypoint drops the key only for the OAuth main session), so this is
    # the one credential a session legitimately needs.
    "ANTHROPIC_",
    # Claude Code itself (CLAUDE_CODE_*, CLAUDE_CONFIG_DIR) and the framework's
    # own Claude-side settings (CLAUDE_PERMISSION_MODE, CLAUDE_AUTH_*,
    # CLAUDE_OAUTH_*, CLAUDE_CRED_FILE — paths and public identifiers, never
    # a token).
    "CLAUDE_",
    # The framework's configuration namespace: models and tiers, memory,
    # the escape hatch, chamber-defined RETINUE_* settings expanded in
    # .schedule.json manifests. One name in it holds a key and is excluded
    # below.
    "RETINUE_",
    # Read-only store advertisement (CLAUDE.md "SPARQL endpoints").
    "SPARQL_ENDPOINT_",
    # News feed (scripts/news_store.py, news-fetch.py, news-curate.py,
    # news_ingest.py).
    "NEWS_",
)

SESSION_ENV_SUFFIXES: tuple[str, ...] = (
    # The messenger and calendar gateways' client side (scripts/signal-push.py
    # and siblings, *-contacts.py, caldav-push.py, caldav-read.py): the shared
    # token that authorises a send or read request and the in-network URLs. The
    # gateway that owns the account applies the send policy (reads carry none —
    # they change nothing); the account credential itself
    # (SIGNAL's link, TELEGRAM_API_HASH, CALDAV_PASSWORD) never lives in this
    # container. Suffix-matched so a deployment's extra gateway
    # (FOO_GATEWAY_TOKEN) enrols the same way.
    "_GATEWAY_TOKEN", "_GATEWAY_BASE_URL", "_GATEWAY_SEND_URL",
    "_GATEWAY_CREATE_URL", "_GATEWAY_TIMEOUT", "_DEFAULT_RECIPIENT",
)

# A name that matches an allowed prefix but holds a secret. Keep this set at
# one entry if at all possible: a secret named into an allowed namespace is a
# denylist in miniature, with the same rot. RETINUE_LITELLM_KEY is the picker's
# auth override for the model gateway (web-gateway.py); only the gateway reads
# it. New secrets should not be named RETINUE_* or CLAUDE_*. An operator who
# names one of these in RETINUE_SESSION_ENV_EXTRA overrides the exclusion.
SESSION_ENV_EXCLUDED: frozenset[str] = frozenset({"RETINUE_LITELLM_KEY"})

# Secrets no session may hold, whatever RETINUE_SESSION_ENV_EXTRA names: the
# escape hatch admits a chamber's configuration, not the framework's own
# control credentials. CLAUDE_REMOTE_GATEWAY_TOKEN guards the Claude Code
# remote gateway's control API (scripts/claude-remote-gateway.py: /health, and
# /restart, which ends every open remote session); only the web gateway and
# the remote gateway read it. It matches both CLAUDE_ and _GATEWAY_TOKEN, but
# unlike a messenger gateway's token it authorises nothing a session has any
# business asking for. An EXTRA entry naming one is refused with a warning.
SESSION_ENV_DENIED: frozenset[str] = frozenset({"CLAUDE_REMOTE_GATEWAY_TOKEN"})

# Never inherited: set per spawn (see build()).
_PER_SPAWN: tuple[str, ...] = ("RETINUE_SESSION_MODEL", "RETINUE_ESCALATE_FILE",
                               "RETINUE_REPLY_ATTACHMENTS_FILE",
                               "RETINUE_REPLY_SHELL_ACTIONS_FILE", "RETINUE_THREAD_ID",
                               "RETINUE_ARRIVAL_TURN", "RETINUE_USER_TURN",
                               "RETINUE_SHELL_HEALTH_SYNC", "RETINUE_SHELL_HEALTH_SYNC_DIR")

EXTRA_VAR = "RETINUE_SESSION_ENV_EXTRA"

# Denied names an EXTRA entry asked for that were already warned about: one
# warning per process, not one per spawn.
_warned_denied: set[str] = set()


def _extra_rules(source: Mapping[str, str]) -> tuple[set[str], tuple[str, ...]]:
    """Parse RETINUE_SESSION_ENV_EXTRA into (exact names, prefixes).

    Comma- or whitespace-separated; an entry ending in `*` is a prefix
    (`MYCHAMBER_*`). The escape hatch is for a deployment whose chamber scripts
    read variables the framework does not know about; it is read from the
    source mapping, so it is itself part of the spawner's environment (and
    passes through under the RETINUE_ prefix, so nested spawns honour it too).
    """
    raw = source.get(EXTRA_VAR, "") or ""
    exact: set[str] = set()
    prefixes: list[str] = []
    for entry in raw.replace(",", " ").split():
        if entry.endswith("*"):
            if len(entry) > 1:
                prefixes.append(entry[:-1])
        else:
            exact.add(entry)
    return exact, tuple(prefixes)


def allowed(name: str, source: Mapping[str, str] | None = None) -> bool:
    """Whether `name` passes from the spawner's environment into a session.

    The per-spawn stamps are never inherited, whatever the operator names —
    the escape hatch admits configuration, not a stale label or another
    session's escalation flag — and neither are the denied secrets
    (SESSION_ENV_DENIED; naming one in the escape hatch only warns). Below
    that, an explicit entry in RETINUE_SESSION_ENV_EXTRA wins: the operator's stated decision. Otherwise
    the built-in exclusions apply before the built-in rules, so a prefix
    never admits a name listed as excluded.
    """
    if name in _PER_SPAWN:
        return False
    extra_exact, extra_prefixes = _extra_rules(os.environ if source is None else source)
    if name in SESSION_ENV_DENIED:
        if name in extra_exact and name not in _warned_denied:
            _warned_denied.add(name)
            print(f"session_env: {EXTRA_VAR} names {name}, a secret no session "
                  "may hold; ignored", file=sys.stderr)
        return False
    if name in extra_exact:
        return True
    if name in SESSION_ENV_EXCLUDED:
        return False
    if name in SESSION_ENV_NAMES:
        return True
    if name.startswith(SESSION_ENV_PREFIXES) or name.startswith(extra_prefixes):
        return True
    return name.endswith(SESSION_ENV_SUFFIXES)


def build(source: Mapping[str, str] | None = None, *, model: str = "",
          escalate_file: "str | os.PathLike[str] | None" = None,
          reply_attachments_file: "str | os.PathLike[str] | None" = None,
          reply_shell_actions_file: "str | os.PathLike[str] | None" = None,
          thread_id: str | None = None,
          arrival_turn: str | None = None,
          user_turn: str | None = None,
          shell_health_sync: str | None = None,
          shell_health_sync_dir: "str | os.PathLike[str] | None" = None,
          ) -> dict[str, str]:
    """Return the environment for one spawned session.

    `source` is the spawner's environment (default os.environ); only the
    allowlisted names are copied. `model` advertises the model the session runs
    on as RETINUE_SESSION_MODEL (a session cannot introspect its own --model
    flag; empty means no stamp, never an inherited one). `escalate_file` hands
    Ara junior her escalation flag path as RETINUE_ESCALATE_FILE; None means
    the session has nobody to escalate to. `reply_attachments_file` hands a
    dashboard-thread turn the manifest its reply's attachments are listed in
    (conversation-push.py --reply-attach) as RETINUE_REPLY_ATTACHMENTS_FILE;
    None means the session's reply is not a thread message that could carry
    one. `reply_shell_actions_file` is that turn's second manifest, for the
    shell actions its reply carries (scripts/shell-type.py) as
    RETINUE_REPLY_SHELL_ACTIONS_FILE; set alongside the first. `thread_id`
    names the dashboard thread the turn answers as
    RETINUE_THREAD_ID; the push CLIs stamp it on every send they queue, so the
    user's later Allow/Deny on /sends is reported back into that thread.
    `arrival_turn` is set for the spawn of a turn a chat arrival started, and
    only for it, as RETINUE_ARRIVAL_TURN: the turn's own unguessable id,
    which scripts/chat-flags.py sends along, so the web gateway can tell that
    turn's call from Ara acting on the user's word in another session.
    `user_turn` is set for the spawn of a dashboard thread's turn, and only
    for it, as RETINUE_USER_TURN: that turn's proof, which chat-flags.py
    sends too, so the web gateway can tell a call on the user's word from
    one an arrival turn made without its token.
    `shell_health_sync` is the id of the phone's health sync the user's
    message started (RetinueShell/8), as RETINUE_SHELL_HEALTH_SYNC, and
    `shell_health_sync_dir` the directory its record is in, as
    RETINUE_SHELL_HEALTH_SYNC_DIR (scripts/health-sync-wait.py); both only
    for the dashboard turn that answers that message.

    E-mail goes through the gateway's backend: whenever the spawner holds the
    EMAIL_BACKEND_TOKEN (the entrypoint always mints one in remote-control
    mode), EMAIL_BACKEND_URL is pointed at the gateway's /internal/email, so
    scripts/email_client.py proxies instead of looking for EMAIL_PASS* — which
    is not here, by construction. This is the rewrite the scheduler always did
    for its jobs, now applied to every session alike.
    """
    src = os.environ if source is None else source
    env = {name: value for name, value in src.items() if allowed(name, src)}
    if model:
        env["RETINUE_SESSION_MODEL"] = model
    if escalate_file is not None:
        env["RETINUE_ESCALATE_FILE"] = str(escalate_file)
    if reply_attachments_file is not None:
        env["RETINUE_REPLY_ATTACHMENTS_FILE"] = str(reply_attachments_file)
    if reply_shell_actions_file is not None:
        env["RETINUE_REPLY_SHELL_ACTIONS_FILE"] = str(reply_shell_actions_file)
    if thread_id:
        env["RETINUE_THREAD_ID"] = thread_id
    if arrival_turn:
        env["RETINUE_ARRIVAL_TURN"] = arrival_turn
    if user_turn:
        env["RETINUE_USER_TURN"] = user_turn
    if shell_health_sync:
        env["RETINUE_SHELL_HEALTH_SYNC"] = shell_health_sync
        if shell_health_sync_dir is not None:
            env["RETINUE_SHELL_HEALTH_SYNC_DIR"] = str(shell_health_sync_dir)
    if env.get("EMAIL_BACKEND_TOKEN"):
        port = env.get("WEB_GATEWAY_PORT", "8080")
        env["EMAIL_BACKEND_URL"] = f"http://localhost:{port}/internal/email"
    return env


def main(argv: list[str] | None = None) -> int:
    """Diagnostic: list the names the current environment would pass to a
    session, or with --dropped the names it withholds. Names only — a value
    is never printed, that is the point."""
    args = sys.argv[1:] if argv is None else argv
    if args not in ([], ["--dropped"]):
        print("usage: session_env.py [--dropped]", file=sys.stderr)
        return 2
    passed = build()
    if args == ["--dropped"]:
        names = sorted(n for n in os.environ if n not in passed)
    else:
        names = sorted(passed)
    print("\n".join(names))
    return 0


if __name__ == "__main__":
    sys.exit(main())
