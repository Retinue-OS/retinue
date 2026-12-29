# retinue

Infrastructure repository for **Retinue** (formerly *health-agents*) — a team
of personal agents, coordinated by Ara. The core is a small generic harness
(the **frame**); domain capabilities arrive as **chambers** mounted into it. A
*chamber* is one mounted repository: a self-contained collection of data **and**
agents/skills, each of which can be a Claude Code plugin (scoped to its
`.retinue/` subdirectory).

Retinue is designed [accessibility first](#accessibility-first): it adapts to
people with ADHD by deciding what deserves attention and when, and it supports
spoken language on every surface, aspiring to completely hands-free use.

Retinue is content-neutral: which chambers exist is declared by the
**deployment**, not baked into the framework. Two runnable example chambers ship
under [`examples/chambers/`](examples/chambers/) (Westworld/Dolores and
Hitchhiker/Marvin) as the canonical "how to author a chamber" reference.

## Accessibility first

Retinue is built to be usable by people for whom the usual personal-software
stack — an inbox per channel, a bell per arrival, a keyboard for everything —
does not work. Two properties run through the whole system rather than sitting
in a settings page.

### Adaptive to ADHD

The system carries the load that executive function would otherwise have to:
deciding what matters now, remembering what is parked, and coming back to it
at the right time.

- **Interruptions are decided, not delivered on arrival.** Every thread, chat
  and project has an importance, an optional deadline with a lead time, and a
  sphere. From those and the current focus mode the gateway decides whether an
  item rings now, waits for the next digest, or is merely listed. Only what is
  time-sensitive or critical breaks through
  ([`docs/attention-model.md`](docs/attention-model.md)).
- **Modes describe how interruptible you are**, not what hour it is: *Chores*,
  *Focused* (scoped to nothing, one sphere or one project), *Social*, *Rest &
  relax*. A deployment renames and adds its own.
- **A digest instead of a firehose or a mute button.** Held items arrive
  batched at breakpoints — mode changes and a few fixed times a day — and a
  deadline bounds how long anything may wait, so deferring never becomes
  forgetting.
- **One list of what wants attention**, across messengers, e-mail, threads and
  projects, each row with a reason for its rank and a one-tap correction the
  system learns from.
- **Nothing depends on you remembering it.** Projects are parked on whoever
  they wait for and wake by themselves when their date comes; recurring ones
  return on their cadence; an inbox is a letterbox that gets emptied and
  filed, not a shelf to keep tidy.
- **Decisions come as choices.** Agents look up what is already known before
  asking, and what they do ask is answered with a tap on a chip rather than by
  composing a reply.

### Spoken language everywhere — aspiring to completely hands-free use

Voice is a first-class way in and out on every surface, not an add-on to a
text interface:

- **Dictation in every composer**, transcribed by the stack's own `stt`
  service and tidied by a cleanup pass; detection is constrained to the
  languages the user actually speaks, with no language privileged.
- **Answers read aloud**, per thread or always.
- **Continuous conversation**: a per-thread loop of listen → answer → read
  aloud → listen again, with voice-activity detection ending each take, and
  ended by simply telling Ara to switch it off.
- **A wake phrase** in the Ara Android app opens that loop without touching
  the phone; the app can also place a phone call the conversation asked for,
  on speakerphone.
- **Messengers speak too**: incoming voice notes are transcribed on all
  gateways, and a Signal control channel answers in audio.

Completely hands-free operation is the goal, not yet the state: some steps
still deliberately or incidentally need a tap — approving a queued send,
confirming keystrokes on a paired device, pairing and settings. Mechanics:
[`docs/dashboard.md`](docs/dashboard.md), "Speech-to-text (the `stt` service)
and voice input".

## Services

Defines these core compose services:

- **`retinue`** — the main container: the Claude Code runtime, the core agent
  definitions (Archivist, Herald, Academic, Publisher, Secretary), the dashboard
  PWA (conversations, projects, and the
  [news feed](docs/news.md)), and the chamber-mounting harness. (Domain content
  lives in chambers, not in this service.)
- **`signal-gateway`** — dedicated Signal bridge (Signal CLI + Piper)
  for one Signal account. Depending on the account's configured mode
  (see [Messaging accounts](#messaging-accounts)) it either runs incoming
  messages as prompts to `retinue` and replies in audio (**control** mode), or
  hands them to the dashboard's chat surface as the user's incoming mail
  (**inbox** mode; a model turn works one only for a sender the user marked a
  VIP or wrote an instruction for). Incoming
  voice notes are transcribed via the `stt` service, and incoming images are
  forwarded to the agent alongside the message text (all three messenger
  gateways do this — the image travels with the `POST /message` forward and is
  materialized to disk in the `retinue` container so the session can open
  it). It also
  exposes an outbound `/send` HTTP endpoint so `retinue` can *initiate*
  Signal messages (alerts, escalations, daily briefings) via
  `scripts/signal-push.py`, each with a spoken rendering and optional images.
- **`mail-gateway`** — mirrors one mailbox over IMAP into the chat ledger, so
  each mail thread is a chat on the dashboard, trimmed to its new text with
  the full mail a tap away (`scripts/mail-gateway.py`;
  [`docs/mail-chats.md`](docs/mail-chats.md)). It writes back: replies and
  new mail leave through it under `EMAIL_SEND_POLICY` (a queued one is shown
  pending in its chat, with its approval link, and a failed one stays there
  with its reason; the To/Cc line of a reply is the gateway's own answer, and a
  mail that may have gone out is never reported as not sent; agents send with
  `scripts/mail-push.py`), and Mark as read, Archive and Delete reach the
  mailbox (Delete moves the thread to the Trash, which it never creates). It
  gates each arriving mail like a messenger message: nothing is pushed by
  default (a contact's importance and the modes they may interrupt can say
  otherwise), a model turn works the mail only for a sender whose contact
  carries the VIP flag or an instruction, and a mailing list flagged `news`
  goes to the feed (a VIP's or instructed sender's mail in it still gets its
  chat and its turn). There is no e-mail triage beside it.
  Opt-in: it mirrors nothing until `MAIL_GATEWAY_TOKEN` is set, so an upgrade
  that changes nothing in `.env` mirrors nothing — and, with e-mail triage
  retired, nobody handles e-mail until it is set: the boot says so in a
  dashboard thread, and the one-time triage migration waits for it. With no
  mailbox configured it idles. See
  [`docs/messaging.md`](docs/messaging.md), "E-mail (the mail gateway)".
- **`stt`** — a small speech-to-text microservice that owns the single Whisper
  model in the stack and exposes `POST /transcribe`. Shared by the
  `signal-gateway` (inbound voice notes) and the web gateway (dashboard voice
  input), so exactly one ASR model is loaded system-wide.
- **`qlever-life`** — a live SPARQL endpoint over the shared chambers volume,
  served by [qlever-dir](https://github.com/retinue-os/qlever-dir) (its
  released image, pinned by version and digest; a daily workflow opens a PR
  for each new release). Every chamber's RDF files are indexed equally; a file change is
  applied to the live index within seconds. See
  [`docs/triple-stores.md`](docs/triple-stores.md) for what this makes possible
  — querying Markdown frontmatter, sensor CSVs at scale, and why some data gets
  its own store. The dashboard publishes the store at `/sparql`, behind its own
  sign-in and read-only. Programs get a SPARQL 1.1 endpoint there; a browser
  gets [`docs/ontology.md`](docs/ontology.md) with every example query runnable
  in place, plus a YASGUI workbench ([`docs/dashboard.md`](docs/dashboard.md)).
  For a worked look at the named-graph half of that design, with
  queries run against a live store and its limits stated,
  see [Provenance by path](https://github.com/Retinue-OS/retinue-os-chamber/blob/main/writing/provenance-by-path.md).
- **`traefik`** (the `edge` profile) — the public edge: TLS with Let's
  Encrypt, the routes to the dashboard and the other public hosts, and the
  sign-in in front of them. Routes from files in `deploy/traefik/edge/`; no
  Docker socket. See [Public access](#public-access-the-shipped-traefik-and-forgejo).
- **`forgejo`** and its one-shot **`forgejo-init`** (the `forge` profile) —
  the chambers' own Git host: the remote for every chamber that has none, and
  a web view of their files and history behind the dashboard's sign-in.

A deployment can add further services in its override — for example a
`qlever-static/`-based endpoint for one large, rarely-changing N-Triples file
(see [`docker-compose.override.example.yml`](docker-compose.override.example.yml)).
Such SPARQL endpoints are advertised to agents through `SPARQL_ENDPOINT_<NAME>`
(and optional `SPARQL_ENDPOINT_<NAME>_DESC`) environment variables on the
`retinue` service, with their hostnames listed in `SPARQL_NO_PROXY` (in `.env`)
so queries bypass the egress-audit proxy.

Your chamber data lives in separate repositories and is cloned into the shared
`chambers` volume at first start. Chambers to mount are declared in
`chambers.json`; each chamber's plugin (if any) is autodetected from its
`.retinue/.claude-plugin/plugin.json`, and the entrypoint generates
`.claude-plugin/marketplace.json` from those at startup.

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) with Compose
- A [Claude.ai](https://claude.ai) account (used to log in to Claude Code on first start)
- A server reachable from the internet on ports 80 and 443, for the shipped
  Traefik (see [Public access](#public-access-the-shipped-traefik-and-forgejo))
- Only for chambers kept on GitHub: a GitHub personal access token with `repo`
  scope. Chambers without a remote get one in the shipped Forgejo.

## Installation

### With the bootstrapper

On a Linux server you can reach over SSH, paste this line into a terminal on
your own computer (bash, zsh or PowerShell), with your server's login in place
of `root@203.0.113.7`:

```sh
ssh -t -o ExitOnForwardFailure=yes -L 8787:/run/retinue-bootstrapper.sock root@203.0.113.7 'B=/usr/local/bin/retinue-bootstrapper; S=; [ $(id -u) = 0 ] || S=sudo; [ -x $B ] || $S curl -fsSLo $B https://github.com/Retinue-OS/retinue/releases/download/bootstrapper/retinue-bootstrapper-$(uname -m) && $S chmod 755 $B && exec $S $B --socket /run/retinue-bootstrapper.sock --port 8787'
```

Open the link it prints. The page installs Docker and Retinue, sets the
domain, the dashboard's sign-in and what runs, and starts the stack; later the
same line brings it back to add or remove gateways and chambers, change any
setting, and update.

Step by step, from ordering a server to the first sign-in:
[docs/installing.md](docs/installing.md). How the bootstrapper works:
[bootstrapper/README.md](bootstrapper/README.md).

### By hand

```bash
git clone https://github.com/retinue-os/retinue.git
cd retinue
cp .env.example .env
```

Edit `.env` and fill in your values:

```
ANTHROPIC_API_KEY=sk-ant-...
COMPOSE_PROFILES=edge,forge
RETINUE_DOMAIN=203-0-113-7.nip.io
TRAEFIK_BASIC_AUTH_USERS=user:$$apr1$$...$$...
FORGEJO_OWNER_USER=owner
SIGNAL_ACCOUNT=+15551234567
```

### Public access: the shipped Traefik and Forgejo

Two compose profiles, both on in `.env.example`, give a fresh server
everything it needs to be reached from a phone:

- **`edge`: Traefik.** Terminates TLS with Let's Encrypt certificates
  (TLS-ALPN challenge, over port 443) and routes the public host names to the
  services: the dashboard at `RETINUE_DOMAIN`, the letterbox at `inbox.`,
  Forgejo at `git.`, the Ask-Ara connector at `ara.` (with `ARA_MCP_ENABLED`)
  and SMS at `sms.` (with the `sms` profile). Its routes are files in
  [`deploy/traefik/edge/`](deploy/traefik/edge/), rendered for
  `RETINUE_DOMAIN` at start; it does not read the Docker socket. Every route
  but SMS's goes through the same sign-in: a client certificate or the
  basic-auth password.
- **`forge`: Forgejo**, the chambers' own Git host. Every chamber that is a
  repository without a remote gets a private repository there as `origin`,
  pushed by the agents as the `retinue` account
  ([`scripts/forgejo-chambers.py`](scripts/forgejo-chambers.py)); chambers
  with a remote of their own keep it. At `https://git.<RETINUE_DOMAIN>/` the
  dashboard's sign-in opens Forgejo as `FORGEJO_OWNER_USER`, its
  administrator, to browse files, history and diffs. It is a second copy on
  the same disk, not a backup: add a push mirror to Codeberg, GitHub or
  another host in the repository's settings.

`RETINUE_DOMAIN` needs no registration: `203-0-113-7.nip.io` resolves to
203.0.113.7, and so does every subdomain of it. With a domain of your own,
point the name and its wildcard (`*.retinue.example.com`) at the server.

A host that already runs a reverse proxy leaves `edge` out of
`COMPOSE_PROFILES`, or keeps it behind that proxy with TLS passthrough; see
[`deploy/traefik/README.md`](deploy/traefik/README.md), "Hosts that already
run a proxy".

### Claude-compatible model gateways

Retinue invokes Claude Code for its interactive session, web gateway, and
scheduled agent jobs. Claude Code can use a Claude-compatible endpoint in place
of Anthropic. This keeps Retinue's tools, plugins, permissions, and workflows
unchanged while allowing an Ollama local or cloud model to provide inference.

A longer operator guide — picker, `think:false`, tool drop, output caps,
and why a tag that answers `pong` can still dump word salad as Ara — is
[`docs/ollama.md`](docs/ollama.md).

For Ollama, add the following to `.env` and select a model available from your
Ollama server or Ollama Cloud:

```dotenv
ANTHROPIC_AUTH_TOKEN=ollama
ANTHROPIC_API_KEY=
ANTHROPIC_BASE_URL=http://ollama:11434
RETINUE_CLAUDE_MODEL=qwen3.5
```

`ANTHROPIC_BASE_URL` may instead point at any Claude-compatible gateway. The
optional `RETINUE_CLAUDE_MODEL` is passed as `--model` to every Claude Code
process Retinue starts by default, so dashboard conversations, scheduled jobs,
and the dashboard's voice-input cleanup pass (`TRANSCRIPT_CLEANUP_MODEL`, which
falls back to it) all use the same selected model unless a job or thread pins
its own. Claude Code remote-control sessions are tied to a Claude.ai login and
are served by `api.anthropic.com` only, so they are disabled whenever
`ANTHROPIC_BASE_URL` points anywhere else — including when
`RETINUE_GATEWAY_USES_CLAUDE_OAUTH=true` carries the Claude.ai sign-in through
the gateway, where a session would connect to nothing and rotate the shared
OAuth tokens out from under itself (`docs/claude-auth.md`). Omit all four
settings to retain the default Claude Code authentication and remote-control
session. The optional Claude Code remote gateway is the exception: it
ignores these settings, reaches `api.anthropic.com` with a sign-in of its own,
and so offers remote sessions in a gateway deployment too
([below](#the-claude-code-remote-gateway-optional)).

OpenRouter exposes a Claude-compatible Messages API. For example, to use
OpenAI's GPT-4o through OpenRouter:

```dotenv
ANTHROPIC_AUTH_TOKEN=sk-or-v1-...
ANTHROPIC_API_KEY=
ANTHROPIC_BASE_URL=https://openrouter.ai/api
RETINUE_CLAUDE_MODEL=openai/gpt-4o
```

Keep the OpenRouter token only in the deployment's untracked `.env` file.

#### Claude Code subscription first, OpenRouter fallback

The included `litellm` service supports Claude Code Pro/Max subscriptions with
OpenRouter failover. It forwards Claude Code's OAuth token only to Anthropic;
LiteLLM retains the OpenRouter key and retries there when the subscription
request fails (for example, due to a burst-rate limit or upstream error).

LiteLLM also feeds the dashboard's conversation-model picker from the models
it currently advertises (`GET /model/info` and `GET /v1/models`). Ollama tags
do not come from LiteLLM's catalog, which is often a static or stale list:
when an Ollama URL is configured (`RETINUE_OLLAMA_URL`, `OLLAMA_API_BASE`,
`OLLAMA_HOST`) or the primary model is an `ollama/…` id, the gateway asks
Ollama itself via `GET /api/tags` and those live tags replace LiteLLM's
`ollama/*` entries. `retinue_picker` / `retinue_label` can still name or hide
a route; they are not required.

```dotenv
ANTHROPIC_AUTH_TOKEN=
ANTHROPIC_API_KEY=
ANTHROPIC_BASE_URL=http://litellm:4000
ANTHROPIC_CUSTOM_HEADERS=x-litellm-api-key: Bearer sk-retinue-...
RETINUE_CLAUDE_MODEL=retinue-claude
RETINUE_GATEWAY_USES_CLAUDE_OAUTH=true
LITELLM_MASTER_KEY=sk-retinue-...
LITELLM_PRIMARY_MODEL=anthropic/claude-opus-5-5
LITELLM_FALLBACK_MODEL=openrouter/anthropic/claude-sonnet-4
OPENROUTER_API_KEY=sk-or-v1-...
```

After starting the stack, run `docker compose run --rm retinue interactive`,
start `claude`, and choose **Claude account with subscription** to authorize
the container. The OAuth token stays in the persistent `retinue-root` volume.

The LiteLLM Admin UI is available at `https://litellm.<your-domain>/ui` when a
deployment routes the `litellm` service through Traefik. It uses the same
client-certificate/basic-auth middleware as the Retinue dashboard. Its
PostgreSQL database is internal-only and stores LiteLLM configuration and logs
— and, with `store_model_in_db` enabled, the models added through the admin UI,
including any provider API keys they carry (encrypted with `LITELLM_SALT_KEY`,
falling back to the master key; see `.env.example`).

Any chamber repository URLs your deployment clones are supplied via
`chambers.json` (a `url`, or a `url_env` naming an environment variable you set
here) — see [Deployment](#deployment-declaring-your-chambers).

Generate `TRAEFIK_BASIC_AUTH_USERS` with an `htpasswd`-compatible hash (for
example via `htpasswd -nb <user> <password>` and doubling `$` signs when
copying into `.env`). This guards only the public gateway; container-to-container
access on the internal Docker network still reaches the backend `retinue` service
directly without authentication.

#### Client-certificate auth (alternative to the password)

The public router accepts **either** a TLS client certificate **or** the basic-auth
password above. Install a certificate in your browser and you skip the password
prompt entirely. Mechanics:

- Traefik verifies any presented client certificate against a small client CA and
  forwards it to the gateway; the gateway's `/auth` endpoint authorizes on a valid
  certificate and otherwise falls back to the basic-auth prompt. Certificates are
  *optional* (`VerifyClientCertIfGiven`), so existing password access is unchanged.
- Issue a browser `.p12` with `scripts/gen-client-cert.sh` (creates the CA on first
  run). Optionally pin the certificate's CN via `GATEWAY_CLIENT_CERT_CN`.
- The shipped Traefik turns the option on by itself once
  `deploy/traefik/dynamic/retinue-client-ca.crt` exists (restart `traefik`).
  A Traefik of your own needs a one-time wiring (a file-provider TLS option +
  the client CA), described in
  [`deploy/traefik/README.md`](deploy/traefik/README.md) — TLS options cannot
  be set through Docker labels, so they live there.

## Messaging accounts

A messaging account (a Signal number, a linked WhatsApp device, or a Telegram
user account) has exactly one purpose, fixed by configuration and never
inferred from a message's content. Set it with `SIGNAL_GATEWAY_MODE` (Signal),
`WHATSAPP_GATEWAY_MODE` (WhatsApp), or `TELEGRAM_GATEWAY_MODE` (Telegram):

| Mode | The account is… | Inbound handling | Reply to sender? |
|------|-----------------|------------------|------------------|
| `control` | a control channel for operating Retinue (the classic gateway) | run as a prompt to Ara | yes — voice/text on the same channel |
| `inbox` *(default)* | one of the user's own message sources, like an e-mail inbox | shown in its chat on the dashboard and pushed as the user's incoming mail; a model turn only for a VIP or an instructed sender (the triage skill is the fallback when the chat surface cannot take a message) | no |

The default is `inbox`, so an account left unconfigured **cannot drive the
system** — exposure defaults closed. Turning an account into a control channel is
an explicit opt-in (`SIGNAL_GATEWAY_MODE=control`) and still requires the sender
to be on the accepted-requesters allowlist (below). Because the mode is a
property of the account, no session ever has to decide whether an incoming
message is a system instruction or user mail.

### Linking a Signal account

Each account must be authenticated once with signal-cli before its gateway can
send or receive. Run the command against the account's service so it writes into
that service's `signal-data` volume (below), where it then persists:

- **A number you control exclusively** (e.g. Ara's own control number) — register
  it, then confirm with the SMS/voice code:

  ```bash
  docker compose run --rm signal-gateway signal-cli -a +15551234567 register
  docker compose run --rm signal-gateway signal-cli -a +15551234567 verify 123456
  ```

- **The user's existing Signal account** (typical for an `inbox` source) — link
  the gateway as a secondary device:

  ```bash
  docker compose run --rm signal-gateway signal-cli -a +15557654321 link -n retinue
  ```

  This prints a `sgnl://linkdevice?...` URI; render it as a QR code and scan it
  from the phone's Signal app under *Settings → Linked devices*.

For an account added in the override, use its service name in place of
`signal-gateway` (e.g. `signal-gateway-personal`).

### Account data (the `signal-data` volume)

Each gateway runs one [signal-cli](https://github.com/AsamK/signal-cli) instance,
which keeps that account's registration — identity keys, the linked-device
session, and delivery state — under `/root/.local/share/signal-cli`. The base
compose mounts the named `signal-data` volume there so this state **survives
container restarts**; without it you would have to re-link the account (see
[Linking a Signal account](#linking-a-signal-account)) after every restart.

**Every account needs its own volume.** Do not point two gateways at the same
`signal-data` volume: signal-cli takes an exclusive lock on the data directory,
so two processes sharing it would collide, and the second account's keys would
overwrite the first. When you add an account (below) you give its service a
fresh named volume mounted at the same path.

### Adding more accounts

The base `signal-gateway` service is account #1, configured from `.env`
(`SIGNAL_ACCOUNT`, `SIGNAL_GATEWAY_MODE`, …). To add further accounts, declare
one extra service per account in your deployment's `docker-compose.override.yml`
— the same file that carries the rest of your deployment wiring. Each extra
service reuses the base image via `extends`, then overrides just what differs:
its own `SIGNAL_ACCOUNT`, its `SIGNAL_GATEWAY_MODE`, and its **own** named
`signal-data` volume.

For example, to keep Ara's control number as account #1 (in `.env`) and add the
user's personal number as an `inbox` source:

```yaml
# docker-compose.override.yml
services:
  # Account #2: the user's personal number, an inbox source shown as chats.
  signal-gateway-personal:
    extends:
      file: docker-compose.yml
      service: signal-gateway
    environment:
      - SIGNAL_ACCOUNT=+15557654321      # this account's own number (E.164)
      - SIGNAL_GATEWAY_MODE=inbox        # the user's own mail: no reply
    volumes:
      - signal-data-personal:/root/.local/share/signal-cli   # its OWN volume
      - piper-data:/models
    networks:
      - agents

volumes:
  signal-data-personal:
```

`extends` inherits the build, ports, and remaining environment from the base
service; the block above only names what is different for account #2. Add as
many such services as you have accounts — a full example is in
[`docker-compose.override.example.yml`](docker-compose.override.example.yml).
The `whatsapp-gateway` and `telegram-gateway` services follow the same
one-service-per-account shape (each with its own `*_GATEWAY_MODE` and its own
data volume).

### WhatsApp accounts

WhatsApp is reached through the sibling `whatsapp-gateway` service, which owns a
linked-device WhatsApp Web session (via the neonize/whatsmeow bridge) the same
way `signal-gateway` owns a signal-cli account. It has the identical `control`
vs `inbox` mode model (`WHATSAPP_GATEWAY_MODE`, default `inbox`), the identical
email-style outbound send-control (`WHATSAPP_SEND_POLICY`, keyed — like
`EMAIL_SEND_POLICY` — by the **sending** identity, this gateway's own
`WHATSAPP_ACCOUNT` number, not the recipient; an undeclared account defaults to
`verify`), and surfaces its pending sends on the same `/sends` approval page.
Link the device once: start the
service and scan the pairing QR — shown on the dashboard's
[`/gateways` page](#connection-monitoring--re-pairing-gateways) and printed to
the service logs (`docker compose logs -f whatsapp-gateway`) — from the phone
under *Settings → Linked devices*. The session persists in the `whatsapp-data`
volume.
Agents send with `scripts/whatsapp-push.py` and resolve contacts with
`scripts/whatsapp-contacts.py`.

Sends to a **first-contact recipient** (a number whose device list the bridge
has not cached) can stall in the usync device-list lookup while the link — and
`/health` — stay green. The gateway handles this itself: on a usync failure it
retries against the recipient's **LID** when the store knows one (any contact
who has messaged this account before — that path delivers where the raw-number
lookup stalls), then once more after a backoff (`WHATSAPP_SEND_USYNC_RETRIES`,
default 1; `WHATSAPP_SEND_USYNC_BACKOFF`, default 15 s), without ever re-sending
the parts of a multi-part send that already went out. If every attempt fails,
the pending send terminates with a clear error on `/sends`, and `/health`
reports `recipient_lookup_ok: false` (shown as a warning on `/gateways`; the
evidence decays after `WHATSAPP_RECIPIENT_LOOKUP_TTL`, default 30 min, since it
cannot be re-probed safely).

### Telegram accounts

Telegram is reached through the sibling `telegram-gateway` service, which logs in
as the user's **own Telegram account** — an MTProto user client (Telethon), not a
bot. Acting as the user is what makes it fit for purpose: it can message any of
the user's contacts *as them*, read the user's own incoming DMs (so `inbox` mode
genuinely mirrors the user's Telegram mail), and enumerate the real contact
directory — the same account access an MCP user client has, but with the
credentials isolated in the container. Same `control`/`inbox` mode model
(`TELEGRAM_GATEWAY_MODE`, default `inbox`) and the same email-style send-control
(`TELEGRAM_SEND_POLICY`, keyed by the **sending** identity — this account,
`TELEGRAM_ACCOUNT`, defaulting to the account's `@username`/phone; since it is the
user's own account the fail-safe default means every send needs approval unless
granted), surfaced on the same `/sends` page.

Set it up once:

1. Create an MTProto app at [my.telegram.org](https://my.telegram.org) → *API
   development tools*; put the `api_id`/`api_hash` in `TELEGRAM_API_ID` /
   `TELEGRAM_API_HASH` and the number in `TELEGRAM_PHONE`.
2. Log in interactively (writes the session into the `telegram-data` volume;
   prompts for the code Telegram sends, and the 2FA password if set):

   ```bash
   docker compose run --rm -it telegram-gateway python3 /app/telegram-gateway.py login
   ```

Thereafter the service starts non-interactively from the stored session. Agents
send with `scripts/telegram-push.py` and resolve chats with
`scripts/telegram-contacts.py` (recent chats first, contact directory as
fallback). Session state persists in the `telegram-data` volume.

Each new account must be linked once before it can send or receive — see
[Linking a Signal account](#linking-a-signal-account).

### Sending from a specific account

Outbound pushes are addressed to a **gateway service**, not to an account
number: each `signal-gateway` service owns one account and exposes its own
`/send` endpoint on the `agents` network at `http://<service-name>:8090/send`.
So the choice of "which account do I send from" is the choice of *which
gateway's send URL you post to*:

- **Default** — `scripts/signal-push.py` posts to `SIGNAL_GATEWAY_SEND_URL`
  (default `http://signal-gateway:8090/send`, i.e. account #1). This is the
  right identity for system messages (alerts, escalations, daily briefings).
- **A specific account** — point the client at that account's service with
  `--url`, e.g. to send from the personal account added above:

  ```bash
  scripts/signal-push.py --url http://signal-gateway-personal:8090/send \
      --recipient +15551112222 "…"
  ```

`--recipient` chooses *who receives* the message (defaulting to
`SIGNAL_DEFAULT_RECIPIENT`); `--url` chooses *which account it comes from*.

### Outbound send-control (`SIGNAL_SEND_POLICY`)

Outbound Signal messages are gated by a policy that mirrors `EMAIL_SEND_POLICY`
exactly. As with e-mail, the category is keyed by the **sending identity** — this
gateway's own `SIGNAL_ACCOUNT` number — **not** the recipient: what governs
whether an agent may post autonomously is which number the message goes out *as*,
not who it is addressed to. (Who may message *in* to drive the system is the
separate inbound control — the accepted-requesters allowlist, control mode only.)
`SIGNAL_SEND_POLICY` is a JSON array of `{number, category}` entries keyed by the
sending account (E.164 number, `"*"` as a wildcard default):

- `allow` — send directly, no confirmation (e.g. a dedicated agent number).
- `trust` — send directly only when `signal-push.py` passes `--user-approved`
  (used when the user explicitly requested the send in a conversation);
  otherwise the send falls back to the `verify` flow.
- `verify` — register the message as a **pending send**; it is transmitted only
  after explicit approval on the web gateway's `/sends` page.

An account matching no entry and no `"*"` wildcard falls back to `verify`
(fail-safe, same default as e-mail), so an undeclared account can never post
autonomously. So: a dedicated agent number (an agent persona's own) can be `allow` while the
user's own linked number stays `verify`.

```bash
# Recipients matched by a verify/trust policy return a pending-approval notice
scripts/signal-push.py --recipient +15551112222 "Draft reply to review"
# → signal-push: send queued for approval (id=…)
#   signal-push: take it back before approval with signal-push.py --retract …
#   signal-push: approve or deny at https://agents.example.com/sends/signal-gateway/…

# Retract it before the user decides (every push CLI takes --retract)
scripts/signal-push.py --retract <id>
```

Pending Signal sends appear on `/sends` alongside e-mail approvals; the
web-gateway fetches them from the signal-gateway's token-gated `/pending-sends`
API (`SIGNAL_GATEWAY_BASE_URL`) and proxies the allow/deny action back to it.
The agent's own `--retract` goes straight to the gateway
(`POST /pending-sends/<id>/retract`, status `retracted`); see
`docs/messaging.md`, "Retracting a queued send".
Approval is **asynchronous** on all messenger gateways: the gateway answers
`status: sending` immediately and delivers in the background, and the approval
page live-refreshes until the terminal status — so a slow send (a large
document upload, a first-contact device-list lookup, Signal's voice synthesis)
shows `sending → sent`, or the gateway's real error string on failure, instead
of tripping the proxy timeout into a misleading "gateway unreachable".
`SEND_APPROVAL_BASE_URL` sets the public host used to build the approval link
returned to the caller. The `/sends/<slug>/…` segment is the gateway's own
Docker **service name** — derived on the gateway from the request's Host header
and on the web-gateway from the hostname of the registered base URL, so the two
always agree and an extra account (e.g. `signal-gateway-personal`, enrolled via
`MESSENGER_GATEWAYS`) gets working approval links with no slug configuration.

### Reading the roster (`/recent-chats`, `/contacts`, `/groups`)

Sending a message first requires resolving a name (e.g. "Jane Doe") to a
number — the contact-lookup step. The gateway exposes the account's own roster
for this over three token-gated `GET` endpoints on the `agents` network:

- `GET http://<service-name>:8090/recent-chats` → `{"recent_chats": [{number, uuid, name, last_seen}, …]}`
- `GET http://<service-name>:8090/contacts` → `{"contacts": [{number, uuid, name}, …]}`
- `GET http://<service-name>:8090/groups` → `{"groups": [{id, name}, …]}`

`/contacts` and `/groups` are backed by `signal-cli listContacts` / `listGroups`
and serialized through the same lock as the receive loop, so they never race it.
`/recent-chats` is different: signal-cli keeps no queryable message history, so
the gateway builds its own — it records each inbound sender (identifiers, the
envelope's name, a last-seen time) as messages arrive, most-recent-first,
persisted on the pending-sends volume. This is the gateway's stand-in for
"recent conversations".

The [messaging-contact-lookup](.claude/skills/messaging-contact-lookup) skill
mandates **recent conversations first, the contact directory only as a
fallback**. `scripts/signal-contacts.py` (mirrors `signal-push.py`: `--url`
picks the account/gateway, `SIGNAL_GATEWAY_TOKEN` authorizes) implements exactly
that order — a name query hits `/recent-chats` first and only falls back to
`/contacts` on a miss. Each result carries a `source` field so the caller knows
which layer answered:

```bash
# Resolve a name: recent chats first, directory as fallback (the default)
scripts/signal-contacts.py --url http://signal-gateway-personal:8090 --query doe
# → [ { "number": "+15551112222", "uuid": "…", "name": "Jane Doe",
#       "last_seen": 1752…, "source": "recent-chats" } ]

scripts/signal-contacts.py --query doe --contacts  # force the directory, skip recent
scripts/signal-contacts.py --all               # dump recent chats
scripts/signal-contacts.py --all --contacts    # dump the contact directory
scripts/signal-contacts.py --groups            # list groups on account #1
```

This is what lets an agent look up a contact and send in one flow. The gateway
is the sole Signal contact path and works in scheduled/headless sessions. The
endpoints are **read-only** — they never send.

### Accepted requesters

In **`control`** mode the gateway only answers requests from allowlisted
requesters when `on-behalf-of` is present. Any chamber may contribute an
`accepted-requesters.txt` at its root (one requester identity URI per line);
the gateway unions them all. Empty
lines and `#` comments are ignored; comma-separated values on a line are
supported. For phone-number identities, use `tel:` URIs (for example
`tel:+15551234567`). The Signal gateway sends sender numbers as `tel:`
URIs in `on-behalf-of`; requests without `on-behalf-of` skip this check. If no
allowlist entry exists, requests with `on-behalf-of` are rejected. To use a
single explicit file instead, set `ACCEPTED_REQUESTERS_PATH` in `.env`.

**`inbox`** accounts do not use the allowlist: their messages are the user's own
incoming mail, processed under the owner's session and never run as prompts, so
the external sender is never treated as an authorised requester.

### Connection monitoring & re-pairing (`/gateways`)

Linked-device sessions die silently: the phone unlinks the device, a Telegram
session gets revoked — and without monitoring nobody notices until a
correspondent complains that their messages go unanswered. Three pieces close
that gap:

- **Honest health.** Every messenger gateway's `GET /health` reports its real
  link state (`connected`, plus an `error` explaining why not): Signal derives
  it from the receive poll loop, WhatsApp from the bridge's
  connected/logged-out events **plus a periodic info-query (usync) probe** —
  the bridge can hold a live socket while outbound IQ queries are wedged, in
  which case every send to a recipient without a cached device list fails, so
  `connected` means "can actually send", not "socket is open"
  (`WHATSAPP_IQ_PROBE_SECONDS`, default 60; `WHATSAPP_IQ_PROBE_FAILURES`,
  default 2; on a sustained wedge the gateway also tears its connection down to
  force a reconnect, at most once per `WHATSAPP_IQ_RECONNECT_BACKOFF` seconds,
  default 600, and exits for a container restart when `WHATSAPP_IQ_EXIT_AFTER`
  teardowns, default 2, brought no probe back; a once-linked session that stays
  disconnected for `WHATSAPP_LINK_DOWN_EXIT` seconds, default 900, also exits
  for a restart, since the link does not always come back by itself) — and Telegram from the MTProto connection plus a
  periodic session probe (which catches a session revoked from another device).
  The mail gateway reports whether its last IMAP login and poll succeeded —
  and, when it is not the mailbox that holds it (the mirror waiting for the
  e-mail policy file, or stopped on a fault of its own), names that in
  `blocked`.
  An unconfigured channel reports `configured: false` and idles instead of
  crash-looping — the mail gateway too while `MAIL_GATEWAY_TOKEN` is unset or
  `MESSENGER_BUILTIN_CHANNELS` leaves out `email`, its `/health` saying which.
- **The monitor.** `scripts/gateway-monitor.py` (forked by the entrypoint in
  the `retinue` container) polls every configured gateway's `/health` once a
  minute. After five consecutive failures (about five minutes) it notifies the user through the
  existing inbound-message mechanism — a dashboard conversation, which Web-
  Pushes the user's devices like any incoming message — linking to the
  re-pairing page. It reminds every 6 h while the outage lasts and records the
  recovery in the same thread quietly (no push, no unread badge), then
  archives and mutes that thread — it is obsolete — unless the user starred it. Tunables (all optional):
  `GATEWAY_MONITOR_INTERVAL`, `GATEWAY_MONITOR_FAILURES`,
  `GATEWAY_MONITOR_REMIND_SECONDS`, `GATEWAY_MONITOR_UNFILED_SECONDS` (how long
  a mail the mail gateway sent may lack its copy in the Sent folder before a
  notice says so; default 1 h), `GATEWAY_MONITOR_IGNORE` (comma-separated
  slugs to skip, e.g. a deliberately unlinked channel). It watches the same
  registry `/sends` uses — the built-in channels named in
  `MESSENGER_BUILTIN_CHANNELS` (default: all five — SMS only where
  `SMS_GATEWAY_BASE_URL` is set, e-mail's mail gateway where
  `MAIL_GATEWAY_BASE_URL` is, which the base compose sets; a deployment that
  pins the set must add `email` to it, in `.env`, to get mail chats) plus any
  `MESSENGER_GATEWAYS` extras. A mail gateway's notices say the mail server
  refused the login or cannot be reached, never to re-pair a phone — and
  where its `/health` says what else holds it (`blocked`), that it is waiting
  for its setup or stopped on a fault of its own, with the gateway's own
  reason; an outage that turns from one kind into another is told when it
  does, in the same thread.
- **Re-pairing from the phone.** The dashboard page **`/gateways`** (behind the
  same edge auth as the rest) shows each gateway's live state and, for a
  disconnected one, the pairing QR code — proxied from the gateway's
  token-gated `GET /qr` endpoint, so no `docker logs` or `docker cp` is needed.
  WhatsApp serves the QR its bridge emits when unlinked; Signal starts a
  `signal-cli link` attempt on demand (device name `SIGNAL_DEVICE_NAME`,
  default `retinue`); Telegram runs Telethon's QR login (a 2FA-protected
  account additionally needs `TELEGRAM_2FA_PASSWORD`, or the one-time
  interactive login above).
- **Signal roster sync.** A linked device learns the account's contacts and
  groups only when the phone sends a sync, and the phone sends one only when
  asked. The Signal gateway asks (`signal-cli sendSyncRequest`) on every
  start, after every successful (re)link, and — at most once per
  `SIGNAL_ROSTER_SYNC_INTERVAL` seconds, default 3600 — whenever a message
  arrives from a group the roster does not know. Without it `listGroups` and
  `listContacts` stay empty for the life of the link, group chats on the
  dashboard are titled by their raw id, and contact lookup before a send
  misses. The phone must be online to answer; the names then show up on the
  first message from that group after the gateway's group-name miss retry
  (up to 60 seconds after the previous lookup) — a message sooner than that
  still shows the raw id.

## Calendar (CalDAV)

The `caldav-gateway` service reads and writes a real calendar, modeled exactly
like a messenger channel: it owns the CalDAV credentials in its own container
(no `mcp__*` tool, nothing in agent context), and outbound writes go through the
same `allow`/`trust`/`verify` send-control model as e-mail and the messenger
gateways, with pending events approvable on the same `/sends` page. This replaces
the old workarounds for "put this on my agenda" — a downloaded `.ics` file the
phone won't hand to the calendar app, or an "add to calendar" web link that only
works for Google Calendar. Reading the calendar goes through the same gateway
(`scripts/caldav-read.py`), so an agent can check what is already there before
proposing anything.

**Provider-agnostic by design.** The backend is selected purely by
configuration (`CALDAV_SERVER_URL`/`CALDAV_USERNAME`/`CALDAV_PASSWORD`/
`CALDAV_CALENDAR_ID`) through a generic RFC 4791 client library
([`caldav`](https://pypi.org/project/caldav/)) — there is no provider-specific
code path anywhere in `scripts/caldav-gateway.py`. Zoho (one common choice,
since it offers CalDAV) is just one configured endpoint among any others; set
up your account's app password and CalDAV URL per your provider's own docs and
put them in `.env` (see `.env.example`):

```bash
CALDAV_SERVER_URL=https://caldav.example.com/dav/you@example.com/
CALDAV_USERNAME=you@example.com
CALDAV_PASSWORD=            # an app password, never your normal login password
CALDAV_CALENDAR_ID=         # optional: id/URL/display name; unset = the default calendar
CALDAV_ACCOUNT=default      # the sending-identity label CALDAV_SEND_POLICY keys on
CALDAV_READ_DEFAULT_DAYS=30 # optional: window a read covers when it names no end
CALDAV_READ_MAX_EVENTS=500  # optional: cap on events per read response (not per query)
```

**Google Calendar, read only.** Google's CalDAV server takes OAuth only, not
an app password ("Sign in with Google" is issue #489). Until then a Google
calendar is connected through its *Secret address in iCal format* (Google
Calendar → Settings → the calendar → Integrate calendar):

```bash
CALDAV_ICS_URL=https://calendar.google.com/calendar/ical/you%40gmail.com/private-…/basic.ics
```

It is used while `CALDAV_SERVER_URL` is unset. Reads (`/calendars`, `/events`,
`/event`) come from that feed, downloaded at most every
`CALDAV_ICS_CACHE_SECONDS` (300), with recurring events expanded as usual;
`/calendars` reports `read_only: true` and no write target. `/create-event`
writes nothing: it answers `{"status": "ics", "ics": …, "filename": …}`, the
event as an `.ics` file (times in UTC), which `caldav-push.py` saves under
`--ics-dir` (default `/tmp/retinue-events`) for the agent to attach to its
reply. No send policy applies, since nothing reaches the calendar until the
user imports the file. The address is a secret in itself: whoever has it
reads the calendar.

The containers run on UTC, so a deployment whose owner does not should name its
zone — the approval page and the `/sends` index render every event time in it:

```bash
RETINUE_DISPLAY_TZ=Europe/Zurich   # optional; falls back to TZ, then UTC
```

This is presentation only: it changes how a stored time is *shown*, never what
is written. An event that carries a UTC offset is converted into this zone and
labelled with it ("Fri 18 Sep 2026, 18:00 CEST"); a time written without an
offset is taken as already local and labelled with none. An unknown zone name
falls back to UTC rather than failing the page.

Like the messenger gateways, `CALDAV_ACCOUNT` is a property of the *gateway
instance*, not of any request — one service writes to one calendar. A
deployment wanting a second calendar (say, a dedicated "agenda reminders"
calendar the agent may write to without approval) runs a second
`caldav-gateway-*` service via `extends`, the same
[Adding more accounts](#adding-more-accounts) pattern used for a second Signal
number, with its own credentials and its own `CALDAV_ACCOUNT`.

### Outbound send-control (`CALDAV_SEND_POLICY`)

`CALDAV_SEND_POLICY` mirrors `SIGNAL_SEND_POLICY` / `EMAIL_SEND_POLICY`
exactly, keyed by the **sending identity** (`CALDAV_ACCOUNT`, i.e. which
configured calendar a write targets) rather than any per-request field:

- `allow` — write directly, no confirmation (e.g. a dedicated reminders calendar).
- `trust` — write directly only when `caldav-push.py` passes `--user-approved`;
  otherwise the write falls back to the `verify` flow.
- `verify` — register the event as a **pending** write; it is created only
  after explicit approval on the web gateway's `/sends` page.

An account matching no entry and no `"*"` wildcard falls back to `verify`
(fail-safe, same default as e-mail), so an undeclared calendar can never be
written to autonomously.

```bash
scripts/caldav-push.py "Dentist" --start 2026-09-03T14:00:00 --end 2026-09-03T14:30:00 \
    --tz Europe/Zurich
# → caldav-push: event queued for approval (id=…)
#   caldav-push: approve or deny at https://agents.example.com/sends/caldav-gateway/…

scripts/caldav-push.py "Conference" --start 2026-09-10 --end 2026-09-12 --all-day \
    --description "Keynote at 9am"
```

A timed event must state its zone; a naive time is ambiguous and the gateway
answers it with a 400 instead of guessing one. Name the zone with `--tz`
(an IANA name — the client then resolves summer or winter time for the
event's date), or give an explicit offset (`+02:00`, or a trailing `Z`). All-day
events take plain dates. The approval card shows times in `RETINUE_DISPLAY_TZ`,
labeled by the zone's name (`16:00 – 16:45 Europe/Zurich`) rather than its
season-dependent abbreviation.

The approval card describes the **event**, not a message: its title, when it
runs (a same-day event as `Thu 03 Sep 2026, 14:00 – 14:30`, an all-day one as a
span of days through its last covered day), which calendar it would land in,
and its description — a pending write is only approvable if the user can see
what would be written — naming the calendar the write would actually land in
(the request's own target, else the configured `CALDAV_CALENDAR_ID`). Under it
the card reads back **what is already in the calendar** on those days through
the same `GET /events` endpoint, account-wide (`calendar_id=*`, since "am I
free?" is not a single calendar's answer), with anything sharing time with the
proposal marked `overlaps`, so a double booking is visible without leaving the
page. The read is bounded in time and size and a calendar that cannot be read
says so, with the write still approvable or deniable.

Approval is **asynchronous**, same as the messenger gateways: the gateway
answers `status: sending` immediately and writes in the background, so a slow
CalDAV round trip shows `sending → approved` on the approval page instead of
tripping the proxy timeout.

### Reading the calendar

A calendar an agent can only write to is half a calendar: "am I free Thursday?",
"what did we agree on?" and "is this already in the agenda?" all need the other
direction. The gateway answers three token-gated read endpoints —
`GET /calendars`, `GET /events`, `GET /event?uid=…` — and
`scripts/caldav-read.py` is their client, the calendar counterpart of
`signal-contacts.py`:

```bash
# The next 30 days across every calendar on the account
# (output is JSON unless --text asks for the compact rendering shown here)
scripts/caldav-read.py --text
# → 2026-09-13T09:00:00 → 2026-10-13T09:00:00: 2 event(s)
#     2026-09-21T14:00:00 – 2026-09-21T14:30:00  Dentist  @ Bahnhofstrasse 1  [Personal]
#     2026-09-23  Conference  [Work]  (all day)  (recurring)

scripts/caldav-read.py --start 2026-09-20 --end 2026-09-26     # one explicit window
scripts/caldav-read.py --days 90 --query dentist               # search the text fields
scripts/caldav-read.py --calendars                             # what exists, and where writes land
scripts/caldav-read.py --uid 7f3c…@example.com                 # one event, by the uid a write returned
```

What is worth knowing about the semantics:

- **Reads carry no send policy.** `CALDAV_SEND_POLICY` governs what an agent may
  *change* in the user's calendar; a read changes nothing, so it is gated by the
  gateway token alone and never queues on `/sends`. The credentials stay in the
  gateway container either way.
- **A read spans the account by default**, where a write needs one target: with
  no `CALDAV_CALENDAR_ID` and no `--calendar-id`, a read covers every calendar on
  the account, and each event says which one it came from. `--calendar-id '*'`
  forces that even when the gateway is configured for a single calendar.
- **Recurring events come back expanded** into the instances that fall inside the
  window (so "is Thursday taken?" gets a straight answer), each flagged
  `recurring`. Should expansion fail — servers and `caldav` releases differ in
  where and how well they do it — the read falls back to the plain time-range
  query rather than erroring, and the series comes back unexpanded.
- **The window is half-open, `[start, end)`** — that is what a CalDAV time-range
  query is, and its bounds are whole seconds. A bare `--end` date becomes the
  following midnight, so `--start 2026-09-20 --end 2026-09-20` reads the whole
  20th with no gap in its last second; an end at or before the start is an empty
  window and so a 400. The `range` in the response echoes the window queried.
- **Five fields round-trip into a write**: `summary`, `start`, `end`, `all_day`
  and `description` carry the names and conventions `/create-event` takes,
  including an all-day `end` reported as the exclusive iCalendar `DTEND`, so a
  read result can be handed straight back. The rest — `location`, `status`,
  `uid`, `recurring`, the calendar identity — is **read-only**: `/create-event`
  neither accepts nor preserves it.
- **`CALDAV_READ_MAX_EVENTS` bounds the response, not the query.** CalDAV cannot
  be asked for "the first N in this range", so the server's answer is
  materialized and then paged; the *window* is what keeps a read cheap, and the
  cap only keeps the payload finite (`truncated` says when it bit). An unusable
  value for either tunable (zero, negative, non-finite) is refused at startup
  with a warning and the default used, rather than silently breaking the bound.
- **`/calendars` reports a broken write target.** If `CALDAV_CALENDAR_ID` names
  no calendar on the account, or names one ambiguously (display names are not
  unique), the answer still lists the calendars but carries a
  `write_target_error` saying so, instead of reporting "no target" as a healthy
  state. Only writes that name no calendar of their own are affected —
  `caldav-push.py --calendar-id <valid>` still resolves, the request taking
  precedence over the setting.

### Enrolling with `/sends`

`caldav-gateway` is **not** one of the three hardcoded built-in channels
(`signal`/`whatsapp`/`telegram`); it enrols the same way an *extra* messenger
account does — by declaring it in `MESSENGER_GATEWAYS` on the `retinue`
service (see `docker-compose.override.example.yml`). `MESSENGER_GATEWAYS` is
already channel-agnostic (any `base_url` exposing `/pending-sends` +
`/health` qualifies, whatever the underlying channel), so enrolling a calendar
gateway this way needs **no framework code change**:

```yaml
retinue:
  environment:
    - 'MESSENGER_GATEWAYS=[{"base_url":"http://caldav-gateway:8094","token":"${CALDAV_GATEWAY_TOKEN}","label":"Calendar"}]'
```

Once enrolled, pending events appear on `/sends` alongside e-mail and messenger
approvals, and `caldav-gateway`'s `/health` is polled by the same
[connection monitor](#connection-monitoring--re-pairing-gateways) as the other
gateways — though unlike a linked-device session there is no persistent link
state to track, so `/health` only reports whether the gateway is configured;
a write's own success or failure (visible on `/sends`) is what proves the
server is reachable.

**Scope.** Create and read. Updating or deleting an existing event is still out
of scope, as is *authoring* recurrence (see issue #13); recurring events are
expanded on read.

## First start

Builds the image, mounts the chambers into the container, and
drops into an interactive shell so you can authenticate Claude Code:

```bash
docker compose run --rm retinue interactive
```

Inside the container, run:

```bash
claude
```

Follow the prompts to log in and trust the `/workspace` folder. Once done, exit
the shell (`Ctrl-D`).

This console procedure is only needed **once**. When the sign-in later expires
(the OAuth refresh token has a fixed lifetime), the system notifies the
dashboard days in advance and the **`/claude-auth`** page renews it from any
browser — open the sign-in link, approve, paste the displayed code back; no
SSH, no container restart by hand. See
[`docs/claude-auth.md`](docs/claude-auth.md) for the monitoring and the
recovery paths.

### The Claude Code remote gateway (optional)

To use Retinue from the Claude app or claude.ai/code — sessions that see the
same `/workspace`, `CLAUDE.md`, plugins and chambers as the agents, several at
a time — switch the gateway on in `.env`:

```dotenv
CLAUDE_REMOTE_GATEWAY_ENABLED=true
```

and restart the stack (`docker compose up -d`). The gateway runs inside the
`retinue` container (`scripts/claude-remote-gateway.py`, started by the
entrypoint), so its sessions reach the dashboard, the mail backend and the
chambers exactly as the agents do; there is no extra service, port or
profile. Then open `/claude-auth`: a second card, "Claude Code remote
gateway", has its own sign-in link — open it, approve, paste the code back.
That sign-in is separate from the main one on purpose (its own config dir,
its own token pair), so the long-running server cannot rotate the agents'
sign-in away. Within seconds the gateway shows up as a server in the Claude
app (named `Retinue`, or `Retinue (<instance>)` for a named instance; the
app's list of remote computers shows the container's hostname, `retinue`
unless `RETINUE_HOSTNAME` says otherwise), where new sessions are started; it serves up to 8 at
a time. Nothing else needs configuring; the optional settings
(`CLAUDE_REMOTE_GATEWAY_NAME`, `_CAPACITY`, `_PERMISSION_MODE`, `_PORT` — the
loopback port of its control API, default 8790) are listed in `.env.example`.
Renewing the sign-in later works from the same card and restarts only the
gateway's server, never the `retinue` container; a restart of the container
(for instance a main sign-in renewal) ends open remote sessions too
([`docs/claude-auth.md`](docs/claude-auth.md), "The second sign-in").

What a remote session adds over a dashboard thread: it is interactive, so a
tool or command the dashboard's unattended `claude -p` turns are not allowed
(web search, a command outside the permission allowlist) is simply asked for
in the app and approved there; you can set model and effort (`/model`,
`/effort`) per session; and long, multi-step work keeps its context instead of
starting fresh every turn. Use it whenever a dashboard turn says it lacks a
permission or the job outgrows a few turns.

## Normal start

After the first-time setup, start the system in remote-control mode (detached,
auto-restarts on failure or reboot):

```bash
docker compose up -d
```

To stop it:

```bash
docker compose down
```

Claude Code will be reachable via the Claude.ai interface or any configured
remote-control client.

## What happens at startup

1. Each chamber declared in `chambers.json` is made available at
   `/workspace/chambers/<name>`, inside the shared `chambers` volume. If that
   directory already has content — a previous clone, or a directory the
   deployment mounts there — it is used as-is; otherwise the entrypoint clones
   the chamber's `url`, or symlinks a local `path`. The base `docker-compose.yml`
   mounts `chambers.example.json` by default, booting the two example chambers.
   Deployments override this mount in `docker-compose.override.yml`.
2. Each chamber that carries a plugin (`.retinue/.claude-plugin/plugin.json`) is
   autodetected; the entrypoint generates `.claude-plugin/marketplace.json` from
   the identity template and installs the plugins, making their subagents
   available in every session.
3. Python dependencies from every chamber's `requirements.txt` (if present)
   are installed in the `retinue` container.
4. The `qlever-life` service indexes every `.nt`/`.ttl`/`.n3` file in the shared
   chambers volume — plus any extension a chamber declares a converter for in
   `.qlever/converters.json` — Markdown projects and goals through the
   framework's own converter, installed at the chambers root
   (`docs/projects.md`) — all chambers equally, and serves it on `qlever-life:7001`
   (network; publish a host port via the deployment override). It watches for
   filesystem changes: an ordinary edit to one file — native RDF or a declared
   converter extension alike — is applied to the live index via SPARQL Update
   about two seconds later, so new data is queryable almost immediately. A
   structural change, or enough accumulated deltas to warrant compaction,
   triggers a full blue-green rebuild instead; that takes tens of seconds
   (measured 15–25 s across six rebuilds of a small chamber, 2026-07-19 and
   2026-07-25 — it grows with the chamber, so measure your own if it matters)
   and costs no downtime.
5. Git hooks are installed in every chamber that is a git repository.
6. For every chamber with a `.refresh.json`, the background refresh dispatcher
   is started (see `scripts/refresh.py`).
7. The selected mode launches (`interactive` or `remote-control`).
8. The `signal-gateway` service polls Signal messages and sends spoken replies,
   and serves the outbound `/send` endpoint for agent-initiated pushes.

## Deployment (declaring your chambers)

This framework is content-neutral. A deployment supplies its own chambers and
edge wiring without forking the framework:

1. Provide a `chambers.json` (content-only: `name`, optional `url`/`url_env`, or
   a local `path`; optionally `contacts`, the chamber's address-book directory —
   see [docs/contacts.md](docs/contacts.md)). See [`chambers.example.json`](chambers.example.json) and the
   [example chambers](examples/chambers/).
2. Copy [`docker-compose.override.example.yml`](docker-compose.override.example.yml)
   to `docker-compose.override.yml` (Compose merges it automatically; it is
   git-ignored). It bind-mounts your `chambers.json` over the shipped example and
   supplies the deployment-specific bits the base compose leaves out: any
   published QLever host ports, and — only for a host that runs its own Traefik
   instead of the shipped one — the router labels, basic-auth/client-cert
   middlewares and the external `web` network.

A typical deployment lives in its own repo that pins `retinue-os/retinue` as a git
submodule (reproducible) and contains that override, `chambers.json`, and `.env`.

## Mounting a chamber from the host (e.g. for secrets)

Chambers in `chambers.json` are normally cloned into the container on first
start. If a chamber needs **host-managed, uncommitted files** — typically a
project-scoped secrets file — provide it as a host bind-mount instead. The
entrypoint detects an already-present chamber (`.git` or non-empty directory) and
uses it as-is rather than cloning, so your working copy and its secrets stay put.

Keep this host-specific wiring out of the committed compose by using a
**`docker-compose.override.yml`** (Compose merges it automatically; it is
git-ignored):

```yaml
# docker-compose.override.yml  (not committed)
services:
  retinue:
    volumes:
      - /abs/host/path/to/ari:/workspace/chambers/ari
  qlever-life:
    volumes:
      - /abs/host/path/to/ari:/data/ari:ro
```

Both mounts are required: `retinue` needs the chamber for agent code and data,
and `qlever-life` needs it so the chamber's RDF files are indexed by the live
SPARQL store. The `qlever-life` mount uses the same bind-source but targets
`/data/<chamber-name>` (read-only).

Then on the host:

```bash
git clone git@github.com:you/assistant.git /abs/host/path/to/ari
cd /abs/host/path/to/ari
cp .secrets.env.example .secrets.env   # fill in credentials (gitignored)
```

Because the chamber is pre-mounted, the entrypoint will not clone or pull it —
update it yourself with `git pull` on the host.

## Layout

```
retinue/
  CLAUDE.md            ← session instructions baked into the runtime image
  agents/              ← core agent role definitions (Archivist, Academic, …)
  chambers.example.json ← example chamber manifest (deployment provides chambers.json)
  examples/chambers/   ← runnable example chambers (Westworld, Hitchhiker)
  .claude-plugin/      ← marketplace identity template (marketplace.json generated at runtime)
  scripts/             ← operational scripts (ingestion, hooks, refresh)
  Dockerfile           ← image for the `retinue` service
  signal-gateway/      ← image definition for the `signal-gateway` service
  whatsapp-gateway/, telegram-gateway/, sms-gateway/, mail-gateway/,
  caldav-gateway/      ← image definitions for the other channel gateways
  docker-compose.yml   ← deployment-neutral base composition
  docker-compose.override.example.yml ← deployment-specific wiring template
  qlever-static/       ← single-file SPARQL service (optional, deployment override)
```

Domain agents are not defined here: each mounted chamber ships its own
(the example `westworld` chamber provides `.retinue/agents/dolores.md` as a
Claude Code plugin).

## Updating the image

To pick up changes to agents, scripts, or dependencies:

```bash
git pull
docker compose build
docker compose up -d
```

Your chamber data lives in named volumes and is unaffected by rebuilds.
