# Claude sign-in: why it ends, and how it is renewed from the browser

Every Claude Code process in a Retinue deployment — the remote-control
session, each scheduled `claude -p` job, every dashboard conversation turn —
authenticates through one shared OAuth credential file,
`/root/.claude/.credentials.json`. (The one exception, the optional Claude
Code remote gateway, holds a second sign-in of its own; see "The second
sign-in" below.) When that sign-in dies, the whole system
goes quiet at once, and historically the only fix was an SSH session to the
host: stop the stack, run an interactive container, run `claude`, log in,
restart. This document covers what actually kills the sign-in, the monitoring
that now announces it (ideally *before* it happens), and the browser re-login
that replaces the console procedure.

## Why sign-ins end

Four distinct mechanisms:

1. **The refresh token has a fixed lifetime.** The credential file records it
   (`claudeAiOauth.refreshTokenExpiresAt`). Access tokens are refreshed
   automatically for as long as the refresh token lives; when *it* expires, no
   process can refresh anything and only a fresh interactive sign-in helps.
   This is the predictable "every couple of weeks it logs out" experience —
   predictable enough to warn about days in advance, which is exactly what the
   monitor does.

2. **Concurrent sessions rotate each other out.** Anthropic rotates the token
   pair on refresh, and every Claude process refreshes on its own once the
   access token is within five minutes of expiry. The framework runs several
   such processes beside the remote-control session — scheduled jobs,
   dashboard turns, the base-job scripts, Ask-Ara answers — all on the same
   file, so near expiry they race for the one rotation. Claude Code
   arbitrates among its own processes with a lock (see the next section), but
   a process that gives up waiting fails its turn on the expired token, and
   the loser of an unarbitrated race (older versions, a lock gone stale)
   holds stale tokens, notices, and clears the credential file. The
   entrypoint keeps a backup (`.credentials.json.bak`) and a watcher that
   restores it and restarts the container; when the backup's tokens have
   themselves been rotated away, the server rejects them, the watcher records
   that in the `.restored-expiry` marker and gives up — the system is then
   signed out early, with no warning possible. The framework keeps its own
   processes out of this race with the pre-spawn refresh below; what remains
   is never to start an extra `claude` process by hand against the same
   credentials while remote-control is active without running
   `claude_auth.py refresh` first.

3. **An idle long-lived session rotates itself out.** A session refreshes for
   itself and holds the pair it last used; the spawners rotate the pair on
   disk whenever one of them starts near expiry. Hours later the session's own
   refresh can therefore present a token that has since been rotated away —
   Anthropic answers HTTP 400, and the whole token family dies with it, the
   entrypoint's backup included: the watcher's restore is rejected too, and
   the deployment is signed out early with no warning possible. This is the
   near-daily "sign-in broken" pattern, and the session it needs is not even
   one doing work. Observed on 2026-09-07 in a gateway deployment: a spawn
   rotated the pair on disk at 14:30:17, the remote-control session (running
   since 06:39) refreshed at 22:39:38 and logged `OAuth refresh failed
   (expected): Request failed with status code 400`, cleared the credential
   file, and the restored backup was rejected as well.

   The aggravating case is a session that cannot do anything at all: Claude
   Code serves remote control from `api.anthropic.com` only, so behind a
   Claude-compatible gateway it ignores `--remote-control` ("Remote Control is
   only available when using Claude via api.anthropic.com … `--rc` flag
   ignored") and leaves an ordinary session sitting on the shared tokens. The
   entrypoint therefore starts the session only where remote control is
   actually served — `ANTHROPIC_BASE_URL` unset or pointing at
   `api.anthropic.com` — and idles on `tail -f /dev/null` otherwise, with the
   credential watcher still running and every spawner refreshing under the
   shared lock as before. Deployments that reach Anthropic directly keep the
   session and with it this failure mode; there, the pre-spawn refresh below
   is what keeps its window small.

4. **A background loop holds the credentials on a timer.** Not every `claude`
   invocation is a session: `claude plugin …`, like any other subcommand,
   reads the shared credential file and refreshes an access token near expiry.
   A loop that runs one on a fixed cadence is therefore a token-rotating actor
   that no spawn discipline covers, and it wins by sheer frequency — a session
   starts a few dozen times a day, a 60 s loop 1440 times. Observed on
   2026-09-14, after mechanism 3 had been closed: the deployment ran for five
   hours with no session at all, the plugin sync's `claude plugin marketplace
   update` fired every minute throughout, and at ~00:25 — the moment the
   access token expired — it was the process that presented the rotated
   refresh token, got it refused, and left the credential file cleared. The
   entrypoint watcher found its backup already marked rejected and gave up, so
   the deployment stayed signed out until the owner re-logged in six hours
   later. The rule this yields: **anything that runs `claude` on a timer must
   only run it when it has work**, and must take the pre-spawn refresh when it
   does. `scripts/sync-plugins.py` compares the plugin trees in plain Python
   first and starts no CLI at all on a pass with no drift.

## The pre-spawn refresh (`claude_auth.py refresh`)

Every `claude` process the framework starts — every scheduler job, prompt or
command (`scripts/scheduler.py`; a command job gets the refresh whether or not
its script loads a model, because the scheduler cannot know, and a chamber's
script cannot be required to know about `claude_auth`), every gateway spawn (`_run_claude()` in
`scripts/web-gateway.py`: conversation turns, transcript cleanup, the
presentation lint), the base-job scripts (`agent-self-review.py`,
`news-curate.py`, `inbox-sweep.py`, `memory-compact.py`,
`migrate-triage.py`), Ask-Ara answers (`ara-mcp-server.py`),
the chamber plugin sync when it has an install to do
(`scripts/sync-plugins.py`), the remote-control session itself (the
entrypoint, right before `exec`) and sub-sessions from the `spawn-session`
skill (which starts none where the remote gateway runs, below) — first calls
`claude_auth.ensure_fresh_credentials()`. It reads the credential file and,
only when the access token expires within `CLAUDE_AUTH_REFRESH_AHEAD_SECONDS`
(default 900):

1. takes an `flock` on `.credentials.json.lock` — one lock for every
   framework spawner, released by the kernel if the holder dies;
2. takes Claude Code's own refresh lock as well — the proper-lockfile
   directories `<config-dir>/.oauth_refresh.lock` and legacy
   `<config-dir>.lock`, in the CLI's order, created with `mkdir`, touched
   while held, and stale after 60 s by the CLI's own rule — so a `claude`
   process that is mid-refresh makes the spawner wait, and one that starts
   refreshing meanwhile waits on the spawner and then adopts what it wrote:
   no two grants ever carry the same pair. If the CLI's lock is still live
   when the wait runs out, the spawner gives up and leaves the refresh to
   the session; a lock nobody has touched for 60 s is taken over, as the
   CLI itself would;
3. re-reads the file under both locks — a spawner that waited usually finds
   the job done and **adopts** the fresh pair;
4. otherwise performs the one refresh (the CLI's own `refresh_token` grant,
   with the stored scopes) and installs the reply like a re-login does:
   atomic write, backup renewed, rejected-restore marker cleared — still
   under both locks.

The child then starts on a token good for hours and refreshes nothing. The
common case — a token with more than the margin left — costs one file read
and takes no lock. Every outcome is non-fatal: the spawn goes ahead
regardless. `failed` and `lock_timeout` log, in the spawner's own log, why
the session will be refreshing for itself; `expired` — the refresh token's
own expiry has passed, which no session can refresh either — logs that only
a fresh sign-in helps: the session still starts, but cannot authenticate
until then, the state the monitor alerts on as `needs_login`. Nothing on
this path ever clears credentials. `CLAUDE_AUTH_REFRESH_AHEAD_SECONDS=0`
disables it; `CLAUDE_AUTH_LOCK_WAIT_SECONDS` (default 60) bounds the wait for
either lock.

This is not the out-of-band refresh the monitor refuses to perform: the
rotation is exactly the one the child would trigger seconds later, moved
before the spawn and under a lock — the number of rotations does not change,
only who performs them and how many at a time. The margin is wider than the
CLI's own 300 s on purpose, so the spawner gets there first; a long-lived
session, which refreshes for itself, is then *expected* to find the newer pair
on disk at its next refresh and adopt it (Claude Code re-reads the file
under its lock before refreshing — verified against 2.1.260, the version the image pins, and 2.1.261).
The 2026-09-07 incident above shows that this is not something to rely on: a
session idle for hours still presented a rotated token and took the whole
family down with it. The pre-spawn refresh bounds how often that window opens;
what closes it is not keeping a session alive that has nothing to do.

What Claude Code does on its own, for reference (verified against 2.1.260, the version the image pins, and 2.1.261, byte-identical in every constant below): a refresh is
attempted when the access token is within 300 s of expiry; the lock above is
retried five times with 1–2 s pauses, after which the process gives up
(`lock_busy`) and the request goes out on the expired token; under the lock
the file is re-read and a newer pair adopted; a refresh rejected with
`invalid_grant` marks the pair dead and clears it on disk. The pre-spawn
refresh removes the framework's processes from that contention altogether;
it cannot cover a `claude` started by hand — hence the rule above.

## The second sign-in: the Claude Code remote gateway

The optional Claude Code remote gateway (`scripts/claude-remote-gateway.py`,
switched on by `CLAUDE_REMOTE_GATEWAY_ENABLED=true`) runs Claude Code Remote
Control as a server, so sessions with the full Retinue context — the same
`/workspace`, `CLAUDE.md`, plugins and chambers — can be opened from the
Claude app or claude.ai/code. The entrypoint starts it beside the web gateway
in the `retinue` container, in every remote-control-mode boot (also where no
main session runs because sessions go through a Claude-compatible gateway).
It supervises one process, `claude remote-control --name <name>
--remote-control-session-name-prefix <name> --spawn same-dir --capacity <N>
--permission-mode <mode>`, run from `/workspace` under a pty (`script`); each
session the app starts on that server is a child of it, up to the capacity.

It runs in this container rather than as a compose service of its own
because what a session needs is bound to it: the backend tokens the
dashboard scripts present are minted by the entrypoint at start, those
scripts address the web gateway on `localhost`, the git-serialize locks are
per container, and the web gateway tells an in-container caller from the
reverse proxy by its loopback peer address — a session calling from another
container would be taken for the user's browser.

It has a **sign-in of its own** — the `remote` sign-in, beside the shared
`main` one — in its own config dir (`CLAUDE_REMOTE_CONFIG_DIR`, default
`/root/.retinue/claude-remote/config`; credentials in
`<dir>/.credentials.json`). The reason is mechanisms 2 and 3 above: a
remote-control server is the very long-lived process that rotates a token
family under everybody else, and sharing `/root/.claude` with it would sooner
or later sign the whole deployment out. With a family of its own, the worst
it can do is sign *itself* out. Usually it is the same Claude account signed
in a second time, so its sessions show up in the owner's app; each sign-in
holds its own token pair, and neither can rotate the other away. Locks,
backup and the pre-spawn refresh (`claude_auth.py refresh --signin remote`,
which the gateway runs before every start) work on that file exactly as on
the main one; they are siblings of it, so the two sign-ins never wait on each
other.

What the gateway does differently from every other Claude process here:

- **Straight to Anthropic.** Remote control is served by `api.anthropic.com`
  only, so the server's environment — the session allowlist
  (`scripts/session_env.py`), like every spawned session's — loses every
  `ANTHROPIC_*` variable (base URL, key, auth token, custom headers, model
  and family pins all describe the Claude-compatible gateway) and the
  per-session ones a parent Claude process may have left (`CLAUDECODE`,
  `CLAUDE_CODE_SESSION_ID`, `CLAUDE_CODE_MESSAGING_SOCKET`/`_TOKEN`,
  `CLAUDE_CODE_CHILD_SESSION`, `CLAUDE_EFFORT`, `RETINUE_THREAD_ID`,
  `CLAUDE_CRED_FILE`), and gets `CLAUDE_CONFIG_DIR` set to the remote config
  dir. Its usage is billed to that account's subscription and bypasses the
  model gateway's logging, fallback and tier pins.
- **Around the egress audit.** The audit proxy buffers the event stream
  remote control receives, so the gateway adds `api.anthropic.com`,
  `claude.ai`, `.anthropic.com` and `.claude.ai` to `NO_PROXY`/`no_proxy`
  for its process tree; those calls are not in the egress log
  (`SECURITY.md`). Everything else its sessions fetch still goes through the
  proxy.
- **Enabled once, by seed.** On a fresh config dir Claude Code asks "Enable
  Remote Control? (y/n)" and exits when nobody answers. The answer is stored
  as `remoteDialogSeen` in `<config dir>/.claude.json`; the gateway seeds
  that key before every start, with the folder trust for `/workspace` and the
  finished onboarding, so nothing waits on a terminal. It also merges the
  main `settings.json` (enabled plugins, the marketplace) into the remote one
  and links the main `plugins/` and `skills/`.
- **Its own credential guard.** The entrypoint's watcher protocol, ported to
  the remote file: every valid write is backed up to `.credentials.json.bak`,
  a file cleared for ~15 s is restored from that backup (marker
  `.restored-expiry`) and the server restarted, and a backup already tried
  and rejected is not restored again. So `credential_status()` reads the
  remote file exactly as it reads the main one, `stale` included.
- **Supervised.** A server that exits is started again after 5 s, doubling
  to 5 min while it keeps failing. Without a usable sign-in it is stopped and
  the gateway idles, saying "no sign-in" (or "sign-in needs renewal") on its
  `/health`. `/health`'s `last_exit.code` is the server's own exit code
  (`script -e`), not the pty wrapper's.
- **Account profile.** `claude remote-control` refuses to start without the
  account's organization in `.claude.json` (`oauthAccount`): "Unable to
  determine your organization for Remote Control eligibility". Claude Code
  fetches it only in its own login flow or on a first model turn, and the
  browser sign-in on `/claude-auth` installs the tokens alone — so before
  each start the gateway fetches `/api/oauth/profile` with the remote token
  and records the block when it is missing. A new sign-in may be another
  account or organization, so the block is fetched again whenever the
  sign-in's stamp differs from the one it was recorded for
  (`.retinue-profile-signin` in the remote config dir); a failed fetch keeps
  the block already there and is retried at the next start, while an answer
  naming no organization removes it. The fetch has
  10 s (less when `CLAUDE_OAUTH_HTTP_TIMEOUT` is lower), since `/health`
  waits while a start is under way.

Settings, all optional: `CLAUDE_REMOTE_GATEWAY_NAME` (the server's name in
the app and the prefix of its sessions' names, default the instance's
display name — `Retinue`, or `Retinue (Hedgehog)` once the dashboard's
Settings › Instance or `RETINUE_INSTANCE_NAME` names the instance),
`CLAUDE_REMOTE_GATEWAY_CAPACITY` (concurrent sessions, default 8),
`CLAUDE_REMOTE_GATEWAY_PERMISSION_MODE` (default `acceptEdits`),
`CLAUDE_REMOTE_GATEWAY_PORT` (its control API on loopback, default 8790) and
`CLAUDE_REMOTE_CONFIG_DIR`. The one that matters is the sign-in, made on
`/claude-auth` (below). The Claude app also lists the server as a "remote
computer" under the container's hostname: compose fixes it to `retinue`
(`RETINUE_HOSTNAME`), and a deployment with several instances on one Claude
account puts the instance in it (`RETINUE_HOSTNAME=retinue-admin`), set in
`.env` because Docker picks the hostname before the dashboard's setting can be
read.

**Control API.** `GET /health` and `POST /restart` on `127.0.0.1:<port>`,
both behind `CLAUDE_REMOTE_GATEWAY_TOKEN` (401 otherwise). The entrypoint
mints the token at start when the deployment sets none; the web gateway and
the gateway hold it, and `session_env.py` keeps it out of every session —
a restart ends every open remote session, so no agent may trigger one. The
gateway refuses to start with an empty token.

**Re-login without a container restart.** The monitor watches the `remote`
sign-in beside `main` (next section), and its notices point at the remote
card on `/claude-auth`. A completed remote sign-in restarts the gateway's
server and nothing else: the `retinue` container, the dashboard and every
agent keep running. That restart is not optional — a server left on the old
token family would refresh with it and write that family back over the new
sign-in — and does not depend on the web gateway's request arriving: the
sign-in also writes a stamp (`.credentials.json.signed-in`), and the gateway
restarts its server on a stamp newer than the server. Sessions open in the
app end with the restart and are started again from the app. Conversely, a
restart of the `retinue` container (a main sign-in renewal, an update) ends
the remote sessions too.

The `spawn-session` skill no longer starts remote-control sessions on the
main sign-in where the gateway is configured: a session for the app is
started in the app, on the gateway's server. A `claude -p` a tool starts
inside a remote session inherits the server's `CLAUDE_CONFIG_DIR` and so runs
on the remote sign-in.

**MCP connectors.** The connectors configured on the claude.ai account
(mail, messengers, smart home, custom remote MCP servers) are **on** in remote
sessions and **off** everywhere else. The switch, `disableClaudeAiConnectors`,
lives in the main config dir's user settings (`/root/.claude/settings.json`,
set by the entrypoint), not in the project's `.claude/settings.json`: project
settings also apply to remote sessions (they run in `/workspace`) and cannot
be overridden there, not even with the server's `--settings`. The gateway
seeds `false` into its own config dir. Remote sessions are interactive: each
connector tool call is approved in the app, which is also why a connector's
mail or messenger tools there are not bound by Retinue's send policies. A
connector that needs its own sign-in on claude.ai shows as failed until that
is done there. What Claude Code does not offer in a Remote Control session at
all: adding or toggling MCP servers from the app (the "+ → Connectors"
switches answer "MCP servers are loaded only from the verified startup config
on this machine"), and the app's device tools, such as the browser or
control of the computer the app runs on. Those stay with sessions the app
runs itself.

## The monitor (`scripts/claude-auth-monitor.py`)

Forked by the entrypoint alongside the messenger gateway monitor; it costs no
Claude credits — each tick is a handful of file reads via
`claude_auth.credential_status()`. It deliberately performs **no token refresh
of its own**: an out-of-band refresh — one at a time of the monitor's choosing,
with no session about to need it — would join the rotation race above and
cause the clobbering it is meant to prevent. (The pre-spawn refresh is the
opposite case: a session is about to start and would refresh at once.)

Verdicts and what they trigger (dashboard conversation → Web Push, like an
incoming message; the notice links to `/claude-auth`):

| State | Meaning | Notification |
|-------|---------|--------------|
| `ok` | Refresh token present, nothing due | none; when an incident ends, recovery is recorded quietly in its thread (no push, no unread badge, an archived thread stays archived) |
| `expiring` | Refresh token expires within `CLAUDE_AUTH_WARN_DAYS` (default 3) | "expires soon" thread, reminded daily |
| `stale` | Live file cleared with a valid backup (auto-restore should fix it), or access token unrefreshed for over `CLAUDE_AUTH_STALE_HOURS` (default 24) | same warning thread |
| `needs_login` | No credentials anywhere, backup rejected by the server, or refresh token expired | "sign-in broken" thread, reminded every 6 h |

A notice the user deleted stays dismissed: once a reminder finds it gone,
no reminder or recovery note goes there again. A change of severity (the
predicted outage arriving) is news and opens a thread of its own.

Old credential files without `refreshTokenExpiresAt` classify as `ok` — no
false alarms, just no advance warning until the file is rewritten by a login
that records it.

Debounce (two consecutive bad ticks, interval default 300 s) keeps the
mid-rotation window and the watcher's restore-restart cycle from paging
anybody. Incident state persists in `/root/.retinue/claude-auth-monitor/` so
the restart a re-login triggers does not re-notify.

**Two sign-ins.** The monitor watches every sign-in in
`claude_auth.signins()`: `main`, and `remote` when the Claude Code remote
gateway is configured. Each has its own incident, thread and copy. A broken
`main` stops every agent, so its thread is critical. A broken `remote` only
stops the remote sessions in the Claude app; the dashboard and the agents keep
working. Its threads are titled "Remote sessions: …", carry a lower importance
(3 broken, 2 expiring) and are never critical. The state file keys each
sign-in under `signins`. The flat file of the single-sign-in monitor is read
as the `main` entry, so an incident open across the upgrade keeps its thread.
A `remote` sign-in that was never made (no credential file, no backup) is
skipped rather than reported broken: enabling the gateway leaves its first
login to do, and that is shown on its card, not raised as an incident.

Deployments that authenticate through a Claude-compatible gateway
(`ANTHROPIC_BASE_URL` set, `RETINUE_GATEWAY_USES_CLAUDE_OAUTH` unset) have no
OAuth `main` sign-in. The monitor skips it there, and exits only when no
remote gateway is configured either. `CLAUDE_AUTH_MONITOR=0` disables it
explicitly.

## Browser re-login (`/claude-auth`)

The dashboard page (linked from settings and from `/gateways`) shows the
credential state — subscription, sign-in valid-until, access-token expiry,
backup state, whether the remote-control process is running — and performs
the re-login:

1. **Sign in again** asks the gateway for a fresh authorize URL (the same
   authorization-code + PKCE flow the CLI's `/login` performs; the PKCE
   verifier stays in gateway memory only).
2. The user opens that URL — on any device, typically the phone the
   notification arrived on — approves, and Anthropic's callback page displays
   a code.
3. Pasting the code back completes the exchange; the gateway writes
   `.credentials.json` (atomic, mode 0600, unknown fields preserved) under
   the same two locks the pre-spawn refresh holds — so a sign-in completing
   while a spawner is mid-refresh lands after that refresh and is never
   overwritten by it — renews the entrypoint's backup, clears the
   rejected-restore marker, and — by default — restarts the container so
   every process starts on the fresh credentials. The page reconnects by
   itself once the gateway is back.

The restart matters even when re-logging in proactively: a running session
keeps its old tokens in memory, and its next refresh would rotate the *old*
family and overwrite the new file. Restarting immediately is the same
recovery path the entrypoint's own watcher uses.

**The remote gateway's card.** When the Claude Code remote gateway is
configured (`CLAUDE_REMOTE_GATEWAY_ENABLED`), the page shows a second card,
"Claude Code remote gateway": the state of the `remote` sign-in (its own
`.credentials.json` in `CLAUDE_REMOTE_CONFIG_DIR`) and the gateway's
`/health` (on loopback at `CLAUDE_REMOTE_GATEWAY_PORT`, fetched with
`CLAUDE_REMOTE_GATEWAY_TOKEN`, 3 s timeout: running with its session count,
idle waiting for a sign-in, restarting, or "not reachable"), with a sign-in
flow of its own. `/claude-auth/login/start` takes `{"signin": "main"|"remote"}` (no
body means `main`); the name must be one `claude_auth.signins()` lists, is
kept with the attempt server-side, and is never turned into a path any other
way — `finish` installs into the attempt's sign-in and refuses a body naming
another. Unlike the main card, the remote sign-in works behind a
Claude-compatible gateway (no 409: remote control always talks to
api.anthropic.com directly), and completing it **never restarts this
container**: it writes the sign-in stamp and POSTs the remote gateway's
`/restart` with the token instead — always, the card has no opt-out — and
reports a failed request without failing the sign-in (the stamp restarts the
server anyway). `/claude-auth/status` carries the same data under `remote`.
The first sign-in for the gateway is made the same way, on the same card; no
console session is needed for it, and until it exists the monitor stays
quiet about the remote sign-in — setup still to do is not an outage.

Console equivalents, for completeness (both write the same file):

```bash
# without stopping anything, from any shell in the container:
python3 /workspace/scripts/claude_auth.py login    # prints URL, prompts for code
python3 /workspace/scripts/claude_auth.py status   # diagnosis
python3 /workspace/scripts/claude_auth.py refresh  # the pre-spawn refresh, by hand
# each also takes --signin remote, for the remote gateway's own sign-in

# the original procedure still works:
docker compose stop retinue && docker compose run --rm retinue interactive  # then: claude
```

## Security notes

- The page and its endpoints sit behind the same Traefik edge auth as the
  rest of the dashboard; completing a sign-in grants exactly what approving
  `/sends` grants — action in the user's name. No tokens are ever displayed
  or logged; the status JSON carries expiry metadata only.
- Sign-in attempts (PKCE verifier + state) live in gateway memory with a
  30-minute TTL and die with the process. The pasted code is single-use and
  bound to the attempt's `state`; a code from a different attempt is
  rejected.
- The POST endpoints reject cross-site requests via `Sec-Fetch-Site` (the
  dashboard's basic-auth credential is ambient, so CSRF is otherwise
  possible; absent header — curl, old engines — is allowed, matching the
  other routes).

## Coupling caveat

The OAuth endpoints, client id, scopes, and the credential-file schema are
Claude Code's, not a published API (verified against Claude Code 2.1.240 —
authorize `https://claude.com/cai/oauth/authorize`, token
`https://platform.claude.com/v1/oauth/token`, manual-redirect
`https://platform.claude.com/oauth/code/callback`). If Anthropic moves any of
them, override without a code change:

```dotenv
CLAUDE_OAUTH_AUTHORIZE_URL=…   CLAUDE_OAUTH_TOKEN_URL=…
CLAUDE_OAUTH_REDIRECT_URI=…    CLAUDE_OAUTH_CLIENT_ID=…
CLAUDE_OAUTH_SCOPES=…          CLAUDE_OAUTH_USER_AGENT=…
CLAUDE_OAUTH_PROFILE_URL=…
```

`CLAUDE_OAUTH_PROFILE_URL` is the account profile the remote gateway reads
(default `https://api.anthropic.com/api/oauth/profile`).

The failure mode is graceful either way: the exchange surfaces the server's
error on the page, and the console paths keep working.

The pre-spawn refresh adds two more couplings of the same kind, both
verified against 2.1.260 (the pinned image) and 2.1.261, and both harmless
when they drift: the CLI's 300 s
refresh margin (ours is wider, so a narrower one on their side changes
nothing) and its lock protocol (proper-lockfile directories at
`<config-dir>/.oauth_refresh.lock` and legacy `<config-dir>.lock`, mtime
touched while held, stale after 60 s). If those move, the framework holds
directories nobody else consults and the CLI's own re-read-and-adopt covers
that overlap, as it did before the framework took part in the lock.

One such coupling is load-bearing enough to name: Cloudflare fronts the OAuth
endpoints and rejects generic HTTP clients outright — **"Token endpoint
returned HTTP 403: error code: 1010"** is Cloudflare's browser-signature ban,
not an Anthropic error. The exchange therefore identifies itself as the Claude
Code CLI (`claude-cli/<installed version> (external, cli)` — it is the CLI's
own sign-in flow being performed). If that signature is ever banned too, set
`CLAUDE_OAUTH_USER_AGENT` to whatever the then-current CLI sends.
