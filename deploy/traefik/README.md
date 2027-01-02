# Traefik: the shipped edge, and hosts with a proxy of their own

## The shipped Traefik (the `edge` compose profile)

New installs run Traefik as part of the stack (`COMPOSE_PROFILES=edge,…` in
`.env`). It needs one setting, `RETINUE_DOMAIN`, and ports 80 and 443:

- **Routes are files, not labels.** [`edge/render.sh`](edge/render.sh)
  renders the templates in [`edge/`](edge/) for `RETINUE_DOMAIN` at start and
  then starts Traefik with the file provider only. No Docker provider, no
  Docker socket; labels on other services are ignored, so a deployment's
  labels for a Traefik of its own never collide with these.

  | Template | Rendered when | Hosts |
  |---|---|---|
  | `routers.yml` | always | `RETINUE_DOMAIN` (dashboard), `inbox.` (letterbox) |
  | `ara.yml` | `ARA_MCP_ENABLED` is set | `ara.` |
  | `forgejo.yml` | `RETINUE_PROFILES` contains `forge` | `git.` |
  | `sms.yml` | `RETINUE_PROFILES` contains `sms` | `sms.` |
  | `public.yml` | `RETINUE_PROFILES` contains `public` | `public.` (or `RETINUE_PUBLIC_HOST`), **no sign-in** — chamber public folders, `docs/public-folders.md` |

- **Certificates** come from Let's Encrypt through the TLS-ALPN challenge,
  which runs over port 443 only. Port 80 only redirects to HTTPS.
- **Client certificates** are switched on by placing the client CA at
  `dynamic/retinue-client-ca.crt` (see "Issuing client certificates" below)
  and restarting `traefik`; the routers then use the `retinue-mtls` option
  from [`dynamic/retinue-mtls.yml`](dynamic/retinue-mtls.yml). Without the
  file they use Traefik's default TLS options and the password only.
- **Which routes** follows `RETINUE_PROFILES`, which defaults to
  `COMPOSE_PROFILES`; a deployment that enables profiles with `--profile`
  flags sets `RETINUE_PROFILES` to the same list in `.env`.
- **Networks.** It reaches the dashboard and SMS over `agents`, and Forgejo
  over `forge`, the only network Forgejo is on (it exists only with these
  profiles).
- **Uploads.** The `websecure` entry point allows a request 30 minutes to
  arrive (`readTimeout`), not Traefik's default of 60 seconds, which cuts a
  large file sent to the letterbox or a chat over a slow connection.

### Forgejo's sign-in

Forgejo signs the user in from the `X-WEBAUTH-USER` header. On the `git.`
router ([`edge/forgejo.yml`](edge/forgejo.yml)) Traefik first removes any
`X-WEBAUTH-USER` the client sent, then runs the same sign-in as the
dashboard. The gateway's `/auth` answers an owner credential (a client
certificate, or a basic-auth user with no host scope) with
`X-WEBAUTH-USER: <FORGEJO_OWNER_USER>`, and a scoped credential without it;
Traefik copies that header onto the request (`authResponseHeaders`), and then
removes the `Authorization` header, so the dashboard's password never reaches
Forgejo.

Forgejo takes `X-WEBAUTH-USER` from whoever connects to it: no setting ties
the header to a peer address (`REVERSE_PROXY_TRUSTED_PROXIES` only decides
whose `X-Forwarded-For` it believes). What keeps a browser or another
container (the agents' own included) from signing in as the owner is
therefore the network: Forgejo is on `forge` alone, and the only other
members are this Traefik and `forgejo-git`, the proxy the agents push through
(`http://forgejo-git:3000`, [`../forgejo/internal.yml`](../forgejo/internal.yml)),
which removes the header from everything it passes on.

## Hosts that already run a proxy

Ports 80 and 443 can be bound once. Two ways:

### Supported: the shipped Traefik behind the host's proxy, TLS passed through

The host's proxy looks only at the requested host name (SNI) and forwards the
still-encrypted connection to the shipped Traefik, which does everything else
exactly as on a fresh server: certificates (the TLS-ALPN challenge passes
through too), client certificates, the sign-in, the Forgejo header.

1. In `.env`, publish the shipped Traefik on free host ports:

   ```dotenv
   RETINUE_EDGE_HTTPS_PORT=8443
   RETINUE_EDGE_HTTP_PORT=8081
   ```

2. In the host's proxy, forward TLS for `RETINUE_DOMAIN` and every subdomain
   of it, unopened, to that port. For a host Traefik, in a file-provider
   file (replace the domain, and the address at which the host Traefik
   reaches the port):

   ```yaml
   tcp:
     routers:
       retinue:
         entryPoints: [websecure]
         rule: "HostSNI(`retinue.example.com`) || HostSNIRegexp(`^.+\\.retinue\\.example\\.com$`)"
         service: retinue
         tls:
           passthrough: true
     services:
       retinue:
         loadBalancer:
           servers:
             - address: "172.17.0.1:8443"
   ```

   *Unverified:* the `HostSNIRegexp` form for Traefik v3. Listing each host
   name with `HostSNI` works as well: the dashboard's, `git.`, `inbox.` and,
   if used, `ara.` and `sms.`.

   nginx (`stream` with `ssl_preread`), HAProxy (`mode tcp`, `req.ssl_sni`)
   and Caddy (the layer4 module) do the same.

3. The original client address is lost behind a TCP forward unless both sides
   speak the PROXY protocol: enable it on the host proxy's forward and add
   `--entrypoints.websecure.proxyProtocol.trustedIPs=<the host proxy's
   address>` to the shipped Traefik's command in your
   `docker-compose.override.yml`. It matters for logs and for limits by
   address, not for the sign-in.

Avoid chaining at the HTTP level (the host's proxy terminating TLS and
forwarding plain HTTP to the shipped Traefik): client certificates would then
travel as headers the inner Traefik must trust from the outer one.

### Expert: route from the host's Traefik, without the shipped one

Leave `edge` out of `COMPOSE_PROFILES` and route from your own Traefik with
labels in `docker-compose.override.yml`, as deployments did before the
shipped edge ([`docker-compose.override.example.yml`](../../docker-compose.override.example.yml)).
Your Traefik's configuration then has to guarantee what the shipped one
does:

- the client-certificate option, wired once as below;
- `passTLSClientCert` before `forwardAuth` on every router that signs in;
- the entrypoint never trusting forwarded headers from clients (see
  "Security note");
- **for Forgejo** (the `forge` profile): a router for `git.<domain>` to
  `forgejo:3000` that first strips any client-sent `X-WEBAUTH-USER`, then
  runs the sign-in with `authResponseHeaders: [X-WEBAUTH-USER]`, exactly as
  [`edge/forgejo.yml`](edge/forgejo.yml) does; your Traefik attached to the
  `forge` network (not `forgejo` to a network other services are on: Forgejo
  takes the header from whoever reaches it, so everything that can connect
  to port 3000 must strip it); and `FORGEJO_OWNER_USER` set. Without the
  strip, anyone who passes the sign-in for another host can name themselves
  the owner.

#### One-time wiring of the client certificate into your Traefik

The certificate half needs Traefik configuration that **cannot** be expressed
as Docker labels, because Traefik TLS options are only settable through its
*file provider*. This directory contains it:

| File | Purpose |
|------|---------|
| `dynamic/retinue-mtls.yml` | Defines the `retinue-mtls` TLS option: optional client-cert verification (`VerifyClientCertIfGiven`) against our client CA. |
| `dynamic/retinue-client-ca.crt` | The client **CA public certificate** Traefik trusts. Browsers install a client cert *signed by this CA* (delivered separately as a `.p12`). The CA private key is never stored in this repo. |

Your Traefik runs as a separate stack (it owns the external `web` network and the
Let's Encrypt resolver `myresolver`). Do this **once** there:

1. **Enable the file provider** (if not already), pointing at a watched
   directory. In Traefik's static config (`traefik.yml`) or flags:

   ```yaml
   providers:
     file:
       directory: /etc/traefik/dynamic
       watch: true
   ```

2. **Mount this directory** into the Traefik container at that path. In
   Traefik's `docker-compose.yml`:

   ```yaml
   services:
     traefik:
       volumes:
         - /path/to/retinue/deploy/traefik/dynamic:/etc/traefik/dynamic:ro
   ```

   The CA file then lands at `/etc/traefik/dynamic/retinue-client-ca.crt`, which
   is exactly the `caFiles` path in `retinue-mtls.yml`. (If you mount it
   elsewhere, edit that path.)

3. **Restart Traefik.** With `watch: true`, future edits to these files are
   picked up live; the first mount needs a restart.

That's it on the Traefik side. The `retinue` service's Traefik labels are
**deployment-specific** and are not in `docker-compose.yml`: copy
`docker-compose.override.example.yml` to `docker-compose.override.yml` and keep
its `agents-clientcert` (`passtlsclientcert`) and `agents-auth` (`forwardauth`)
middlewares plus `traefik.http.routers.agents.tls.options=retinue-mtls@file`.
Restarting the retinue stack then completes the wiring. If you maintain your
own override, those three labels are the ones the certificate half depends on
— without them the gateway never sees a certificate and every device falls
back to the password prompt.

## Issuing client certificates

**With the bootstrapper** (the shipped Traefik): Essentials → *Devices*. It
creates the client CA on first use, keeps its key root-only under
`/var/lib/retinue-bootstrapper/<instance>/client-ca/` (outside the checkout,
which the `retinue` container mounts read-write), publishes `ca.crt` as
`dynamic/retinue-client-ca.crt`, restarts Traefik once so the edge entrypoint
switches `retinue-mtls` on, and signs each device's certificate. The device's
key never reaches the server: the browser makes it (WebCrypto), sends a
certificate request, and puts the `.p12` together itself, with a one-time
passphrase (node-forge, vendored in `bootstrapper/ui/vendor/`). The server
checks the request's signature and key size and sets the subject itself.
Its *revoke* writes the certificate's
SHA-256 fingerprint to `dynamic/revoked-client-certs.txt`; the gateway's
`/auth` re-reads that file when it changes and answers a revoked certificate
with 403 (Traefik itself checks no revocation lists).
`GATEWAY_CLIENT_CERT_REVOKED_FILE` points the gateway at another file.

Each CA gets a name of its own (`Retinue Client CA <domain> <random>`;
the script: `<host> <random>`). Browsers offer the certificates whose issuer
the server names in the handshake, so CAs that share one name, as both tools
gave them until December 2026, make every instance offer the certificates of
all; only its own work. The Devices card offers *Replace the CA* for a CA
with the old shared name.

**By hand:** use `scripts/gen-client-cert.sh` (run it on a trusted machine that holds the CA
key, **not** in the agent container). It creates the CA on first run and issues a
browser-installable `.p12` for each device:

```bash
scripts/gen-client-cert.sh --name "reto-laptop" --out ./certs
# -> ./certs/reto-laptop.p12   (import into the browser; a passphrase is printed)
# -> ./certs/ca.crt            (this file; copy to dynamic/retinue-client-ca.crt)
```

Installing more devices later does **not** require touching Traefik again — every
cert signed by the same CA is trusted. Keep `ca.key` offline and safe.

> **Careful:** the script creates a CA when `--out` holds no `ca.key`. Running it
> against a fresh directory therefore mints a **second** CA that Traefik does not trust,
> and every certificate issued from it is rejected at the TLS handshake with `unknown ca`
> — the browser then re-prompts for a certificate in a loop. Because `clientAuthType` is
> `VerifyClientCertIfGiven`, *declining* the prompt still works (basic auth), which makes
> this easy to misread as a front-end bug.
>
> Always point `--out` at the directory that already holds `ca.key`. If a new CA was
> minted anyway, copy its `ca.crt` over `dynamic/retinue-client-ca.crt` (the file
> provider picks it up live) and check the chain before blaming anything else:
>
> ```bash
> openssl x509 -in dynamic/retinue-client-ca.crt -noout -fingerprint -sha256
> openssl verify -CAfile dynamic/retinue-client-ca.crt <device>.crt
> ```

## How the request flows

```
Browser ──TLS──▶ Traefik (terminates TLS, LE server cert)
                  │  retinue-mtls TLS option: requests a client cert,
                  │  verifies it against retinue-client-ca.crt if given
                  ├─ passTLSClientCert: forwards the verified cert as a header
                  └─ forwardAuth ▶ gateway GET /auth
                                     cert header present  → 200 (allow)
                                     else valid basic auth → 200 (allow)
                                     else                  → 401 (password prompt)
```

Internal container-to-container traffic never passes through Traefik, so it is
unaffected by any of this.

## Security note

The gateway trusts the *presence* of the forwarded client-cert header as proof of
a valid certificate. Two properties make that safe and **must** hold:

1. **Traefik strips spoofed headers — at the entrypoint, by default.**
   `X-Forwarded-Tls-Client-Cert(-Info)` are among the `X-Forwarded-*` headers
   Traefik removes from any request whose remote address it doesn't trust.
   That is entrypoint behaviour (`forwardedHeaders`), not something the
   `passTLSClientCert` middleware does — the middleware only *adds* the header
   when a certificate was actually presented. Keep it that way: never set
   `forwardedHeaders.insecure` on the entrypoint serving this router, and if
   you add `forwardedHeaders.trustedIPs` for an upstream proxy, make sure that
   proxy drops these two headers from client traffic itself. (Middleware order
   still matters, for a different reason: `passTLSClientCert` must run before
   `forwardAuth` so the header exists when `/auth` decides. The labels that
   wire both live in `edge/routers.yml` for the shipped Traefik, or in your
   `docker-compose.override.yml` for your own — see above.)
2. **`/auth` is never published.** It is reachable only via Traefik on the
   internal Docker network. Do not expose port 8080 directly to the internet, or
   a client could inject the header and bypass the certificate check.
3. **Forgejo's `X-WEBAUTH-USER` comes from `/auth` only.** The `git.` router
   strips the client's copy before anything else, and Forgejo is reachable
   on the `forge` network only, from that router and from `forgejo-git`,
   which strips it too. Keep both: either one missing lets a request name
   the owner.
