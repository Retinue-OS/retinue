# Retinue — containerised runtime
# Bundles Claude Code CLI, Signal CLI, Git, and the core agents/scripts.
# QLever runs as separate services (see docker-compose.yml).
# Chambers (mounted repositories, declared in chambers.json) are mounted at
# runtime into /workspace/chambers/<name>; each may ship its own agents as a
# Claude Code plugin under .retinue/. The framework ships chambers.example.json;
# a deployment bind-mounts its own chambers.json over it.
#
# Build:  docker compose build
# Run:    docker compose run --rm retinue interactive   (first-time login)
#         docker compose up -d                          (headless, auto-restart)

FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
ENV LANG=C.UTF-8
ENV LC_ALL=C.UTF-8

# ── System packages ──────────────────────────────────────────────────
RUN apt-get update && apt-get install -y --no-install-recommends \
    git git-lfs curl wget ca-certificates gnupg sudo less vim jq \
    python3 python3-pip python3-venv \
    openjdk-21-jre-headless \
    ffmpeg \
    poppler-utils \
    cron \
    && rm -rf /var/lib/apt/lists/*

# ── Node.js 22 LTS ──────────────────────────────────────────────────
RUN curl -fsSL https://deb.nodesource.com/setup_22.x -o /tmp/nodesource_setup.sh \
    && bash /tmp/nodesource_setup.sh \
    && apt-get install -y --no-install-recommends nodejs \
    && rm /tmp/nodesource_setup.sh \
    && rm -rf /var/lib/apt/lists/* \
    && node --version && npm --version

# ── GitHub CLI ───────────────────────────────────────────────────────
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
      | dd of=/usr/share/keyrings/githubcli-archive-keyring.gpg 2>/dev/null \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update && apt-get install -y --no-install-recommends gh \
    && rm -rf /var/lib/apt/lists/*

# ── Claude Code CLI ─────────────────────────────────────────────────
# Pinned, and deliberately so. The in-container auto-updater is disabled in
# the deployment (DISABLE_AUTOUPDATER=1) because a restart landing mid-swap
# leaves neither the old nor the new install and every subsequent restart
# replays the damage — so the image is the only place the version moves.
#
# Unpinned (`npm install -g @anthropic-ai/claude-code`) that did not work:
# the layer depends on no file in the repo, so `docker compose build` reuses
# the cache indefinitely and the version silently freezes at whatever was
# latest on the day the layer was first built. Naming the version makes the
# RUN command change, which invalidates the layer, which is what makes an
# upgrade actually take effect on rebuild.
#
# .github/workflows/check-claude-code.yml watches the npm registry and opens
# a bump PR against this ARG when a newer version appears.
ARG CLAUDE_CODE_VERSION=2.1.358
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}

# ── ACP adapter for Claude Code ─────────────────────────────────────
# `claude-agent-acp` lets the web gateway drive a Claude Code session over the
# Agent Client Protocol (scripts/acp_turn.py; docs/dashboard.md, "Turns over
# ACP") — used only where a deployment sets RETINUE_THREAD_BACKEND=acp. It
# starts the `claude` installed above (CLAUDE_CODE_EXECUTABLE, set by the
# gateway), which must not be older than the adapter requires. Pinned for the
# reason the CLI is: an unnamed version freezes at the first build.
ARG CLAUDE_AGENT_ACP_VERSION=0.116.0
RUN npm install -g @agentclientprotocol/claude-agent-acp@${CLAUDE_AGENT_ACP_VERSION}

# ── Core Python dependencies ────────────────────────────────────────
# pywebpush (with cryptography, http-ece, py-vapid) powers the dashboard's Web
# Push notifications; see scripts/push_notify.py.
# langdetect gives the dashboard's speech synthesis a language-agnostic tag for
# stored replies (~55 languages, no per-language bias); see web-gateway.py.
# rdflib lets scripts/migrate-projects.py compare what two converters state
# before it removes a chamber's own.
RUN python3 -m pip install --break-system-packages --no-cache-dir markdown-it-py pywebpush langdetect rdflib

# ── YASGUI, for the dashboard's SPARQL page (webapp/sparql.html) ─────
# Vendored at build time, pinned by version and checksum, never from a CDN —
# the reasons and the pin live in the script. Ahead of `COPY webapp/` (which
# merges into the same directory; .dockerignore keeps a checkout's own
# webapp/vendor/ out of it) so an ordinary webapp edit keeps this layer; a
# version bump edits the script, and that is what rebuilds it.
COPY scripts/vendor-yasgui.sh /tmp/vendor-yasgui.sh
RUN sh /tmp/vendor-yasgui.sh /workspace/webapp/vendor/yasgui && rm /tmp/vendor-yasgui.sh

# ── Agent logic, scripts, and session instructions (baked into image)
COPY agents/         /workspace/agents/
COPY scripts/        /workspace/scripts/
COPY .claude/        /workspace/.claude/
COPY .claude-plugin/ /workspace/.claude-plugin/
COPY CLAUDE.md       /workspace/CLAUDE.md
# The framework base schedule: scheduler.py reads it from /workspace/.schedule.json
# (BASE_SCHEDULE), so unbaked it is simply absent and every cross-cutting job in
# it — news-fetch, news-curate, agent-self-review, recurring-projects — silently
# never runs, with only the chamber manifests left to schedule anything.
COPY .schedule.json  /workspace/.schedule.json
COPY examples/       /workspace/examples/
COPY docs/           /workspace/docs/
COPY webapp/         /workspace/webapp/
RUN chmod +x /workspace/scripts/*.sh && mkdir -p /workspace/chambers

# The commit this image was built from, when the build passes one (compose
# forwards $RETINUE_BUILD_SHA; the updater's default recipe sets it after the
# pull). Unset is fine and honest — /health then reports sha: null, and the
# framework digest identifies the build either way. See scripts/build_stamp.py.
#
# Last, deliberately: the sha changes on every commit, so an earlier ENV would
# invalidate the COPY layers above for a change that touches none of them.
ARG RETINUE_BUILD_SHA=""
ENV RETINUE_BUILD_SHA=${RETINUE_BUILD_SHA}

# ── Entrypoint ──────────────────────────────────────────────────────
COPY scripts/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

WORKDIR /workspace

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["remote-control"]
