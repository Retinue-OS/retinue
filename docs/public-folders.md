# Chamber public folders — files and small web apps on a public host

*Reference depth for the "Chambers" digest in `CLAUDE.md`. Read this before
publishing anything, or declaring or changing a chamber's public folder.*

A chamber can make one of its folders public: every file in it is served, with
no sign-in, at

```
https://public.<RETINUE_DOMAIN>/<public_name>/<path inside the folder>
```

for a download to hand someone, or a simple static web application to stage.
Nothing else is built in: no upload, no listing, no expiry, no access control
beyond the link itself.

## Declaring it

In the chamber's entry in `chambers.json`:

```json
{"name": "plazi", "url_env": "PLAZI_URL", "public": "public/"}
{"name": "studio", "path": "…", "public": "site", "public_name": "demo"}
```

- `public` — the folder, relative to the chamber root. It must stay inside the
  chamber, may not be the root itself, and no segment may start with a dot
  (`.git`, `.retinue`).
- `public_name` — optional, the URL segment. The chamber's name is used if and
  only if no `public_name` is set: a chamber is reachable under exactly one
  name.
  Letters, digits, `-`, `_`, `.`, starting with a letter or digit;
  `robots.txt`, `favicon.ico` and `.well-known` are reserved. A name two
  chambers claim is served for neither.

A chamber without `public` publishes nothing: a folder that merely happens to
be called `public` is not served. A declaration that fails the checks is
logged at start (`[public] …`) and not served.

## How it runs

- The **`public` compose profile** (add it to `COMPOSE_PROFILES`) starts the
  `public` service, a stdlib static server (`scripts/public-server.py`), and
  makes the shipped Traefik render `deploy/traefik/edge/public.yml` for the
  host. The host is `RETINUE_PUBLIC_HOST`, default `public.<RETINUE_DOMAIN>`.
- At start the retinue entrypoint checks the declarations and writes them to
  `chambers/_generated/public/publications.json`
  (`scripts/public_folders.py write`); the server re-reads that file when it
  changes. A changed `chambers.json` takes effect at the next start of the
  retinue container.
- The server reads the chambers volume read-only, runs unprivileged on a
  read-only filesystem, and is on a network of its own with Traefik alone, so
  an anonymous request reaches this server and nothing behind it. A chamber
  linked from a `path` or bind-mounted in the override lives outside the
  chambers volume: mount it into the `public` service too, as
  `/chambers/<name>:ro` (as for `qlever-life`).
- **Its own host** keeps what it serves off the dashboard's origin: a staged
  page cannot read the dashboard's cookies or storage, or register a service
  worker over it.
- **All published folders share that one origin with each other.** Apps
  staged by two chambers (or two apps in one chamber) share `localStorage`,
  IndexedDB and cookies, can read each other's pages, and one may register a
  service worker over the whole host. Stage only what you would be content to
  see mixed; anything that needs isolation belongs on a host of its own. A page here can
  also set cookies for the parent domain, which the sibling hosts (Forgejo at
  `git.`) receive; the dashboard uses no cookies and refuses same-site
  requests on its acting endpoints, but never stage a page you have not read.

What the server does: `GET`/`HEAD` of a file in a declared folder; a directory
only through its `index.html` (after a redirect to the trailing-slash form, so
relative links in a web app work). What it refuses, always with the same plain
`404`: unknown names, anything outside the folder (`..`, encoded or not, and
symlinks leading out), dotfiles, directories without an `index.html`, a file asked for with a trailing slash.
Other methods get `405`. The redirect keeps the query string. Files carry
`Last-Modified` (a matching `If-Modified-Since` gets `304`) and single byte
ranges are served (`206`; an `If-Range` that no longer matches gets the
whole file), so downloads resume and video plays in every
browser; multiple ranges in one request are not supported (`416`). Every response carries `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer` and `X-Robots-Tag: noindex, nofollow`;
`/robots.txt` disallows everything. No server-side code ever runs: a staged
"web application" is HTML, CSS and JavaScript executed in the visitor's
browser.

## Working with it

- **Publishing is an outward-facing act**, like sending a message: write into
  a public folder only on the user's word. Chambers should declare their
  public folder **Tier 2** in their `INSTRUCTIONS.md`.
- **Unguessable links** are the chamber's job: put a long random segment in the
  path where a file should not be found by guessing, e.g.
  `public/$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')/report.pdf`.
  It is not access control: whoever has the link can open it, and link
  previews in messengers and mail clients fetch it too.
- **Removing is the chamber's job too.** Nothing expires. Note that a file once
  committed stays in the chamber's git history after it is deleted — anyone
  who can read the repository can still get it, though the server no longer
  serves it. Keep large or short-lived files out of git if the chamber's
  `.gitignore` allows (the server serves untracked files as well).
- **The link** for the user: `python3 scripts/public_folders.py url <chamber>
  <path>` (relative to the folder or to the chamber root);
  `public_folders.py list` shows every published folder. The base comes from
  `RETINUE_PUBLIC_BASE_URL`, else `RETINUE_PUBLIC_HOST`, else
  `public.<RETINUE_DOMAIN>`.

On a host that runs a proxy of its own instead of the shipped Traefik, route
the public host to the `public` service's port 8080 without any sign-in
middleware, and set `RETINUE_PUBLIC_BASE_URL` so the links are right.
