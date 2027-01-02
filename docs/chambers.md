# Chambers — mounting, plugins, and the sync loop

*Reference depth for the "Chambers" digest in `CLAUDE.md`. Read this before
changing how chambers are mounted, how plugins are detected or cached, or when
a chamber's edited plugin does not seem to reach its subagents.*

A **Chamber** is one mounted repository: a self-contained collection of data
**and** agents/skills. Chambers declared in `/workspace/chambers.json` are
mounted at container start into `/workspace/chambers/<name>` (cloned from a
`url`, used in place when pre-mounted, or linked from a local `path`). Each
chamber may carry a Claude Code plugin in a dedicated subdirectory — by
convention `.retinue/`, containing `.claude-plugin/plugin.json` plus `agents/`,
`skills/`, … — that provides its domain capabilities. Scoping the plugin to a
subdirectory matters: plugin installation copies the plugin root into the Claude
cache, and the subdirectory keeps the chamber's data out of that copy.

## Plugin autodetection

The entrypoint **autodetects** plugins: for each chamber that has
`chambers/<name>/.retinue/.claude-plugin/plugin.json`, it appends an entry
(name/description read from that `plugin.json`) and **generates**
`/workspace/.claude-plugin/marketplace.json` from the identity template
`marketplace.template.json` (marketplace name: `retinue`), then installs the
plugins — so chamber-provided subagents are available in every session.

To add a chamber: add it to the deployment's `chambers.json`. If it ships a
plugin it is autodetected — no marketplace edit needed.

## The plugin cache and sync-plugins

Installing a plugin **copies** it into a version-keyed cache
(`/root/.claude/plugins/cache/retinue/<name>/<version>/`). Both `claude plugin
install` and `claude plugin update` are no-ops once that version is present, and
the cached copy is keyed by the plugin's version — which, for a manifest that
declares none (as all chambers here do), is the source repo's commit at
**install** time. Since install and update are no-ops for an already-installed
plugin, later commits and uncommitted edits alike stay out of the cache. The
cache is on the persistent `/root` volume, so neither a restart nor an image
rebuild clears it. `scripts/sync-plugins.py` closes this gap: it compares each cached copy
against its chamber source file-by-file and reinstalls (uninstall + install, the
only way to overwrite an identical version) the ones that drifted. The entrypoint
runs it once at start and then forks it in `--watch` mode, so a chamber edited at
runtime propagates within `PLUGIN_SYNC_INTERVAL` seconds (default 60). A resynced
plugin reaches a subagent at the next **session start** — which is how scheduler
jobs run anyway, each being a fresh `claude -p`.

## The example chambers

Chambers are deployment content, not part of this framework. The framework
itself ships only `chambers.example.json`, which mounts the two example
chambers under `examples/chambers/`:

| Chamber | Path | Plugin provides |
|---------|------|-----------------|
| `westworld` | `/workspace/chambers/westworld` | `dolores` subagent |
| `hitchhiker` | `/workspace/chambers/hitchhiker` | `marvin` subagent |

A real deployment bind-mounts its own `chambers.json` over that and mounts its
own domain chambers (e.g. a health chamber providing clinical subagents, a
mailbox-persona chamber, an operations/data chamber). Whatever the mix, each
chamber describes itself through its own instructions rather than through
`CLAUDE.md`.

## Remotes — the shipped Forgejo

Every chamber that is a git repository needs a remote for the commit-and-push
sites (`refresh.py`, `contacts.py`, the dashboard's project edits, the
letterbox) to work as intended. With the `forge` compose profile on (the
default for new installs), the stack ships one:

- At start, `scripts/forgejo-chambers.py` gives every chamber that is a
  repository of its own, has a commit and has **no remote at all** a private
  repository `retinue/<chamber>` in Forgejo, adds it as `origin` and pushes.
  It runs in the background and waits for forgejo-init's token, so it never
  delays start; its log is `/root/.retinue/forgejo-chambers.log`. If
  `retinue/<chamber>` already exists (an earlier first push failed), it is
  reused only while it is private, owned by `retinue` and still empty;
  otherwise the chamber is left without a remote and the log says why.
- The agents push as Forgejo's `retinue` account with a token
  (`/run/forgejo/token`, stored as the git credential for
  `http://forgejo-git:3000`, which bypasses the egress proxy). The account is no
  administrator, so its token can neither act as anyone else nor change
  Forgejo's settings. `forgejo-git` is a proxy in front of Forgejo that
  removes the header Forgejo signs its owner in from; Forgejo itself is not
  on the agents' network.
- Chambers with a remote of their own (GitHub, Codeberg, …) keep it and are
  never touched; so are linked chambers (`path` entries), the letterbox and
  `_generated/`.
- The user browses everything at `https://git.<RETINUE_DOMAIN>/`, signed in
  by the dashboard's sign-in as `FORGEJO_OWNER_USER`, Forgejo's
  administrator (deploy/traefik/README.md, "Forgejo's sign-in").
- Forgejo is a second copy on the same disk, not a backup: a push mirror in
  the repository's settings (to Codeberg, GitHub or another host) is.

Without the `forge` profile, a chamber without a remote still commits
locally, but each push fails; the letterbox then alerts after three failures
in a row.

## Contacts — where a chamber keeps its people

Every contact is one person stored in exactly one chamber
(`scripts/contacts.py`, [contacts.md](contacts.md)). A chamber's manifest entry
may say where:

```json
{"name": "private", "url_env": "PRIVATE_CHAMBER_URL", "contacts": "people"}
```

`contacts` is a directory relative to the chamber root; where nothing is
declared (or the chamber has no entry), it is `contacts/` — keeping contacts is
the default, and `"contacts": false` opts a chamber out. Where a new contact is
not told its chamber — the dashboard's pre-selection, the migration of older
cards — it goes where the last contact was created, or to the first chamber
(manifest order, then the unlisted ones by name) while nobody has been.

## Chamber instructions — the aggregate import

A chamber provides session-start guidance at
**`chambers/<name>/.retinue/INSTRUCTIONS.md`** (a chamber may ship this with or
without a plugin). At container start the entrypoint concatenates the
`INSTRUCTIONS.md` of every mounted chamber into
`/workspace/.retinue/chamber-instructions.md`, which `CLAUDE.md` **imports at
the end** (`@` import). So each mounted chamber's instructions are already in
context in every session — the main session, scheduled `claude -p` jobs, and
dashboard conversation turns (all run from `/workspace`, so the import loads
with no approval prompt). The aggregate is regenerated on each start and is
present-but-empty when no chamber ships instructions. If for any reason it is
not in context, sessions read the per-chamber `INSTRUCTIONS.md` files directly.

Keep such a file to orchestrator-level facts, in `CLAUDE.md`'s voice:

- **Where its data lives** — key files and directories, and any `STRUCTURE.md`.
- **Routing** — which of its subagents handles what.
- **Branch policy for its paths** — which are Tier 1 (direct to `main`), which
  need in-conversation consent (Tier 2), which need a PR (Tier 3).

## Chamber apps

A chamber may ship Progressive Web Apps in
`chambers/<name>/.retinue/apps/<app>/` (a `manifest.webmanifest` makes a
directory an app). The dashboard serves each at `/apps/<name>/<app>/` and
lists them on its *Apps* page and to the Android app; inside, an app finds
`window.Retinue` for queries, files, threads, speech and server-fired
reminders. An app has its chamber's trust and no permissions of its own, so
the app directory is **Tier 3** in its chamber. Design, the client API and
the reminders: [chamber-apps.md](chamber-apps.md); an example chamber:
`examples/chamber-app/`.

## Public folders

A chamber's manifest entry may declare one folder public:

```json
{"name": "plazi", "url_env": "PLAZI_URL", "public": "public/", "public_name": "plazi"}
```

With the `public` compose profile, its files are served without sign-in at
`https://public.<RETINUE_DOMAIN>/<public_name>/…` (`public_name` defaults to
the chamber's name) by a read-only static server on a host of its own. A
chamber that declares nothing publishes nothing. Removing files is the
chamber's business; nothing expires. Declaration rules, the server and how to
publish: [public-folders.md](public-folders.md).

## The letterbox and `.inbox.json`

A chamber's `.inbox.json` declares its inboxes and filing destinations, and,
with `accepts`, file types it takes in by declaration from the framework's
built-in **letterbox** — the inbox chamber at `/workspace/chambers/inbox`
that WebDAV uploads (`/inbox/` on the dashboard) and sync tools drop into.
"inbox" is reserved as a chamber name for it. The full contract, the
letterbox and typed intake: docs/scheduling.md, "Draining chamber inboxes".

