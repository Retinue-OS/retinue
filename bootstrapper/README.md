# retinue-bootstrapper

Installs a Retinue instance on a Linux server and edits its configuration
through a web page: the domain, what runs (Traefik, Forgejo, SMS), the
dashboard's sign-in, gateways, chambers and every setting in `.env.example`.
It also starts, restarts and stops the stack and updates the framework, the
chambers and itself.

- **One static binary** per architecture (x86_64, aarch64, armv7l), with no
  runtime dependencies. It installs what it needs (git, curl, Docker) on
  first use.
- **No configuration of its own.** Everything it changes belongs to the
  instance: `.env`, `chambers.json`, `docker-compose.override.yml` and the
  Compose project. It writes the override only when there is none or when the
  file still starts with its own first line (`# Written by
  retinue-bootstrapper`); then it mounts `chambers.json` and passes the
  variables chambers name in `url_env` into `retinue`. Delete that line to
  keep the file to yourself. The instance is found by
  `--dir` (default `/opt/retinue`). Replacing the binary loses nothing.
- **No calling home.** It reaches the network only for an action you start:
  installing, or an update.

## Starting it

For a step-by-step guide that starts with ordering a server, see
[docs/installing.md](../docs/installing.md).

From your own computer, paste one line into a terminal: bash, zsh or
PowerShell (not the classic `cmd.exe`). Replace `root@203.0.113.7` with your
server's login:

```sh
ssh -t -o ExitOnForwardFailure=yes -L 8787:/run/retinue-bootstrapper.sock root@203.0.113.7 'B=/usr/local/bin/retinue-bootstrapper; S=; [ $(id -u) = 0 ] || S=sudo; [ -x $B ] || $S curl -fsSLo $B https://github.com/Retinue-OS/retinue/releases/download/bootstrapper/retinue-bootstrapper-$(uname -m) && $S chmod 755 $B && exec $S $B --socket /run/retinue-bootstrapper.sock --port 8787'
```

It logs in over SSH, downloads the bootstrapper to
`/usr/local/bin/retinue-bootstrapper` if it is not there yet, and starts it.
The bootstrapper prints a link such as `http://localhost:8787/#t=…`: open it
in your browser. Closing the terminal (or Ctrl-C) ends the bootstrapper.

What the parts do:

- `-L 8787:/run/retinue-bootstrapper.sock` forwards port 8787 on your
  computer to the bootstrapper's Unix socket on the server. The socket is
  open to root only (and, when started through `sudo`, to the user who logged
  in, since sshd connects the forward as that user), so neither the network
  nor the agents' containers can reach the page. A second bootstrapper on the
  same socket refuses to start while the first runs. If 8787 is taken on your computer, change both `8787`s;
  `ExitOnForwardFailure` makes ssh stop rather than run without the forward.
- `S=sudo` is used only when you log in as a user other than root
  (minimal root-only images have no `sudo`). `-t` gives `sudo` a terminal for
  its password.
- The token after `#` is never sent to the server in a URL; the page keeps it
  for the tab and sends it with each request. It protects the forwarded port
  from other programs on your computer.

If the server forbids forwarding to sockets (`AllowStreamLocalForwarding no`
in its sshd configuration), ssh stops with an error. Start the bootstrapper
with `--listen 127.0.0.1:8787` instead of `--socket …` and forward
`-L 8787:127.0.0.1:8787`; the token is then the only protection against other
local users of the server.

On a machine you sit at (a home server with a desktop), run
`sudo retinue-bootstrapper` there: it listens on `127.0.0.1:8787` and prints
the link to open in the browser on that machine. It does not open the browser
itself: the link holds the token, and what is passed to another program can
be read by every user of the machine.

## What it does

| Page | |
|---|---|
| Overview | Install (git, curl, Docker with Compose, the Retinue checkout); Start / apply changes, Restart, Stop; updates; the containers' state |
| Essentials | The domain (with a nip.io name from the server's address offered), the profiles (`edge` Traefik, `forge` Forgejo, `sms`), the Let's Encrypt e-mail, Forgejo's owner, the dashboard's password sign-in (hashed as `$apr1$`) |
| Gateways | A setup form for each shipped gateway (`src/messengers.rs`, the mailbox in `src/mailbox.rs`): the phone number or the CalDAV sign-in, the send rule, and for SMS the steps on the phone. It generates the shared tokens, writes the send rule into the gateway's `*_SEND_POLICY` (other entries kept), enrols the calendar in `MESSENGER_GATEWAYS` and checks its login from a container of the gateway's image. Every `*-gateway` service (and further accounts, `*-gateway-<account>`) keeps its plain settings, and **Remove** (offered when there are settings or volumes to remove), which stops it, clears its variables in `.env` (those with its prefix, such as `SIGNAL_`; for a further account those ending in `_<ACCOUNT>`) and empties its volumes (session keys included) after you type its name. Variables that further accounts share with the shipped gateway, mail's `EMAIL_` settings and volumes another gateway also mounts are kept |
| Chambers | `chambers.json`: add (a new empty chamber, an uploaded `.zip`, a Git URL, a `url_env`, a `path`), update (`git pull` inside Retinue), remove (with its directory in the chambers volume, after you type its name; a `path` chamber's folder in the checkout stays) |
| All settings | Every key in `.env.example`, grouped by its sections, with the comment above it as help. Secret values are never sent to the page |
| Steps | The long steps and their logs |

A chamber from a `.zip`: the page sends the file as the raw body of
`POST /api/chambers/upload` (at most 256 MiB), which waits in
`/var/tmp/retinue-bootstrapper` (on disk, not the `/run` tmpfs) until its
job has run. The archive is unpacked inside a one-off `retinue` container
(`src/unzip_chamber.py`), never on the host: absolute paths, `..` and
symbolic links are refused, at most 50 000 files and 2 GiB unpacked, one
folder around everything is unwrapped and macOS/Windows clutter dropped.
Without a `.git` of its own the result is committed as "Imported from
<file>"; with Forgejo running it is pushed there like a new chamber.

Long steps (installing, building, updating) run detached with a log under
`/run/retinue-bootstrapper/jobs`, so a dropped SSH connection does not cut
them off; reconnect with the same line to follow them again. One step runs at
a time.

On the first Save of the essentials it generates what is unset of
`UPDATER_TOKEN`, `CHAT_ERASE_TOKEN`, the LiteLLM database's password and
`DATABASE_URL`, `LITELLM_MASTER_KEY` and `LITELLM_SALT_KEY`. When you switch `edge` on it sets
`EDGE_PROXY_PEERS=traefik`, and when you switch it off it removes that value
again: a name that does not resolve would make the dashboard refuse every
send and approval.

Linking accounts (Signal and WhatsApp by QR code, Telegram by login code) and
the Claude sign-in stay on the dashboard (`/gateways`, `/claude-auth`); the
bootstrapper links there.

## Updates

- **Retinue**: *Check for Retinue updates* fetches the checkout's branch and
  lists the new commits; *Update* fast-forwards and rebuilds. A checkout pinned
  to a commit (a submodule of a deployment repository) is left to that
  deployment.
- **Chambers**: `git pull --ff-only` in each chamber that has an upstream
  branch, inside the running `retinue` container.
- **The bootstrapper**: downloads the newest build for its architecture and
  `SHA256SUMS`, checks the checksum and that the new binary runs, replaces
  itself and restarts; the open page keeps working.

The binaries are built by `.github/workflows/bootstrapper.yml` and kept on the
rolling pre-release with the fixed tag `bootstrapper`.

## Building

```sh
cd bootstrapper
cargo test
cargo build --release            # for this machine
cargo zigbuild --release --target x86_64-unknown-linux-musl   # static, as CI does
```

Dependencies are kept to three crates: `tiny_http` (a blocking HTTP server,
also on a Unix socket), `serde_json` and `md-5` (for `$apr1$` hashes). There
is no async runtime and no TLS stack; downloads go through the host's `curl`.
The web page (`ui/`) is plain HTML, CSS and JavaScript, compiled into the
binary. One library is vendored with it: node-forge 1.4.4
(`ui/vendor/forge.min.js`, BSD-3-Clause, `ui/vendor/forge.LICENSE`), with
which the Devices card builds a device's certificate request and `.p12` in
the browser, so that the device's key never reaches the server.

## Not yet

- The `updater` sidecar stays; replacing it needs a way to trigger the
  bootstrapper from inside Retinue.
- The forms come from `.env.example` as it is. Per-gateway schemas (types,
  validation, which settings belong together) are a later step.
- The deSEC or own-domain DNS setup is still done by hand
  (`deploy/traefik/README.md`).
