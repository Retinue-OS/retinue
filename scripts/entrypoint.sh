#!/usr/bin/env bash
# Container entrypoint for the Retinue system.
# Mounts the chambers declared in /workspace/chambers.json (a "chamber" is one
# mounted repository: data plus its agents/skills) into /workspace/chambers/<name>
# (if not already present), autodetects and registers each chamber's Claude Code
# plugin, configures git, then drops into the requested mode: interactive
# (default) or remote-control. QLever runs in separate compose services.
set -euo pipefail

# Chamber locations.
CHAMBERS_DIR="${CHAMBERS_DIR:-/workspace/chambers}"
CHAMBERS_MANIFEST="${CHAMBERS_MANIFEST:-/workspace/chambers.json}"
# The built-in letterbox (scripts/letterbox.py): an inbox chamber at a fixed
# path, a named volume or a host folder (docker-compose.yml). Written from
# outside, so it is read as documents only — every per-chamber hook below
# (plugins, instructions, requirements, hooks, refresh manifests) skips it.
LETTERBOX_DIR="${LETTERBOX_DIR:-$CHAMBERS_DIR/inbox}"
export CHAMBERS_DIR CHAMBERS_MANIFEST LETTERBOX_DIR
is_letterbox() { [[ "${1%/}" == "${LETTERBOX_DIR%/}" ]]; }

# ── The e-mail policy file, first thing ──────────────────────────────
# The mail gateway does not start its mirror until the e-mail policy file
# (the group flags; the sender policy is the contacts' projection beside it)
# is where it reads it, on the mail ledger volume
# (docs/mail-chats.md, docs/messaging.md "E-mail (the mail gateway)"): a
# backfill without the `news` flags would turn every newsletter of the window
# into a chat, for good. So the file is placed — moved from its old place, or
# created empty — before anything slow or failure-prone below (chamber clones,
# plugin installs, pip). Both paths are on volumes mounted at container start,
# and the script needs only the standard library. Best effort: the web gateway
# places it again when it starts.
python3 /workspace/scripts/triage_policy.py place-email-policy \
  | sed 's/^/[policy] e-mail policy file: /' \
  || echo "[policy][warn] could not place the e-mail policy file; the web gateway retries" >&2

# ── Secure the legacy e-mail whitelist ───────────────────────────────
# E-mail triage and its whitelist are retired, and what the whitelist held
# becomes contacts (scripts/migrate-triage.py; docs/mail-chats.md, "The
# migration"). Its triples live in the policy file placed above, and the code
# that writes that file no longer knows them: the file's next write drops
# them. So they are copied into the migration's state directory here, before
# any daemon or session exists that could write it. The same call fixes the
# migration's cutoff on the first start of this code: only a `sender:` memory
# recorded before it was triage's to read. Standard library only, and nothing
# to do once taken. Best effort: the migration below takes the snapshot itself
# as its first act (and a policy file it cannot read fails this call, loudly,
# rather than reading as "no whitelist").
python3 /workspace/scripts/migrate-triage.py --step snapshot \
  || echo "[migrate-triage][warn] could not secure the legacy e-mail whitelist; the migration retries" >&2

# Retinue keeps its own session memory in the life store (scripts/memory.py,
# CLAUDE.md "Memory"); Claude Code's built-in auto memory would be a second,
# opaque memory beside it, invisible to SPARQL and to the reinforce/challenge
# lifecycle. Disable it for every session this container spawns — CLAUDE.md
# project instructions are unaffected. (.claude/settings.json sets
# autoMemoryEnabled=false too; the env var covers sessions that run outside
# that settings scope.)
export CLAUDE_CODE_DISABLE_AUTO_MEMORY=1

# claude.ai account connectors (the MCP servers configured on the owner's
# claude.ai account: mail, messengers, smart home …) stay out of every
# unattended session this container spawns: their tool schemas inflate the
# prompt-cache prefix, and mail and messengers go through Retinue's own
# channels and send policies. The switch lives in the main config dir's user
# settings rather than in the project's .claude/settings.json, so it covers
# the dashboard, the scheduler and Ask-Ara but not the Claude Code remote
# gateway, whose interactive sessions run on a config dir of their own and
# offer the connectors (docs/claude-auth.md, "The second sign-in").
python3 - "${CLAUDE_CONFIG_DIR:-/root/.claude}/settings.json" <<'PY' \
  || echo "[entrypoint][warn] could not switch off claude.ai connectors in the user settings" >&2
import json, os, sys
path = sys.argv[1]
try:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
except FileNotFoundError:
    data = {}
if not isinstance(data, dict):
    raise SystemExit("settings.json is not a JSON object")
if data.get("disableClaudeAiConnectors") is not True:
    data["disableClaudeAiConnectors"] = True
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
PY

# ── Ensure egress-audit CA exists (auto-generate if missing) ────────
# The MITM proxy needs a CA. Generating it at container start means a
# deployment can update to a version that includes egress auditing without
# having to run a manual one-time setup step on the host. The private key
# lives on a persistent volume so the same CA survives container recreation.
EGRESS_CERT_DIR="/etc/egress-audit/certs"
mkdir -p "$EGRESS_CERT_DIR"
if [[ ! -f "$EGRESS_CERT_DIR/mitmproxy-ca.pem" ]]; then
  echo "[egress-audit] Generating CA in $EGRESS_CERT_DIR ..."
  openssl req -x509 -newkey rsa:2048 \
    -keyout "$EGRESS_CERT_DIR/egress-ca-key.pem" \
    -out "$EGRESS_CERT_DIR/egress-ca-cert.pem" \
    -days 3650 -nodes \
    -subj "/CN=Retinue Egress Audit CA/O=Retinue" \
    -addext "subjectKeyIdentifier=hash" \
    -addext "authorityKeyIdentifier=keyid:always,issuer" \
    -addext "basicConstraints=critical,CA:TRUE"
  cat "$EGRESS_CERT_DIR/egress-ca-key.pem" "$EGRESS_CERT_DIR/egress-ca-cert.pem" \
    > "$EGRESS_CERT_DIR/mitmproxy-ca.pem"
  chmod 600 "$EGRESS_CERT_DIR/mitmproxy-ca.pem" "$EGRESS_CERT_DIR/egress-ca-key.pem"
  chmod 644 "$EGRESS_CERT_DIR/egress-ca-cert.pem"
  echo "[egress-audit] CA generated."
fi
# Also keep a copy under /root so the same CA is backed up on the persistent
# /root volume even if the dedicated certs volume is ever reset.
mkdir -p /root/.retinue/egress-audit/certs
if [[ ! -f /root/.retinue/egress-audit/certs/egress-ca-cert.pem ]]; then
  cp "$EGRESS_CERT_DIR/egress-ca-cert.pem" /root/.retinue/egress-audit/certs/egress-ca-cert.pem
fi

# ── Git configuration ───────────────────────────────────────────────
git config --global --add safe.directory /workspace
# Route git HTTPS traffic through the egress-audit proxy and trust the proxy CA.
# Without this, git fails TLS verification because it sees per-host certs issued
# by the MITM proxy instead of the real remote certificates.
git config --global http.proxy "${HTTP_PROXY:-}"
git config --global https.proxy "${HTTPS_PROXY:-}"
git config --global http.sslCAInfo "$EGRESS_CERT_DIR/egress-ca-cert.pem"

if [[ -n "${GITHUB_TOKEN:-}" ]]; then
  git config --global credential.helper store
  # Replace the github.com entry only: the file also holds the shipped
  # Forgejo's credential (scripts/forgejo-chambers.py), which must survive a
  # restart during which Forgejo is not up to hand it out again.
  touch ~/.git-credentials
  chmod 600 ~/.git-credentials
  { grep -v '@github\.com$' ~/.git-credentials || true
    echo "https://x-access-token:${GITHUB_TOKEN}@github.com"
  } > ~/.git-credentials.tmp
  chmod 600 ~/.git-credentials.tmp
  mv ~/.git-credentials.tmp ~/.git-credentials
  echo "[git] Credential helper configured."
fi

# ── Mount the chambers declared in chambers.json ─────────────────────
mkdir -p "$CHAMBERS_DIR"
while IFS= read -r entry; do
  [[ -z "$entry" ]] && continue
  name="$(jq -r '.name // ""' <<<"$entry")"
  url="$(jq -r '.url // ""' <<<"$entry")"
  url_env="$(jq -r '.url_env // ""' <<<"$entry")"
  path="$(jq -r '.path // ""' <<<"$entry")"
  [[ -z "$name" ]] && continue
  target="$CHAMBERS_DIR/$name"
  # A `path` entry mounts a local directory (relative to /workspace) in place of
  # cloning — used by the bundled example chambers and host-mounted chambers.
  if [[ -n "$path" ]]; then
    src="/workspace/$path"
    if [[ -e "$target" || -L "$target" ]]; then
      echo "[fs] Chamber '$name' already present at $target."
    elif [[ -d "$src" ]]; then
      ln -s "$src" "$target"
      echo "[fs] Linked chamber '$name' -> $src."
    else
      echo "[error] Chamber '$name' declares path '$path' but $src does not exist." >&2
      exit 1
    fi
    git config --global --add safe.directory "$target"
    continue
  fi
  # An env var named in url_env overrides the manifest URL when set.
  if [[ -n "$url_env" && -n "${!url_env:-}" ]]; then
    url="${!url_env}"
  fi
  git config --global --add safe.directory "$target"
  if [[ -d "$target/.git" ]]; then
    echo "[git] Chamber '$name' already present at $target."
  elif [[ -d "$target" ]] && [[ -n "$(find "$target" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
    echo "[fs] Using pre-mounted contents for '$name' at $target."
  elif [[ -z "$url" ]]; then
    echo "[error] No URL for chamber '$name' (manifest url empty, $url_env unset) and no mounted contents found." >&2
    exit 1
  else
    echo "[git] Cloning '$name' from $url ..."
    git clone "$url" "$target"
    echo "[git] Clone complete."
  fi
done < <(jq -c '.chambers[]' "$CHAMBERS_MANIFEST")

# The letterbox needs its manifest declaring its root an inbox, so the inbox
# sweep empties it; a host folder mounted there arrives without one.
mkdir -p "$LETTERBOX_DIR"
python3 /workspace/scripts/letterbox.py ensure || \
  echo "[letterbox][warn] Could not write the letterbox manifest." >&2

cd /workspace

# ── Generate the plugin marketplace by autodetecting chamber plugins ─
# Each chamber that carries a plugin subdirectory (by convention .retinue/,
# holding .claude-plugin/plugin.json) provides agents/skills to the session.
# The marketplace identity comes from the template; one entry per chamber whose
# plugin is autodetected is appended, with name/description read from its
# plugin.json (their natural home — not duplicated in chambers.json).
MARKETPLACE="/workspace/.claude-plugin/marketplace.json"
MARKETPLACE_TEMPLATE="/workspace/.claude-plugin/marketplace.template.json"
generate_marketplace() {
  local plugins="[]"
  local dir pj pname pdesc cname
  for dir in "$CHAMBERS_DIR"/*/; do
    [[ -d "$dir" ]] || continue
    is_letterbox "$dir" && continue
    pj="${dir}.retinue/.claude-plugin/plugin.json"
    [[ -f "$pj" ]] || continue
    cname="$(basename "$dir")"
    pname="$(jq -r '.name // empty' "$pj")"
    [[ -z "$pname" ]] && pname="$cname"
    pdesc="$(jq -r '.description // empty' "$pj")"
    plugins="$(jq \
      --arg n "$pname" \
      --arg s "./chambers/$cname/.retinue" \
      --arg d "$pdesc" \
      '. + [ {name: $n, source: $s} + (if $d == "" then {} else {description: $d} end) ]' \
      <<<"$plugins")"
  done
  jq --argjson plugins "$plugins" '.plugins = $plugins' "$MARKETPLACE_TEMPLATE" > "$MARKETPLACE"
}
generate_marketplace
echo "[plugin] Generated marketplace.json ($(jq '.plugins | length' "$MARKETPLACE") chamber plugin(s))."

# ── Aggregate chamber-provided session instructions ─────────────────
# Chamber-specific facts (where a chamber's data lives, how to route to its
# agents, which of its paths may go straight to `main`) do not belong in the
# framework CLAUDE.md. Instead a chamber ships them at
# chambers/<name>/.retinue/INSTRUCTIONS.md (with or without a plugin). Here we
# concatenate the INSTRUCTIONS.md of every mounted chamber into a single
# generated file that the framework CLAUDE.md imports (@ import syntax), so a
# chamber's guidance is in context in every session — the main remote-control
# session, scheduled `claude -p` jobs, and dashboard conversation turns, which
# all run from /workspace. The file lives under /workspace (inside the session
# working directory) so the import needs no approval prompt. It is always
# (re)written — present but effectively empty when no chamber ships one — so the
# import in CLAUDE.md never dangles.
CHAMBER_INSTRUCTIONS="/workspace/.retinue/chamber-instructions.md"
generate_chamber_instructions() {
  local dir cname f
  mkdir -p "$(dirname "$CHAMBER_INSTRUCTIONS")"
  {
    echo "# Chamber instructions (generated)"
    echo
    echo "Concatenated at container start from each mounted chamber's"
    echo "\`.retinue/INSTRUCTIONS.md\`. Do not edit here — edit the chamber source."
    for dir in "$CHAMBERS_DIR"/*/; do
      [[ -d "$dir" ]] || continue
      is_letterbox "$dir" && continue
      f="${dir}.retinue/INSTRUCTIONS.md"
      [[ -f "$f" ]] || continue
      cname="$(basename "$dir")"
      echo
      echo "---"
      echo
      echo "<!-- from chambers/$cname/.retinue/INSTRUCTIONS.md -->"
      echo
      cat "$f"
    done
  } > "$CHAMBER_INSTRUCTIONS"
}
generate_chamber_instructions
echo "[chamber] Generated chamber-instructions.md ($(grep -c '^<!-- from ' "$CHAMBER_INSTRUCTIONS" 2>/dev/null || echo 0) chamber instruction file(s))."

# ── Install the project converter at the chambers root ──────────────
# One project format for every chamber (docs/projects.md), one converter:
# scripts/md2ttl.py, copied to chambers/.qlever/ so qlever-dir's nearest-config
# lookup hands every chamber's Markdown to it. Write-if-changed.
python3 /workspace/scripts/emit-project-converter.py || \
  echo "[plugin] warning: project converter install failed (non-fatal)"

# ── Chamber public folders (docs/public-folders.md) ─────────────────
# The folders chambers.json declares public ("public", "public_name"), checked
# and written to chambers/_generated/public/publications.json, which the
# `public` static server reads. Written with or without the profile, so
# switching it on needs no restart of this container.
python3 /workspace/scripts/public_folders.py write || \
  echo "[public] warning: could not write the public folder list (non-fatal)"

# ── Emit the conversation-model list into the life store ────────────
# The dashboard's per-conversation model picker reads its options from the
# hand-editable JSON-LD at config/conversation-models.jsonld (the gateway loads
# it as plain JSON, no RDF on the serving path). This derives the same list into
# chambers/_generated/conversation-models.nt so QLever indexes it too — no
# deployment converter or file-copy needed. Deterministic + write-if-changed, so
# an unchanged list triggers no qlever-dir rebuild. The generated dir is created
# on demand, so this is independent of any other _generated emitter's presence.
python3 /workspace/scripts/emit-conversation-models.py || \
  echo "[plugin] warning: conversation-model registry generation failed (non-fatal)"

# ── Emit the AI-agent registry into the life store ──────────────────
# Same discovery family as the marketplace, widened to the whole agent roster
# (core personas are not plugins). Types each agent URI kb:AiAgent so the agent
# self-review gate can distinguish agents from human/external actors with a
# store-native join. Deterministic + write-if-changed, so an unchanged roster
# does not trigger a qlever-dir rebuild.
python3 /workspace/scripts/discover-agents.py || \
  echo "[plugin] warning: agent registry generation failed (non-fatal)"

# ── Emit the attention properties of what is already waiting ────────
# The open threads' and chats' importance, deadline, lead time and sphere
# (docs/attention-model.md) into chambers/_generated/attention/, so the store
# boots with them; the web-gateway keeps the file current from then on.
python3 /workspace/scripts/emit-attention.py || \
  echo "[plugin] warning: attention emit failed (non-fatal)"

# ── Register chamber plugins (marketplace lives at /workspace) ───────
# Non-fatal: on first-ever start claude may not be configured yet.
# `claude plugin install` is a no-op once the plugin's version is cached, and the
# cache sits on the persistent /root volume — so a plain install would leave an
# edited agent definition stale indefinitely. sync-plugins.py compares the cached
# copy against the chamber and reinstalls the ones that drifted.
if command -v claude >/dev/null 2>&1; then
  if claude plugin marketplace add /workspace >/dev/null 2>&1; then
    echo "[plugin] Marketplace 'retinue' registered from /workspace."
    python3 /workspace/scripts/sync-plugins.py || \
      echo "[plugin][warn] Plugin sync reported a problem." >&2
  else
    echo "[plugin][warn] Could not register marketplace (first run before login?)." >&2
  fi
fi

# ── Install Python dependencies from every chamber's requirements.txt ─
REQ_FILES=()
for dir in "$CHAMBERS_DIR"/*/; do
  is_letterbox "$dir" && continue
  [[ -f "${dir}requirements.txt" ]] && REQ_FILES+=("${dir}requirements.txt")
done
if (( ${#REQ_FILES[@]} > 0 )); then
  VENV_DIR="/root/.venv"
  if [[ ! -d "$VENV_DIR" ]]; then
    echo "[pip] Creating virtual environment at $VENV_DIR ..."
    # Inherit the image's site-packages: the Dockerfile installs the gateway's
    # own dependencies (markdown-it-py, pywebpush, langdetect) into the system
    # python, but the gateway runs from this venv. Without --system-site-packages
    # the venv shadows those, so each import fails silently at runtime (the
    # dashboard TTS falls back to the English voice when langdetect is missing,
    # Web Push reports itself disabled when pywebpush is missing, …). Inheriting
    # them fixes that whole class in one place instead of re-pip'ing per package.
    python3 -m venv --system-site-packages "$VENV_DIR"
    "$VENV_DIR/bin/python3" -m ensurepip --upgrade || true
    "$VENV_DIR/bin/python3" -m pip install --upgrade pip
  elif ! grep -qx 'include-system-site-packages = true' "$VENV_DIR/pyvenv.cfg" 2>/dev/null; then
    # /root is a persistent volume, so an existing venv survives rebuilds with
    # include-system-site-packages = false and would never pick up the flag
    # above. Re-running venv without --clear only flips that setting: it keeps
    # already-installed site-packages and does not reset pip, so this is a safe
    # one-shot repair of a pre-existing venv on deployments created before this.
    echo "[pip] Repairing $VENV_DIR to inherit the image's site-packages ..."
    python3 -m venv --system-site-packages "$VENV_DIR"
  fi
  # Only reinstall when the set of requirement files changed since last install
  REQ_HASH_FILE="$VENV_DIR/.requirements.md5"
  REQ_HASH=$(cat "${REQ_FILES[@]}" | md5sum | cut -d' ' -f1)
  if [[ ! -f "$REQ_HASH_FILE" ]] || [[ "$(cat "$REQ_HASH_FILE")" != "$REQ_HASH" ]]; then
    echo "[pip] Installing/updating Python dependencies (${#REQ_FILES[@]} chamber requirement file(s)) ..."
    for req in "${REQ_FILES[@]}"; do
      # Strip --hash= annotations: they go stale when packages are re-published
      # and the container image itself is the security boundary.
      STRIPPED_REQ=$(mktemp)
      python3 - "$req" "$STRIPPED_REQ" <<'EOF'
import re, sys
with open(sys.argv[1]) as f:
    content = f.read()
# Remove line-continuation + --hash=... blocks
content = re.sub(r'[ \t]*\\\s*\n[ \t]*--hash=[^\n]+', '', content)
# Remove any remaining standalone --hash= entries
content = re.sub(r'[ \t]*--hash=[^\n]+\n?', '', content)
with open(sys.argv[2], 'w') as f:
    f.write(content)
EOF
      "$VENV_DIR/bin/python3" -m pip install -q -r "$STRIPPED_REQ"
      rm -f "$STRIPPED_REQ"
    done
    echo "$REQ_HASH" > "$REQ_HASH_FILE"
    echo "[pip] Done."
  else
    echo "[pip] Dependencies up to date, skipping install."
  fi
  export PATH="$VENV_DIR/bin:$PATH"
fi

# ── Git write serialization shim ────────────────────────────────────
# Parallel agents (web-gateway sessions, scheduler, refresh, main session)
# share the working trees under /workspace/chambers/*. Put a `git` wrapper ahead
# of the real git on PATH so index/ref/remote-mutating operations are
# serialized per repository (flock), preventing index.lock and push races.
GIT_SHIM_DIR="/usr/local/lib/retinue-git-shim"
mkdir -p "$GIT_SHIM_DIR"
ln -sf /workspace/scripts/git-serialize.sh "$GIT_SHIM_DIR/git"
chmod +x /workspace/scripts/git-serialize.sh 2>/dev/null || true
export PATH="$GIT_SHIM_DIR:$PATH"

# ── Git hooks (every chamber that is a git repository) ──────────────
for dir in "$CHAMBERS_DIR"/*/; do
  is_letterbox "$dir" && continue
  [[ -d "${dir}.git" ]] || continue
  (cd "$dir" && bash /workspace/scripts/install-hooks.sh 2>/dev/null) || true
done

# ── Restore Claude config if missing (survives in the volume backup) ─
if [[ ! -f /root/.claude.json ]]; then
  latest_backup=$(ls -t /root/.claude/backups/.claude.json.backup.* 2>/dev/null | head -1)
  if [[ -n "$latest_backup" ]]; then
    cp "$latest_backup" /root/.claude.json
    echo "[claude] Restored config from backup: $(basename "$latest_backup")"
  fi
fi

# ── OAuth credential backup / restore ────────────────────────────────────
# A concurrent `claude --resume` (run via docker exec) shares OAuth tokens
# with the remote-control session.  When that session exits, Claude rotates
# the tokens; the remote-control process then detects its old tokens are
# stale and clears .credentials.json — leaving the system unauthenticated.
# Fix: keep a backup of the last known-good credentials file.  On startup,
# restore from the backup when the live file has been cleared.
CRED_FILE="/root/.claude/.credentials.json"
CRED_BAK="${CRED_FILE}.bak"
_cred_has_token() {
  [[ -f "$1" ]] || return 1
  [[ -n "$(jq -r '.claudeAiOauth.refreshToken // ""' "$1" 2>/dev/null)" ]]
}
if _cred_has_token "$CRED_FILE"; then
  cp "$CRED_FILE" "$CRED_BAK"
  echo "[oauth] Credential backup up to date."
elif _cred_has_token "$CRED_BAK"; then
  cp "$CRED_BAK" "$CRED_FILE"
  echo "[oauth] Credentials restored from backup (were cleared by a previous token rotation)."
fi

# Background credential watcher: captures every non-empty write to the
# credentials file (updated backup), then restores + restarts when the file
# is cleared mid-session by a concurrent token rotation.  The restart
# (SIGTERM to PID 1 — the claude session, or the keep-alive where no session
# runs) causes Docker to restart the container; the new processes start with
# the restored credentials and re-authenticate cleanly.  Started wherever the
# deployment holds an OAuth sign-in at all, with or without a remote-control
# session.
#
# Guards against infinite restart loops when the backup itself holds an
# already-invalidated refresh token (HTTP 400 from Anthropic):
#   • A persistent marker file records the expiresAt of the last backup
#     we restored from.  If the backup's expiresAt matches the marker, the
#     same credentials have already been tried and rejected — don't restore.
#   • The marker is cleared when Claude itself writes new (different)
#     credentials, proving the current tokens work.
#
# Debounce: require 5 consecutive 3-second polls of empty credentials
# (~15 s) before triggering — avoids false-positives from Claude's own
# atomic token-refresh writes.
CRED_MARKER="${CRED_FILE}.restored-expiry"
_start_credential_watcher() {
  {
    last_seen_expiry=""
    if _cred_has_token "$CRED_FILE"; then
      last_seen_expiry=$(jq -r '.claudeAiOauth.expiresAt // "0"' "$CRED_FILE" 2>/dev/null)
      if [[ -z "$last_seen_expiry" || "$last_seen_expiry" == "0" ]]; then
        last_seen_expiry=""
      fi
    fi
    empty_count=0
    while true; do
      sleep 3
      if _cred_has_token "$CRED_FILE"; then
        cp "$CRED_FILE" "$CRED_BAK"
        cur_expiry=$(jq -r '.claudeAiOauth.expiresAt // "0"' "$CRED_FILE" 2>/dev/null)
        if [[ -n "$cur_expiry" && "$cur_expiry" != "0" ]]; then
          # Claude wrote valid credentials; clear the "already-tried" marker
          # if the expiry is new (tokens were refreshed successfully).
          if [[ "$cur_expiry" != "$last_seen_expiry" ]]; then
            rm -f "$CRED_MARKER"
            last_seen_expiry="$cur_expiry"
          fi
        fi
        empty_count=0
      else
        (( empty_count++ )) || true
        if [[ $empty_count -ge 5 ]] && _cred_has_token "$CRED_BAK"; then
          bak_expiry=$(jq -r '.claudeAiOauth.expiresAt // "0"' "$CRED_BAK" 2>/dev/null)
          tried_expiry=$(cat "$CRED_MARKER" 2>/dev/null || echo "")
          if [[ "$bak_expiry" == "$tried_expiry" ]]; then
            # These exact credentials were already restored and rejected —
            # stop looping; a fresh sign-in is required. The claude-auth
            # monitor notifies the user's devices about this state; the
            # /claude-auth dashboard page performs the re-login from any
            # browser. Console fallbacks, in order of invasiveness:
            echo "[oauth] Backup credentials rejected by server. Sign in again:" >&2
            echo "  → open /claude-auth on the dashboard (browser re-login), or" >&2
            echo "  → docker exec -it <retinue> python3 /workspace/scripts/claude_auth.py login, or" >&2
            echo "  → docker compose stop retinue && docker compose run --rm retinue interactive → claude" >&2
            break  # exit watcher loop without restarting
          fi
          cp "$CRED_BAK" "$CRED_FILE"
          echo "$bak_expiry" > "$CRED_MARKER"
          echo "[oauth] Token rotation detected — credentials restored, restarting session." >&2
          kill -TERM 1 2>/dev/null
          break
        fi
      fi
    done
  } &
  disown
}

# Host of a base URL, without scheme, port or path:
# "https://api.anthropic.com/v1" → "api.anthropic.com".
_url_host() {
  local h="${1#*://}"
  h="${h%%/*}"
  h="${h%%\?*}"
  h="${h%%:*}"
  h="${h,,}"
  printf '%s' "$h"
}

# Whether a Claude.ai remote-control session can work in this deployment.
# Claude Code serves remote control from api.anthropic.com only: with
# ANTHROPIC_BASE_URL pointing anywhere else it prints "Remote Control is only
# available when using Claude via api.anthropic.com … --rc flag ignored" and
# starts an ordinary session instead.
_remote_control_reachable() {
  [[ -z "${ANTHROPIC_BASE_URL:-}" ]] && return 0
  [[ "$(_url_host "$ANTHROPIC_BASE_URL")" == "api.anthropic.com" ]]
}

# ── Forgejo remotes for chambers without one (background) ───────────
# With the `forge` compose profile on, every chamber that is a repository of
# its own but has no remote gets a private repository in the shipped Forgejo
# as `origin` (scripts/forgejo-chambers.py). Chambers with a remote of their
# own are left alone. Waits for forgejo-init's token, so it never blocks start.
case ",${RETINUE_PROFILES:-}," in
  *",forge,"*)
    echo "[forgejo] Attaching chambers without a remote (background) ..."
    python3 /workspace/scripts/forgejo-chambers.py \
      >>/root/.retinue/forgejo-chambers.log 2>&1 &
    disown
    ;;
esac

# ── Refresh external data sources (background, non-blocking) ────────
# Any chamber may declare refreshable sources in its .refresh.json.
for dir in "$CHAMBERS_DIR"/*/; do
  is_letterbox "$dir" && continue
  [[ -f "${dir}.refresh.json" ]] || continue
  echo "[refresh] Manifest found in $(basename "$dir") — starting background refresh dispatcher ..."
  mkdir -p "${dir}.refresh"
  python3 /workspace/scripts/refresh.py --data-dir "$dir" \
    >>"${dir}.refresh/startup.log" 2>&1 &
  disown
done

# ── Mode selection ──────────────────────────────────────────────────
MODE="${1:-interactive}"

case "$MODE" in
  interactive)
    echo ""
    echo "╔══════════════════════════════════════════════════════════╗"
    echo "║  Retinue — Interactive Mode                             ║"
    echo "║                                                         ║"
    echo "║  Run 'claude' to log in and trust this folder.          ║"
    echo "║  Once configured, restart with: remote-control          ║"
    echo "╚══════════════════════════════════════════════════════════╝"
    echo ""
    exec bash
    ;;
  remote-control)
    SESSION_NAME="$(date +%Y%m%d-%H%M%S)-${HOSTNAME}"
    DEBUG_LOG="/tmp/session-main-debug.log"
    CLAUDE_MODEL_ARGS=()
    # The interactive main session is Ara senior's desk, so the frontier tier
    # wins when the deployment declares one (docs/model-routing.md).
    MAIN_SESSION_MODEL="${RETINUE_FRONTIER_MODEL:-${RETINUE_CLAUDE_MODEL:-}}"
    if [[ -n "$MAIN_SESSION_MODEL" ]]; then
      CLAUDE_MODEL_ARGS=(--model "$MAIN_SESSION_MODEL")
      echo "[claude] Using configured model: $MAIN_SESSION_MODEL"
    fi
    if [[ -n "${ANTHROPIC_BASE_URL:-}" ]]; then
      echo "[claude] Using Claude-compatible gateway: $ANTHROPIC_BASE_URL"
    fi
    # Auto-generate the e-mail backend token when none is supplied: there is no
    # legitimate reason for an agent to bypass the send-control policy, so
    # credential isolation is always on. Generated before forking the gateway
    # and scheduler so all three processes share the same token via the env.
    if [ -z "${EMAIL_BACKEND_TOKEN:-}" ]; then
      EMAIL_BACKEND_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
      echo "[claude] Generated EMAIL_BACKEND_TOKEN (none supplied)."
    fi
    export EMAIL_BACKEND_TOKEN
    # Token gating the conversation-tabs backend (/internal/conversations) so only
    # in-container agents can open a dashboard thread on the user's behalf. Shared
    # with the gateway, scheduler and main agent via the env, like the e-mail one.
    if [ -z "${CONVERSATION_BACKEND_TOKEN:-}" ]; then
      CONVERSATION_BACKEND_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
      echo "[claude] Generated CONVERSATION_BACKEND_TOKEN (none supplied)."
    fi
    export CONVERSATION_BACKEND_TOKEN
    # The Claude Code remote gateway (docs/claude-auth.md, "The second
    # sign-in"): Remote Control sessions for the Claude app on a sign-in of
    # their own. Opt-in. Its control API (/health, /restart) is token-gated
    # even on loopback, since every session in this container could reach it;
    # the token is minted here when none is supplied, before the web gateway
    # forks, so both hold it — and scripts/session_env.py keeps it out of
    # every session. Started in every remote-control-mode boot, including a
    # Claude-compatible-gateway deployment that runs no main session: it
    # talks to api.anthropic.com directly.
    case "${CLAUDE_REMOTE_GATEWAY_ENABLED:-}" in
      1|true|TRUE|True|yes|on)
        if [ -z "${CLAUDE_REMOTE_GATEWAY_TOKEN:-}" ]; then
          CLAUDE_REMOTE_GATEWAY_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
        fi
        export CLAUDE_REMOTE_GATEWAY_TOKEN
        echo "[claude] Starting Claude Code remote gateway (port ${CLAUDE_REMOTE_GATEWAY_PORT:-8790}, loopback)..."
        python3 /workspace/scripts/claude-remote-gateway.py &
        ;;
    esac
    echo "[claude] Starting web gateway on port ${WEB_GATEWAY_PORT:-8080}..."
    python3 /workspace/scripts/web-gateway.py &
    # Ask-Ara MCP connector: lets an outside Claude client consult Ara instead of
    # interrupting the user. Opt-in, because it is a new external surface — a
    # deployment enables it only once it has routed a host to this port through
    # Traefik and scoped a basic-auth user to that host
    # (GATEWAY_BASIC_AUTH_SCOPES). Nothing reaches it otherwise; it is not
    # published to the host.
    if [ "${ARA_MCP_ENABLED:-0}" != "0" ]; then
      echo "[claude] Starting Ask-Ara MCP server on port ${ARA_MCP_PORT:-8110}..."
      python3 /workspace/scripts/ara-mcp-server.py &
    fi
    echo "[claude] Starting task scheduler..."
    python3 /workspace/scripts/scheduler.py &
    # Watches every configured messenger gateway's /health once a minute; when a
    # link dies (device unlinked, session revoked) it opens a dashboard
    # conversation — which Web-Pushes the user's devices like any incoming
    # message — pointing at the /gateways re-pairing page. Needs the
    # CONVERSATION_BACKEND_TOKEN exported above.
    echo "[claude] Starting messenger gateway monitor..."
    python3 /workspace/scripts/gateway-monitor.py &
    # Watches the shared Claude OAuth credentials the same way: warns in a
    # dashboard conversation days before the sign-in's refresh token expires,
    # and alerts when the credentials die early (token rotation clobber with a
    # rejected backup) — pointing at the /claude-auth page where the user can
    # re-login from the browser instead of a console. Exits by itself in
    # gateway deployments that use no OAuth sign-in.
    echo "[claude] Starting Claude sign-in monitor..."
    python3 /workspace/scripts/claude-auth-monitor.py &
    # Chambers move under a running container (git pull, agents committing their
    # own files), so a boot-time sync is not enough. Each scheduler job spawns a
    # fresh `claude -p`, which picks up a resynced plugin on its next run.
    echo "[claude] Starting chamber plugin watcher..."
    python3 /workspace/scripts/sync-plugins.py --watch &
    # Files whose type a chamber declares (`accepts` in its .inbox.json) are
    # taken out of the letterbox within seconds, filed and committed, without
    # a model; the rest wait for the inbox sweep (scripts/letterbox-intake.py).
    # Supervised by its own script (not a subshell here: this file runs under
    # `set -e`, which a `( … ) &` inherits, and the first crash would end the
    # loop): restarted with backoff, given up on and reported after repeated
    # immediate exits (scripts/letterbox-supervise.sh).
    echo "[claude] Starting letterbox intake watcher..."
    bash /workspace/scripts/letterbox-supervise.sh &
    # One-time: what e-mail triage knew — the whitelist, the `sender:`
    # memories — moves onto contacts (scripts/migrate-triage.py;
    # docs/mail-chats.md, "The migration"). In the background and best effort,
    # never in the boot's way: it waits for the life store and the model where
    # it needs them, and for the mail mirror's first backfill (at most
    # MIGRATE_TRIAGE_MIRROR_WAIT, 6 h by default, polling — so it may run for
    # hours); it opens one dashboard thread with its report (hence after the
    # web gateway), and a boot that finds the migration done exits at once.
    # With MAIL_GATEWAY_TOKEN unset it migrates nothing and says, once, that
    # no mail is handled. Forked here with the daemons, so it holds the
    # environment they hold — it knows the user's own addresses by the mailbox
    # variables that are scrubbed for the main session further down, and the
    # gateway's opt-in by its token.
    echo "[claude] Checking the one-time triage migration (background)..."
    python3 /workspace/scripts/migrate-triage.py --boot &
    # Start the Claude.ai session only where it can actually connect. With a
    # base URL configured that takes two things: the deployment must hold a
    # Claude.ai sign-in at all (RETINUE_GATEWAY_USES_CLAUDE_OAUTH, as before),
    # and the endpoint must be the one that serves remote control (see
    # _remote_control_reachable).
    #
    # Keeping the session alive where it cannot connect is not merely useless —
    # it is what kills the shared sign-in: the session holds the token pair it
    # started with, every spawned `claude -p` rotates that pair on disk under
    # the shared lock (docs/claude-auth.md), and hours later the idle session
    # refreshes with a token that has since been rotated away. Anthropic
    # answers 400 and the whole token family dies, the entrypoint's backup
    # included, so the watcher's restore is rejected too and the deployment is
    # signed out. Idle instead, exactly as a gateway deployment without an
    # OAuth sign-in does — but with the credential watcher running, since this
    # deployment does hold one.
    start_remote_control=1
    if [[ -n "${ANTHROPIC_BASE_URL:-}" ]]; then
      [[ "${RETINUE_GATEWAY_USES_CLAUDE_OAUTH:-}" == "true" ]] || start_remote_control=0
      _remote_control_reachable || start_remote_control=0
    fi
    if [[ $start_remote_control -eq 0 ]]; then
      if [[ "${RETINUE_GATEWAY_USES_CLAUDE_OAUTH:-}" == "true" ]]; then
        echo "[claude] Gateway carries the Claude.ai sign-in: dashboard and scheduled jobs use it; no remote-control session is started (it is served by api.anthropic.com only, and an idle one rotates the shared OAuth tokens out from under itself)."
        _start_credential_watcher
      else
        echo "[claude] Claude-compatible gateway mode: dashboard and scheduled jobs use the gateway; Claude.ai remote-control is disabled."
      fi
      exec tail -f /dev/null
    fi
    echo "[claude] Starting remote-control mode (session: $SESSION_NAME)..."
    _start_credential_watcher
    # Warn if starting without valid credentials (the backup restore above
    # already attempted recovery; this fires only when no backup existed).
    if ! _cred_has_token "$CRED_FILE"; then
      echo "" >&2
      echo "━━━ [oauth] WARNING: No valid OAuth credentials ━━━━━━━━━━━━━━━━━━━━━" >&2
      echo "  Claude will start but cannot authenticate. To fix, either:" >&2
      echo "    open /claude-auth on the dashboard (browser re-login), or" >&2
      echo "    docker exec -it <retinue> python3 /workspace/scripts/claude_auth.py login, or" >&2
      echo "    docker compose stop retinue" >&2
      echo "    docker compose run --rm retinue interactive" >&2
      echo "    ... then inside the container: claude" >&2
      echo "  NOTE: Never run 'claude' via 'docker exec' while remote-control" >&2
      echo "  is active — it rotates OAuth tokens and causes this state." >&2
      echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" >&2
      echo "" >&2
    fi
    # Unset ANTHROPIC_API_KEY so that `claude` authenticates via OAuth
    # (stored in /root/.claude) rather than API-key mode.  API-key mode
    # connects but does not associate with the user's account — the session
    # would not appear in the mobile/desktop app.
    # The web-gateway (already forked above) retains the key in its own env.
    unset ANTHROPIC_API_KEY
    # Keep SMTP/IMAP credentials out of the agent's environment: route the
    # agent's email_client.py through the web gateway (forked above, which keeps
    # the credentials in its own env). The agent then cannot read EMAIL_PASS* nor
    # bypass the send-control policy by talking to SMTP/IMAP directly. The
    # EMAIL_BACKEND_TOKEN is always set (generated above when not supplied), so
    # this isolation is always active.
    export EMAIL_BACKEND_URL="http://localhost:${WEB_GATEWAY_PORT:-8080}/internal/email"
    for var in $(env | sed -n 's/^\(EMAIL_PASS[^=]*\)=.*/\1/p'); do
      unset "$var"
    done
    # Advertise the model this session runs on, so memory entries can be
    # stamped with it (scripts/memory.py). Sessions cannot introspect their
    # own --model flag; the spawner is the source of truth. Exported only
    # here, after every daemon fork, so scheduler jobs never inherit it.
    if [[ -n "$MAIN_SESSION_MODEL" ]]; then
      export RETINUE_SESSION_MODEL="$MAIN_SESSION_MODEL"
    else
      # Never inherit a stale stamp: an un-pinned session must carry none.
      unset RETINUE_SESSION_MODEL
    fi
    # Use --remote-control flag (not the subcommand) so that an interactive
    # session is created immediately and appears in the Claude app sidebar
    # without the user needing to connect via a URL first.
    CLAUDE_BIN="/usr/bin/claude"
    if [[ ! -x "$CLAUDE_BIN" ]]; then
      echo "[claude] Claude Code executable not found at $CLAUDE_BIN" >&2
      exit 127
    fi
    # Start the session on a fresh access token: the same pre-spawn refresh
    # the scheduler and the gateway perform before every `claude -p`, under
    # the lock all of them share (scripts/claude_auth.py, docs/claude-auth.md),
    # so the session never begins with a refresh that races theirs for the
    # token rotation. Best-effort: if it fails, the session refreshes for
    # itself, as before.
    python3 /workspace/scripts/claude_auth.py refresh || true
    exec "$CLAUDE_BIN" --remote-control "$SESSION_NAME" --name "$SESSION_NAME" \
      "${CLAUDE_MODEL_ARGS[@]}" \
      --permission-mode "${CLAUDE_PERMISSION_MODE:-acceptEdits}" \
      --add-dir /root/.claude/uploads \
      --verbose --debug-file "$DEBUG_LOG"
    ;;
  *)
    echo "Unknown mode: $MODE" >&2
    echo "Usage: docker run ... retinue [interactive|remote-control]" >&2
    exit 1
    ;;
esac
