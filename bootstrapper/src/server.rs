//! The web page and its JSON API.
//!
//! Every API call carries the one-time token in a header; the page itself
//! is public to whoever reaches the listener, which is only root (the Unix
//! socket) or this host's loopback. Requests whose Host is not a loopback
//! name are refused, so a web page elsewhere cannot reach the API through a
//! name that resolves to 127.0.0.1.

use crate::chambers;
use crate::envfile::{self, EnvFile};
use crate::instance::Instance;
use crate::jobs::Jobs;
use crate::util::{self, has_command, run, sh_quote};
use serde_json::{json, Map, Value};
use std::io::{Cursor, Read};
use std::path::PathBuf;
use tiny_http::{Header, Method, Request, Response};

const INDEX: &str = include_str!("../ui/index.html");
const APP_JS: &str = include_str!("../ui/app.js");
const STYLE: &str = include_str!("../ui/style.css");
const FORGE_JS: &str = include_str!("../ui/vendor/forge.min.js"); // node-forge 1.4.4, ui/vendor/forge.LICENSE
const MAX_BODY: u64 = 1024 * 1024;

pub struct Ctx {
    pub inst: Instance,
    pub jobs: Jobs,
    pub token: String,
    pub release_url: String,
}

/// What the main loop does after answering.
pub enum After {
    Continue,
    /// Replace this process with the (new) binary at the path.
    Exec(PathBuf),
    /// The request was turned away before its body was read: answer it off
    /// the main loop. tiny_http reads what is left of a body when the request
    /// is dropped, and a client that never sends it would hold that loop,
    /// and with it the page, for as long as it likes.
    Unread,
    /// The request declares a body larger than its call takes: do not answer
    /// it and never drop it (see `too_large`).
    Abandon,
}

type Resp = Response<Cursor<Vec<u8>>>;

struct ApiError(u16, String);

impl From<String> for ApiError {
    fn from(s: String) -> Self {
        ApiError(400, s)
    }
}
impl From<&str> for ApiError {
    fn from(s: &str) -> Self {
        ApiError(400, s.to_string())
    }
}

type ApiResult = Result<Value, ApiError>;

fn header(name: &str, value: &str) -> Header {
    Header::from_bytes(name.as_bytes(), value.as_bytes()).expect("valid header")
}

fn respond(status: u16, content_type: &str, body: Vec<u8>) -> Resp {
    Response::from_data(body)
        .with_status_code(status)
        .with_header(header("Content-Type", content_type))
        .with_header(header("Cache-Control", "no-store"))
        .with_header(header("X-Content-Type-Options", "nosniff"))
        .with_header(header("X-Frame-Options", "DENY"))
        .with_header(header("Referrer-Policy", "no-referrer"))
        .with_header(header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        ))
}

fn json_resp(status: u16, v: &Value) -> Resp {
    respond(status, "application/json", v.to_string().into_bytes())
}

fn header_value<'a>(req: &'a Request, name: &'static str) -> Option<&'a str> {
    req.headers().iter().find(|h| h.field.equiv(name)).map(|h| h.value.as_str())
}

/// Host is a loopback name (with any port).
fn loopback_host(host: &str) -> bool {
    let name = if let Some(rest) = host.strip_prefix('[') {
        rest.split(']').next().unwrap_or("")
    } else {
        host.rsplit_once(':').map(|(h, _)| h).unwrap_or(host)
    };
    matches!(name, "localhost" | "127.0.0.1" | "::1")
}

fn query_param(query: &str, key: &str) -> Option<String> {
    query.split('&').find_map(|kv| {
        let (k, v) = kv.split_once('=')?;
        (k == key).then(|| v.to_string())
    })
}

/// Whether a request to `path` declares a body larger than that call takes.
///
/// This is checked before anything else, the token included, because of what
/// tiny_http 0.12 does with a body nobody read: when the request is dropped
/// it reads the rest into one buffer as large as the declared Content-Length.
/// A length that cannot be allocated aborts the process, so one request
/// without a token could end the bootstrapper. Such a request is neither
/// answered nor dropped (`After::Abandon`); the page checks an upload's size
/// before it sends one.
fn too_large(path: &str, declared: Option<usize>) -> bool {
    let limit = if path == "/api/chambers/upload" { MAX_UPLOAD } else { MAX_BODY };
    declared.is_some_and(|n| n as u64 > limit)
}

pub fn handle(ctx: &Ctx, req: &mut Request) -> (Resp, After) {
    let url = req.url().to_string();
    let (path, query) = url.split_once('?').unwrap_or((url.as_str(), ""));
    if too_large(path, req.body_length()) {
        return (json_resp(413, &json!({"error": "the request is too large"})), After::Abandon);
    }
    // Answers given before the body is read (see `After::Unread`).
    let has_body = req.body_length().is_some_and(|n| n > 0);
    let early = |resp: Resp| (resp, if has_body { After::Unread } else { After::Continue });
    if !header_value(req, "Host").is_some_and(loopback_host) {
        return early(json_resp(421, &json!({"error": "open the page through localhost"})));
    }
    let method = req.method().clone();

    if method == Method::Get {
        match path {
            "/" | "/index.html" => return early(respond(200, "text/html; charset=utf-8", INDEX.into())),
            "/app.js" => return early(respond(200, "text/javascript; charset=utf-8", APP_JS.into())),
            "/style.css" => return early(respond(200, "text/css; charset=utf-8", STYLE.into())),
            "/vendor/forge.min.js" => return early(respond(200, "text/javascript; charset=utf-8", FORGE_JS.into())),
            _ => {}
        }
    }
    let Some(api) = path.strip_prefix("/api/") else {
        return early(json_resp(404, &json!({"error": "not found"})));
    };
    if !header_value(req, "X-Bootstrapper-Token").is_some_and(|t| util::same(t, &ctx.token)) {
        return early(json_resp(401, &json!({"error": "missing or wrong token: open the link the bootstrapper printed"})));
    }

    if method == Method::Post && api == "chambers/upload" {
        let r = upload_chamber(ctx, req, query);
        return (match r {
            Ok(v) => json_resp(200, &v),
            Err(ApiError(code, msg)) => json_resp(code, &json!({"error": msg})),
        }, After::Continue);
    }

    let body: Value = if method == Method::Post {
        let mut text = String::new();
        if req.as_reader().take(MAX_BODY).read_to_string(&mut text).is_err() {
            return (json_resp(400, &json!({"error": "unreadable body"})), After::Continue);
        }
        if text.trim().is_empty() {
            json!({})
        } else {
            match serde_json::from_str(&text) {
                Ok(v) => v,
                Err(e) => return (json_resp(400, &json!({"error": format!("bad JSON: {e}")})), After::Continue),
            }
        }
    } else {
        Value::Null
    };

    let mut after = After::Continue;
    let result: ApiResult = match (method, api) {
        (Method::Get, "status") => status(ctx),
        (Method::Get, "mailbox") => ctx.inst.env().map(|e| crate::mailbox::get(&e)).map_err(ApiError::from),
        (Method::Post, "mailbox") => save_mailbox(ctx, &body),
        (Method::Post, "mailbox/check") => check_mailbox(ctx),
        (Method::Get, "devices") => Ok(crate::certs::Certs::new(&ctx.inst.dir).summary()),
        (Method::Post, "devices") => devices(ctx, &body),
        (Method::Post, "install") => install(ctx),
        (Method::Post, "stack") => stack(ctx, &body),
        (Method::Post, "update/check") => update_check(ctx),
        (Method::Post, "update/framework") => update_framework(ctx),
        (Method::Post, "update/chambers") => update_chambers(ctx, &body),
        (Method::Post, "update/self") => match self_update(ctx) {
            Ok(exe) => {
                after = After::Exec(exe);
                Ok(json!({"restarting": true}))
            }
            Err(e) => Err(ApiError(502, e)),
        },
        (Method::Get, "essentials") => essentials(ctx),
        (Method::Post, "essentials") => save_essentials(ctx, &body),
        (Method::Get, "settings") => settings(ctx),
        (Method::Post, "settings") => save_settings(ctx, &body),
        (Method::Get, "chambers") => list_chambers(ctx),
        (Method::Post, "chambers") => save_chamber(ctx, &body),
        (Method::Get, "gateways") => gateways(ctx),
        (Method::Post, "gateways/remove") => remove_gateway(ctx, &body),
        (Method::Post, "gateways/setup") => save_gateway_setup(ctx, &body),
        (Method::Post, "gateways/caldav-check") => check_caldav(ctx),
        (Method::Get, "jobs") => Ok(json!({"jobs": ctx.jobs.list()})),
        (Method::Get, "jobs/log") => {
            let id = query_param(query, "id").unwrap_or_default();
            let offset = query_param(query, "offset").and_then(|o| o.parse().ok()).unwrap_or(0);
            ctx.jobs.log(&id, offset).map_err(|e| ApiError(404, e))
        }
        _ => Err(ApiError(404, "no such API call".into())),
    };
    match result {
        Ok(v) => (json_resp(200, &v), after),
        Err(ApiError(code, msg)) => (json_resp(code, &json!({"error": msg})), After::Continue),
    }
}

fn is_root() -> bool {
    run("id", &["-u"], None).map(|s| s.trim() == "0").unwrap_or(false)
}

/// The release asset suffix for this binary's architecture, as `uname -m`
/// spells it (the one-line start command picks the download the same way).
pub fn asset_arch() -> &'static str {
    match std::env::consts::ARCH {
        "arm" => "armv7l",
        other => other,
    }
}

fn status(ctx: &Ctx) -> ApiResult {
    let inst = &ctx.inst;
    let docker = has_command("docker");
    let compose = if docker {
        run("docker", &["compose", "version", "--short"], None).ok().map(|s| s.trim().to_string())
    } else {
        None
    };
    let env = inst.env().unwrap_or_default();
    let raw = if compose.is_some() && inst.checked_out() { inst.containers() } else { vec![] };
    // Which services the configuration runs, and which of them are one-off
    // jobs (restart "no", Compose's default): only asked once something runs.
    let services = if raw.is_empty() { vec![] } else { service_kinds(inst) };
    let containers: Vec<Value> = raw
        .iter()
        .map(|c| {
            let service = c.get("Service").and_then(Value::as_str).unwrap_or("");
            json!({
                "service": service,
                "state": c.get("State").cloned().unwrap_or(Value::Null),
                "status": c.get("Status").cloned().unwrap_or(Value::Null),
                "health": c.get("Health").cloned().unwrap_or(Value::Null),
                "exit_code": c.get("ExitCode").cloned().unwrap_or(Value::Null),
                "job": services.iter().any(|(n, job)| n == service && *job),
            })
        })
        .collect();
    let stack = stack_summary(&services, &containers);
    Ok(json!({
        "version": crate::VERSION,
        "commit": crate::COMMIT,
        "dir": inst.dir,
        "root": is_root(),
        "arch": asset_arch(),
        "docker": docker,
        "compose": compose,
        "git": has_command("git"),
        "curl": has_command("curl"),
        "checkout": inst.checked_out(),
        "repo": inst.git_state(),
        "env": inst.env_path().exists(),
        "chambers": inst.chambers_path().exists(),
        "override": {
            "present": inst.override_path().exists(),
            "mounts_chambers": inst.override_mounts_chambers(),
        },
        "domain": env.get("RETINUE_DOMAIN").unwrap_or_default(),
        "profiles": inst.profiles(&env),
        "stack": stack,
        "claude": claude_state(inst, &containers),
        "containers": containers,
        "job": ctx.jobs.running(),
    }))
}

/// The services the resolved configuration runs, each with whether it is a
/// one-off job (restart policy "no" or none, Compose's default). Empty when
/// the configuration cannot be read.
fn service_kinds(inst: &Instance) -> Vec<(String, bool)> {
    let Ok(cfg) = inst.config() else { return vec![] };
    let Some(services) = cfg.get("services").and_then(Value::as_object) else { return vec![] };
    services
        .iter()
        .map(|(name, svc)| {
            let restart = svc.get("restart").and_then(Value::as_str).unwrap_or("no");
            (name.clone(), restart == "no")
        })
        .collect()
}

/// One verdict on the whole stack, so the overview need not leave a reader
/// to work out what "17 of 19" means. Retinue counts as running when its
/// core runs: the `retinue` container, and `traefik` where the configuration
/// has it (the way in from outside). Everything else is detail:
///   stopped  — no container runs;
///   problem  — a core service stopped, restarts or is unhealthy;
///   starting — a core service has no container yet, is created or is still
///              starting its health check;
///   running  — the core runs (healthy where it has a check).
/// `attention` names other services that stopped, restart or are unhealthy,
/// and jobs (restart policy "no") that failed; `waiting` the others that are
/// not up yet. Both are shown beside any state.
fn stack_summary(services: &[(String, bool)], containers: &[Value]) -> Value {
    let mut core = vec!["retinue"];
    if services.iter().any(|(n, _)| n == "traefik") {
        core.push("traefik");
    }
    if !containers.iter().any(|c| c["state"] == "running") {
        return json!({"state": "stopped", "core": core, "attention": [], "waiting": []});
    }
    let (mut problems, mut waiting) = (Vec::new(), Vec::new());
    for c in containers {
        let name = c["service"].as_str().unwrap_or("").to_string();
        let state = c["state"].as_str().unwrap_or("");
        let health = c["health"].as_str().unwrap_or("");
        let bad = if c["job"] == true {
            match state {
                "exited" if c["exit_code"].as_i64() == Some(0) => continue,
                "exited" | "dead" => true,
                _ => false,
            }
        } else {
            match (state, health) {
                ("running", "unhealthy") | ("restarting", _) | ("exited", _) | ("dead", _) => true,
                ("running", "starting") | ("created", _) => false,
                ("running", _) => continue,
                _ => false,
            }
        };
        if bad { problems.push(name) } else { waiting.push(name) }
    }
    for (name, _) in services {
        if !containers.iter().any(|c| c["service"] == name.as_str()) {
            waiting.push(name.clone());
        }
    }
    let is_core = |n: &String| core.contains(&n.as_str());
    let state = if problems.iter().any(is_core) {
        "problem"
    } else if waiting.iter().any(is_core) || !core.iter().all(|k| containers.iter().any(|c| c["service"] == *k)) {
        "starting"
    } else {
        "running"
    };
    json!({"state": state, "core": core, "attention": problems, "waiting": waiting})
}

/// Asks the running `retinue` container for its Claude sign-in, through the
/// same `credential_status()` its /claude-auth page shows. Null while the
/// container does not run; `{"state": "unknown"}` when the question fails.
const CLAUDE_STATE_PY: &str = "import json, sys\n\
sys.path.insert(0, '/workspace/scripts')\n\
import claude_auth as a\n\
s = a.credential_status()\n\
print(json.dumps({'mode': 'oauth' if a.oauth_in_use() else 'gateway', 'state': s.get('state'), \
'reason': s.get('reason'), 'refresh_expires_at': s.get('refresh_expires_at')}))\n";

fn claude_state(inst: &Instance, containers: &[Value]) -> Value {
    let running = containers.iter().any(|c| c["service"] == "retinue" && c["state"] == "running");
    if !running {
        return Value::Null;
    }
    match inst.compose(&["exec", "-T", "retinue", "python3", "-c", CLAUDE_STATE_PY]) {
        Ok(out) => serde_json::from_str(out.trim())
            .unwrap_or_else(|e| json!({"state": "unknown", "reason": format!("unreadable answer: {e}")})),
        Err(e) => json!({"state": "unknown", "reason": e}),
    }
}

fn need_checkout(ctx: &Ctx) -> Result<(), ApiError> {
    if ctx.inst.checked_out() {
        Ok(())
    } else {
        Err(ApiError(409, "Retinue is not installed yet: run Install first".into()))
    }
}

fn need_docker(ctx: &Ctx) -> Result<(), ApiError> {
    need_checkout(ctx)?;
    if has_command("docker") {
        Ok(())
    } else {
        Err(ApiError(409, "Docker is not installed yet: run Install first".into()))
    }
}

fn start_job(ctx: &Ctx, title: &str, script: &str) -> ApiResult {
    ctx.jobs.start(title, script, &ctx.inst.dir).map(|j| json!({"job": j})).map_err(|e| ApiError(409, e))
}

fn install(ctx: &Ctx) -> ApiResult {
    if !is_root() {
        return Err(ApiError(403, "installing needs root: start the bootstrapper with sudo".into()));
    }
    ctx.jobs.start("Install Docker and Retinue", &ctx.inst.install_script(), std::path::Path::new("/"))
        .map(|j| json!({"job": j}))
        .map_err(|e| ApiError(409, e))
}

fn service_name(s: &str) -> Result<&str, ApiError> {
    if !s.is_empty() && s.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_') {
        Ok(s)
    } else {
        Err("not a service name".into())
    }
}

fn stack(ctx: &Ctx, body: &Value) -> ApiResult {
    need_docker(ctx)?;
    let c = ctx.inst.compose_cmd();
    let action = body.get("action").and_then(Value::as_str).unwrap_or("");
    let service = match body.get("service").and_then(Value::as_str) {
        Some(s) => Some(service_name(s)?),
        None => None,
    };
    let env = ctx.inst.env()?;
    let profiles = ctx.inst.profiles(&env);
    let edge = profiles.iter().any(|p| p == "edge");
    if action == "start" && edge && env.get("RETINUE_DOMAIN").unwrap_or_default().is_empty() {
        return Err("set the domain first (Essentials): the shipped Traefik needs it".into());
    }
    match (action, service) {
        ("start", None) => {
            let notes = ctx.inst.ensure_files()?;
            let mut v = start_job(ctx, "Start Retinue", &format!("{c} up -d --build --remove-orphans"))?;
            v["notes"] = json!(notes);
            Ok(v)
        }
        ("restart", None) => start_job(ctx, "Restart Retinue", &format!("{c} restart")),
        ("restart", Some(s)) => start_job(ctx, &format!("Restart {s}"), &format!("{c} restart {s}")),
        // A new container, so a changed override (mounts, environment) and
        // the chambers manifest both take effect.
        ("recreate", Some(s)) => start_job(ctx, &format!("Recreate {s}"), &format!("{c} up -d --no-deps --force-recreate {s}")),
        ("stop", None) => start_job(ctx, "Stop Retinue", &format!("{c} stop")),
        _ => Err("unknown action".into()),
    }
}

fn git(ctx: &Ctx, args: &[&str]) -> Result<String, String> {
    let dir = ctx.inst.dir.to_string_lossy().to_string();
    let mut all = vec!["-C", dir.as_str()];
    all.extend_from_slice(args);
    run("git", &all, None).map(|s| s.trim().to_string())
}

fn update_check(ctx: &Ctx) -> ApiResult {
    need_checkout(ctx)?;
    let branch = git(ctx, &["rev-parse", "--abbrev-ref", "HEAD"])?;
    if branch == "HEAD" {
        return Ok(json!({
            "detached": true,
            "note": "This checkout is pinned to a commit (for example a submodule of a deployment repository): update it the way that deployment does.",
        }));
    }
    git(ctx, &["fetch", "--quiet", "origin"]).map_err(|e| ApiError(502, format!("git fetch: {e}")))?;
    let upstream = git(ctx, &["rev-parse", "--abbrev-ref", "@{u}"]).map_err(|_| ApiError(409, format!("branch {branch} tracks no remote branch")))?;
    let log = git(ctx, &["log", "--format=%h %cs %s", "HEAD..@{u}"])?;
    let ahead = git(ctx, &["rev-list", "--count", "@{u}..HEAD"]).unwrap_or_default();
    let changes = git(ctx, &["status", "--porcelain", "--untracked-files=no"]).unwrap_or_default();
    Ok(json!({
        "detached": false,
        "branch": branch,
        "upstream": upstream,
        "commits": log.lines().collect::<Vec<_>>(),
        "local_commits": ahead.parse::<u64>().unwrap_or(0),
        "local_changes": changes.lines().count(),
    }))
}

fn update_framework(ctx: &Ctx) -> ApiResult {
    need_docker(ctx)?;
    let dir = sh_quote(&ctx.inst.dir.to_string_lossy());
    let c = ctx.inst.compose_cmd();
    start_job(
        ctx,
        "Update Retinue",
        &format!("git -C {dir} pull --ff-only\ngit -C {dir} log -1 --format='Now at %h %cs %s'\n{c} up -d --build --remove-orphans"),
    )
}

fn update_chambers(ctx: &Ctx, body: &Value) -> ApiResult {
    need_docker(ctx)?;
    let name = body.get("name").and_then(Value::as_str).unwrap_or("");
    if !name.is_empty() {
        chambers::validate_name(name)?;
    }
    let inner = r#"for d in /workspace/chambers/*/; do
  d=${d%/}; n=$(basename "$d")
  [ -L "$d" ] && continue
  [ -d "$d/.git" ] || continue
  [ -z "$ONLY" ] || [ "$n" = "$ONLY" ] || continue
  echo "== $n"
  if git -C "$d" rev-parse --abbrev-ref '@{u}' >/dev/null 2>&1; then
    git -C "$d" pull --ff-only || echo "(not updated: see above)"
  else
    echo "(no upstream branch: nothing to pull)"
  fi
done"#;
    let c = ctx.inst.compose_cmd();
    let title = if name.is_empty() { "Update all chambers".to_string() } else { format!("Update chamber {name}") };
    start_job(ctx, &title, &format!("{c} exec -T -e ONLY={} retinue sh -c {}", sh_quote(name), sh_quote(inner)))
}

/// Download the newest bootstrapper, check it, put it in place of this one.
fn self_update(ctx: &Ctx) -> Result<PathBuf, String> {
    if !has_command("curl") || !has_command("sha256sum") {
        return Err("updating needs curl and sha256sum".into());
    }
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let name = exe.file_name().and_then(|n| n.to_str()).unwrap_or("retinue-bootstrapper").to_string();
    let new = exe.with_file_name(format!(".{name}.new"));
    let asset = format!("retinue-bootstrapper-{}", asset_arch());
    let base = ctx.release_url.trim_end_matches('/');
    let new_s = new.to_string_lossy().to_string();
    run("curl", &["-fsSL", "-o", &new_s, &format!("{base}/{asset}")], None).map_err(|e| format!("download: {e}"))?;
    let sums = run("curl", &["-fsSL", &format!("{base}/SHA256SUMS")], None).map_err(|e| format!("download SHA256SUMS: {e}"))?;
    let expected = sums
        .lines()
        .find_map(|l| {
            let mut parts = l.split_whitespace();
            let (h, f) = (parts.next()?, parts.next()?);
            (f.trim_start_matches('*') == asset).then(|| h.to_string())
        })
        .ok_or_else(|| format!("{asset} is not listed in SHA256SUMS"))?;
    let actual = run("sha256sum", &[&new_s], None)?;
    if actual.split_whitespace().next() != Some(expected.as_str()) {
        let _ = std::fs::remove_file(&new);
        return Err("the download does not match its checksum".into());
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&new, std::fs::Permissions::from_mode(0o755)).map_err(|e| e.to_string())?;
    }
    let version = run(&new_s, &["--version"], None).map_err(|e| format!("the new binary does not run: {e}"))?;
    if !version.starts_with("retinue-bootstrapper") {
        return Err("the download is not a retinue-bootstrapper".into());
    }
    std::fs::rename(&new, &exe).map_err(|e| format!("replacing {}: {e}", exe.display()))?;
    Ok(exe)
}

/// The users in TRAEFIK_BASIC_AUTH_USERS (`user:hash`, comma-separated).
fn auth_users(env: &EnvFile) -> Vec<(String, String)> {
    env.get("TRAEFIK_BASIC_AUTH_USERS")
        .unwrap_or_default()
        .split([',', '\n'])
        .filter_map(|e| {
            let (u, h) = e.trim().split_once(':')?;
            (!u.trim().is_empty()).then(|| (u.trim().to_string(), h.trim().to_string()))
        })
        .collect()
}

fn essentials(ctx: &Ctx) -> ApiResult {
    let env = ctx.inst.env()?;
    let suggestions: Vec<String> = ctx.inst.addresses().iter().map(|a| format!("{}.nip.io", a.replace('.', "-"))).collect();
    Ok(json!({
        "domain": env.get("RETINUE_DOMAIN").unwrap_or_default(),
        "suggestions": suggestions,
        "profiles": ctx.inst.profiles(&env),
        "acme_email": env.get("RETINUE_ACME_EMAIL").unwrap_or_default(),
        "users": auth_users(&env).into_iter().map(|(u, _)| u).collect::<Vec<_>>(),
        "forgejo_owner": env.get("FORGEJO_OWNER_USER").unwrap_or_default(),
        "env_exists": ctx.inst.env_path().exists(),
    }))
}

fn field<'a>(body: &'a Value, key: &str) -> Option<&'a str> {
    body.get(key).and_then(Value::as_str).map(str::trim)
}

/// The mail gateway's Mailbox form.
fn save_mailbox(ctx: &Ctx, body: &Value) -> ApiResult {
    need_checkout(ctx)?;
    let mut env = ctx.inst.env()?;
    let mut notes = crate::mailbox::save(&mut env, body)?;
    ctx.inst.save_env(&env)?;
    notes.push("Saved. Start / apply changes restarts the mail gateway with it.".into());
    Ok(json!({"notes": notes, "mailbox": crate::mailbox::get(&env)}))
}

/// Log in with the saved settings from a short-lived mail-gateway container,
/// then adopt the Sent and Drafts folders the server names.
fn check_mailbox(ctx: &Ctx) -> ApiResult {
    need_docker(ctx)?;
    let built = ctx.inst.containers().iter().any(|c| c["Service"] == "mail-gateway");
    if !built {
        return Err("the mail gateway is not built yet: Start Retinue once, then check".into());
    }
    let out = ctx
        .inst
        .compose(&["run", "--rm", "--no-deps", "-T", "--entrypoint", "python3", "mail-gateway", "-c", crate::mailbox::CHECK_PY])
        .map_err(|e| ApiError(502, format!("the check did not run: {e}")))?;
    let mut result = crate::mailbox::parse_check(&out)?;
    if result["imap"] == "ok" {
        let mut env = ctx.inst.env()?;
        let adopted = crate::mailbox::adopt_folders(&mut env, &result);
        if !adopted.is_empty() {
            ctx.inst.save_env(&env)?;
        }
        result["adopted"] = json!(adopted);
    }
    Ok(result)
}

/// The Devices card: sign a device's certificate request (its key is made
/// in the browser and never comes here), or revoke a certificate.
fn devices(ctx: &Ctx, body: &Value) -> ApiResult {
    need_checkout(ctx)?;
    let certs = crate::certs::Certs::new(&ctx.inst.dir);
    let domain = ctx.inst.env()?.get("RETINUE_DOMAIN").unwrap_or_default();
    let name = body.get("name").and_then(Value::as_str).unwrap_or("").trim();
    let op = body.get("op").and_then(Value::as_str).unwrap_or("");
    if op != "new_ca" && !simple_name(name) {
        return Err("a device name is letters, digits, '.', '_' and '-'".into());
    }
    match op {
        "sign" => {
            let csr = body.get("csr").and_then(Value::as_str).unwrap_or("");
            let mut v = certs.sign(name, csr, &domain)?;
            if v["ca_published"] == true {
                let (note, job) = restart_traefik_for_ca(ctx);
                v["note"] = json!(note);
                v["job"] = job;
            }
            Ok(v)
        }
        "revoke" => {
            certs.revoke(name)?;
            Ok(json!({"note": format!("Revoked {name}: the dashboard refuses its certificate from now on.")}))
        }
        "new_ca" => {
            certs.replace_ca(&domain)?;
            let (note, job) = restart_traefik_for_ca(ctx);
            Ok(json!({"note": format!("New CA. Issue your devices' certificates again. {note}"), "job": job}))
        }
        _ => Err("unknown op".into()),
    }
}

/// Traefik loads the client CA when it starts (deploy/traefik/edge/render.sh).
/// Returns what to tell, and the job (null when none started).
fn restart_traefik_for_ca(ctx: &Ctx) -> (String, Value) {
    let traefik_runs = ctx.inst.containers().iter().any(|c| c["Service"] == "traefik" && c["State"] == "running");
    if !traefik_runs {
        return ("Client certificates are switched on with the next Start.".to_string(), Value::Null);
    }
    let c = ctx.inst.compose_cmd();
    match start_job(ctx, "Enable client certificates", &format!("{c} restart traefik")) {
        Ok(v) => ("Restarting Traefik, which loads the CA.".to_string(), v["job"].clone()),
        Err(ApiError(_, e)) => (format!("Restart traefik to load the CA ({e})."), Value::Null),
    }
}

fn simple_name(s: &str) -> bool {
    !s.is_empty() && s.len() <= 64 && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}

fn save_essentials(ctx: &Ctx, body: &Value) -> ApiResult {
    need_checkout(ctx)?;
    let mut env = ctx.inst.env()?;
    let mut notes: Vec<String> = vec![];
    let s = |k: &'static str| field(body, k);

    if let Some(list) = body.get("profiles").and_then(Value::as_array) {
        let mut profiles: Vec<String> = vec![];
        for p in list {
            let p = p.as_str().ok_or("profiles are names")?;
            if !simple_name(p) {
                return Err(format!("not a profile name: {p}").into());
            }
            if !profiles.iter().any(|q| q == p) {
                profiles.push(p.to_string());
            }
        }
        env.set("COMPOSE_PROFILES", &profiles.join(","));
        let edge = profiles.iter().any(|p| p == "edge");
        // With the shipped Traefik the dashboard trusts it by name; without
        // it that name resolves to nothing, which would refuse every
        // user-authority request (see .env.example, EDGE_PROXY_PEERS).
        match (edge, env.get("EDGE_PROXY_PEERS").as_deref()) {
            (true, None) => env.set("EDGE_PROXY_PEERS", "traefik"),
            (false, Some("traefik")) => {
                env.unset("EDGE_PROXY_PEERS");
                notes.push("EDGE_PROXY_PEERS removed: it named the shipped Traefik, which is now off".into());
            }
            _ => {}
        }
    }
    if let Some(domain) = s("domain") {
        let domain = domain.to_ascii_lowercase();
        if domain.is_empty() {
            env.unset("RETINUE_DOMAIN");
        } else if util::valid_domain(&domain) {
            env.set("RETINUE_DOMAIN", &domain);
        } else {
            return Err(format!("not a usable host name: {domain}").into());
        }
    }
    if let Some(email) = s("acme_email") {
        if email.is_empty() {
            env.unset("RETINUE_ACME_EMAIL");
        } else if email.contains('@') && !email.contains(char::is_whitespace) {
            env.set("RETINUE_ACME_EMAIL", email);
        } else {
            return Err("not an e-mail address".into());
        }
    }
    if let Some(owner) = s("forgejo_owner") {
        if owner.is_empty() {
            env.unset("FORGEJO_OWNER_USER");
        } else if owner == "retinue" || !simple_name(owner) {
            return Err("Forgejo's owner is a plain user name, and not `retinue` (the agents' account)".into());
        } else {
            env.set("FORGEJO_OWNER_USER", owner);
        }
    }
    let mut users = auth_users(&env);
    let mut users_changed = false;
    if let Some(gone) = s("remove_user").filter(|u| !u.is_empty()) {
        users.retain(|(u, _)| u != gone);
        users_changed = true;
    }
    if let Some(password) = body.get("password").and_then(Value::as_str).filter(|p| !p.is_empty()) {
        let user = s("user").unwrap_or("");
        if !simple_name(user) {
            return Err("the sign-in name is letters, digits, '.', '_' and '-'".into());
        }
        if password.chars().count() < 10 {
            return Err("use a password of at least 10 characters".into());
        }
        let hash = crate::apr1::apr1(password, &crate::apr1::salt());
        match users.iter_mut().find(|(u, _)| u == user) {
            Some(entry) => entry.1 = hash,
            None => users.push((user.to_string(), hash)),
        }
        users_changed = true;
    }
    if users_changed {
        let joined = users.iter().map(|(u, h)| format!("{u}:{h}")).collect::<Vec<_>>().join(",");
        if joined.is_empty() {
            env.unset("TRAEFIK_BASIC_AUTH_USERS");
        } else {
            env.set("TRAEFIK_BASIC_AUTH_USERS", &joined);
        }
    }
    notes.extend(generate_secrets(&mut env));
    ctx.inst.save_env(&env)?;
    notes.extend(ctx.inst.ensure_files()?);
    let mut v = essentials(ctx)?;
    v["notes"] = json!(notes);
    Ok(v)
}

/// Secrets the stack needs and nobody should have to invent, generated when
/// unset: the LiteLLM database (whose container refuses to initialise
/// without a password) and keys, and the shared tokens.
fn generate_secrets(env: &mut EnvFile) -> Vec<String> {
    let mut notes = vec![];
    let unset = |env: &EnvFile, k: &str| env.get(k).unwrap_or_default().is_empty();
    for key in ["UPDATER_TOKEN", "CHAT_ERASE_TOKEN", "LITELLM_DB_PASSWORD"] {
        if unset(env, key) {
            env.set(key, &util::random_hex(32));
            notes.push(format!("generated {key}"));
        }
    }
    if unset(env, "DATABASE_URL") {
        let password = percent_encode(&env.get("LITELLM_DB_PASSWORD").unwrap_or_default());
        env.set("DATABASE_URL", &format!("postgresql://litellm:{password}@litellm-db:5432/litellm"));
        notes.push("set DATABASE_URL to the LiteLLM database".into());
    }
    if unset(env, "LITELLM_MASTER_KEY") {
        env.set("LITELLM_MASTER_KEY", &format!("sk-retinue-{}", util::random_hex(24)));
        notes.push("generated LITELLM_MASTER_KEY".into());
    }
    // Its own value, so the master key can be rotated later without losing
    // the credentials LiteLLM stores encrypted with it.
    if unset(env, "LITELLM_SALT_KEY") {
        env.set("LITELLM_SALT_KEY", &util::random_hex(32));
        notes.push("generated LITELLM_SALT_KEY".into());
    }
    notes
}

/// Percent-encode everything but RFC 3986's unreserved characters.
fn percent_encode(s: &str) -> String {
    s.bytes()
        .map(|b| {
            if b.is_ascii_alphanumeric() || b"-._~".contains(&b) {
                (b as char).to_string()
            } else {
                format!("%{b:02X}")
            }
        })
        .collect()
}

/// The example's groups with the instance's values. Secret values are not
/// sent: the page only learns whether they are set.
fn groups_json(groups: &[envfile::Group], env: &EnvFile, only: Option<&[String]>) -> Vec<Value> {
    groups
        .iter()
        .filter_map(|g| {
            let keys: Vec<Value> = g
                .keys
                .iter()
                .filter(|k| only.is_none_or(|o| o.contains(&k.name)))
                .map(|k| {
                    let value = env.get(&k.name);
                    let secret = envfile::is_secret(&k.name) || value.as_deref().is_some_and(envfile::looks_secret);
                    let set = value.is_some();
                    let shown = if secret { None } else { value };
                    let example = if secret { String::new() } else { k.example.clone() };
                    json!({
                        "name": k.name,
                        "example": example,
                        "hint": k.hint,
                        "optional": k.optional,
                        "secret": secret,
                        "set": set,
                        "value": shown,
                    })
                })
                .collect();
            if only.is_some() && keys.is_empty() {
                return None;
            }
            Some(json!({"section": g.section, "help": g.help, "keys": keys}))
        })
        .collect()
}

fn example(ctx: &Ctx) -> Result<Vec<envfile::Group>, ApiError> {
    need_checkout(ctx)?;
    let text = std::fs::read_to_string(ctx.inst.example_path()).map_err(|e| ApiError(500, format!(".env.example: {e}")))?;
    Ok(envfile::parse_example(&text))
}

fn settings(ctx: &Ctx) -> ApiResult {
    let groups = example(ctx)?;
    let env = ctx.inst.env()?;
    let known: Vec<&str> = groups.iter().flat_map(|g| g.keys.iter().map(|k| k.name.as_str())).collect();
    let other: Vec<Value> = env
        .keys()
        .into_iter()
        .filter(|k| !known.contains(&k.as_str()))
        .map(|k| {
            let value = env.get(&k);
            let secret = envfile::is_secret(&k) || value.as_deref().is_some_and(envfile::looks_secret);
            let shown = if secret { None } else { value };
            json!({"name": k, "example": "", "hint": "", "optional": true, "secret": secret, "set": true, "value": shown})
        })
        .collect();
    let mut out = groups_json(&groups, &env, None);
    if !other.is_empty() {
        out.push(json!({"section": "Not in .env.example", "help": "Set in this instance's .env but not described in .env.example.", "keys": other}));
    }
    Ok(json!({"groups": out}))
}

fn valid_key(k: &str) -> bool {
    let mut b = k.bytes();
    matches!(b.next(), Some(c) if c.is_ascii_uppercase())
        && b.all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == b'_')
}

fn save_settings(ctx: &Ctx, body: &Value) -> ApiResult {
    need_checkout(ctx)?;
    let mut env = ctx.inst.env()?;
    let empty = Map::new();
    let set = body.get("set").and_then(Value::as_object).unwrap_or(&empty);
    for (k, v) in set {
        let v = v.as_str().ok_or_else(|| format!("{k}: the value must be text"))?;
        if !valid_key(k) {
            return Err(format!("not a variable name: {k}").into());
        }
        if v.contains('\0') {
            return Err(format!("{k}: invalid character").into());
        }
        if k == "RETINUE_DOMAIN" && !v.is_empty() && !util::valid_domain(v) {
            return Err(format!("not a usable host name: {v}").into());
        }
        env.set(k, v);
    }
    if let Some(list) = body.get("unset").and_then(Value::as_array) {
        for k in list.iter().filter_map(Value::as_str) {
            if valid_key(k) {
                env.unset(k);
            }
        }
    }
    ctx.inst.save_env(&env)?;
    Ok(json!({"saved": true, "note": "Saved. Start / apply changes recreates the containers whose settings changed."}))
}

fn list_chambers(ctx: &Ctx) -> ApiResult {
    need_checkout(ctx)?;
    let doc = chambers::load(&ctx.inst.chambers_path())?;
    let env = ctx.inst.env()?;
    Ok(json!({
        "exists": ctx.inst.chambers_path().exists(),
        "chambers": doc["chambers"],
        "forge": ctx.inst.profiles(&env).iter().any(|p| p == "forge"),
        "mounted": ctx.inst.override_mounts_chambers(),
    }))
}

fn strings(v: &Value) -> Vec<String> {
    v.as_array().into_iter().flatten().filter_map(|k| k.as_str().map(String::from)).collect()
}

/// A file's contents before a change, to put back if the step that goes
/// with the change cannot start.
struct Saved(PathBuf, Option<String>);

impl Saved {
    fn take(path: PathBuf) -> Saved {
        let text = std::fs::read_to_string(&path).ok();
        Saved(path, text)
    }
    fn restore(&self, mode: u32) {
        match &self.1 {
            Some(text) => {
                let _ = util::write_atomic(&self.0, text, mode);
            }
            None => {
                let _ = std::fs::remove_file(&self.0);
            }
        }
    }
}

/// Change files, then start the job that goes with the change. Nothing is
/// changed while another job runs, and the files are put back if the job
/// cannot start, so a refused request leaves the configuration as it was.
fn change_then_job(
    ctx: &Ctx,
    files: &[(PathBuf, u32)],
    change: impl FnOnce() -> Result<(), ApiError>,
    title: &str,
    script: &str,
) -> ApiResult {
    if let Some(r) = ctx.jobs.running() {
        return Err(ApiError(409, format!("\"{}\" is still running; wait for it to finish", r["title"].as_str().unwrap_or("a step"))));
    }
    let saved: Vec<(Saved, u32)> = files.iter().map(|(p, m)| (Saved::take(p.clone()), *m)).collect();
    let undo = || saved.iter().for_each(|(s, m)| s.restore(*m));
    if let Err(e) = change() {
        undo();
        return Err(e);
    }
    start_job(ctx, title, script).inspect_err(|_| undo())
}

/// The shell lines that make a running Retinue pick up a changed manifest
/// (and a changed override): it reads chambers.json when it starts.
fn recreate_retinue_if_running(c: &str) -> String {
    format!("if [ -n \"$({c} ps -q --status running retinue)\" ]; then {c} up -d --no-deps --force-recreate retinue; else echo 'Retinue is stopped: Start picks the change up.'; fi\n")
}

/// `sh -c` in a one-off retinue container with the chambers volume: works
/// whether Retinue runs or not.
fn in_chambers_volume(c: &str, script: &str, args: &[&str]) -> String {
    let quoted: Vec<String> = args.iter().map(|a| sh_quote(a)).collect();
    format!("{c} run --rm --no-deps -T --entrypoint sh retinue -c {} sh {}\n", sh_quote(script), quoted.join(" "))
}

fn save_chamber(ctx: &Ctx, body: &Value) -> ApiResult {
    need_checkout(ctx)?;
    let path = ctx.inst.chambers_path();
    let mut doc = chambers::load(&path)?;
    let c = ctx.inst.compose_cmd();
    let files = [(path.clone(), 0o644), (ctx.inst.override_path(), 0o644)];
    match body.get("op").and_then(Value::as_str).unwrap_or("") {
        "save" => {
            let entry = body.get("entry").and_then(Value::as_object).ok_or("no entry")?;
            let name = entry.get("name").and_then(Value::as_str).unwrap_or("").to_string();
            let create = body.get("create").and_then(Value::as_bool).unwrap_or(false);
            if create && chambers::get(&doc, &name).is_some() {
                return Err(format!("there is already a chamber {name}").into());
            }
            chambers::upsert(&mut doc, entry)?;
            let url_envs: Vec<String> = chambers::url_envs(&doc);
            // Checked before anything is written: an override of the
            // operator's own that does not pass a url_env variable through.
            ctx.inst.check_override(&url_envs)?;
            let apply = || -> Result<(), ApiError> {
                chambers::save(&path, &doc)?;
                ctx.inst.sync_override(&url_envs)?;
                Ok(())
            };
            if create {
                let inner = "git init -q -b main\nprintf '# %s\\n\\nA Retinue chamber.\\n' \"$1\" > README.md\ngit add README.md\n\
                             git -c user.name=Retinue -c user.email=retinue@localhost commit -q -m 'New chamber'\n\
                             echo \"Created $d\"\n";
                return create_chamber(ctx, &doc, &url_envs, &name, inner, &[], None);
            }
            if ctx.jobs.running().is_some() {
                return Err(ApiError(409, "a step is still running; wait for it to finish".into()));
            }
            apply()?;
            Ok(json!({"chambers": doc["chambers"], "restart": true}))
        }
        "remove" => {
            let name = body.get("name").and_then(Value::as_str).unwrap_or("").to_string();
            chambers::validate_name(&name)?;
            let entry = chambers::get(&doc, &name).cloned().ok_or("no such chamber")?;
            if body.get("confirm").and_then(Value::as_str) != Some(name.as_str()) {
                return Err("type the chamber's name to confirm".into());
            }
            chambers::remove(&mut doc, &name);
            let url_envs = chambers::url_envs(&doc);
            // Its directory goes too: Retinue finds plugins and instructions
            // by scanning the chambers tree, so a directory left there would
            // keep the chamber active. For a `path` entry that is only the
            // link; the folder in the checkout stays.
            let rm = "rm -rf -- \"/workspace/chambers/$1\" && echo \"Removed /workspace/chambers/$1\"";
            let script = format!("{}{}", in_chambers_volume(&c, rm, &[&name]), recreate_retinue_if_running(&c));
            let apply = || -> Result<(), ApiError> {
                chambers::save(&path, &doc)?;
                ctx.inst.sync_override(&url_envs)?;
                Ok(())
            };
            let mut v = change_then_job(ctx, &files, apply, &format!("Remove chamber {name}"), &script)?;
            v["chambers"] = doc["chambers"].clone();
            if entry.get("path").is_some() {
                v["note"] = json!("Its folder in the Retinue checkout stays; only the link in the chambers tree is removed.");
            }
            Ok(v)
        }
        _ => Err("unknown operation".into()),
    }
}

/// The job that makes a chamber's directory in a one-off retinue container
/// (see `create_chamber`) and then restarts Retinue.
///
/// chambers.json names the chamber before this job runs. If the directory
/// cannot be made (a .zip that is refused, an image that is not built yet),
/// the job writes `before`, the manifest's text from before the change, back
/// to `manifest`: an entry without a source and without contents stops
/// Retinue's next start (scripts/entrypoint.sh, "No URL for chamber"). A
/// directory made halfway is removed, so the same name can be tried again.
#[allow(clippy::too_many_arguments)]
fn create_script(
    c: &str,
    name: &str,
    fill: &str,
    extra: &[&str],
    stdin: Option<&std::path::Path>,
    forge: bool,
    manifest: &std::path::Path,
    before: &str,
) -> String {
    let inner = format!(
        "set -e\nd=\"/workspace/chambers/$1\"\nif [ -e \"$d\" ]; then echo \"$d exists already\"; exit 1; fi\n\
         mkdir -p \"$d\" && cd \"$d\"\n\
         trap 'if [ $? -ne 0 ]; then cd /; rm -rf -- \"$d\"; fi' EXIT\n{fill}{forgejo}",
        forgejo = if forge { "python3 /workspace/scripts/forgejo-chambers.py --once || true\n" } else { "" },
    );
    let mut args = vec![name];
    args.extend_from_slice(extra);
    let mut run = in_chambers_volume(c, &inner, &args).trim_end().to_string();
    let mut head = String::new();
    if let Some(f) = stdin {
        let f = sh_quote(&f.to_string_lossy());
        head = format!("trap 'rm -f {f}' EXIT\n");
        run = format!("{run} < {f}");
    }
    let undo = format!(
        "printf '%s' {} > {}\necho 'Not created: chambers.json is as it was before.'\nexit 1\n",
        sh_quote(before),
        sh_quote(&manifest.to_string_lossy()),
    );
    format!("{head}{run} || {{\n{undo}}}\n{}", recreate_retinue_if_running(c))
}

/// The shared end of making a chamber in the chambers volume: write
/// chambers.json and the override, then a job makes the directory, runs
/// `fill` in it (`$1` the name, `$d` the directory, then `extra` args),
/// hands it to Forgejo when that runs, and restarts Retinue. With `stdin`,
/// that file is fed to the fill step and deleted when the job ends.
fn create_chamber(
    ctx: &Ctx,
    doc: &Value,
    url_envs: &[String],
    name: &str,
    fill: &str,
    extra: &[&str],
    stdin: Option<&std::path::Path>,
) -> ApiResult {
    let path = ctx.inst.chambers_path();
    let files = [(path.clone(), 0o644), (ctx.inst.override_path(), 0o644)];
    let c = ctx.inst.compose_cmd();
    let env = ctx.inst.env()?;
    let forge = ctx.inst.profiles(&env).iter().any(|p| p == "forge");
    // What chambers.json holds before the change, for the job to put back.
    let before = std::fs::read_to_string(&path).unwrap_or_else(|_| "{\n  \"chambers\": []\n}\n".to_string());
    let script = create_script(&c, name, fill, extra, stdin, forge, &path, &before);
    let apply = || -> Result<(), ApiError> {
        chambers::save(&path, doc)?;
        ctx.inst.sync_override(url_envs)?;
        Ok(())
    };
    let title = if stdin.is_some() { format!("Import chamber {name}") } else { format!("Create chamber {name}") };
    let mut v = change_then_job(ctx, &files, apply, &title, &script)?;
    v["chambers"] = doc["chambers"].clone();
    Ok(v)
}

/// A shell script that unpacks the .zip on stdin into `$d` (inside the
/// retinue container, so the host never parses the archive), and commits it
/// unless it brought its own Git history.
const UNZIP_PY: &str = include_str!("unzip_chamber.py");
const MAX_UPLOAD: u64 = 256 * 1024 * 1024;

fn unzip_fill() -> String {
    format!(
        "if ! python3 -I -c {py} \"$d\"; then cd /; rm -rf -- \"$d\"; exit 1; fi\n\
         if [ -d .git ]; then echo 'It brings its own Git history: kept as it is.'; else\n\
         git init -q -b main\ngit add -A\n\
         git -c user.name=Retinue -c user.email=retinue@localhost commit -q -m \"Imported from $2\"\nfi\n\
         echo \"Imported into $d\"\n",
        py = sh_quote(UNZIP_PY),
    )
}

fn percent_decode(s: &str) -> String {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        match b[i] {
            b'%' if i + 2 < b.len() => match std::str::from_utf8(&b[i + 1..i + 3]).ok().and_then(|h| u8::from_str_radix(h, 16).ok()) {
                Some(v) => {
                    out.push(v);
                    i += 3;
                    continue;
                }
                None => out.push(b'%'),
            },
            b'+' => out.push(b' '),
            c => out.push(c),
        }
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// Where an upload waits for its job: on disk, not under /run (a tmpfs).
fn upload_dir() -> PathBuf {
    if is_root() {
        PathBuf::from("/var/tmp/retinue-bootstrapper")
    } else {
        std::env::temp_dir().join(format!("retinue-bootstrapper-{}", std::env::var("USER").unwrap_or_else(|_| "user".into())))
    }
}

/// POST /api/chambers/upload?name=…&contacts=…&file=… with the .zip as the
/// raw body: a new chamber from its contents.
fn upload_chamber(ctx: &Ctx, req: &mut Request, query: &str) -> ApiResult {
    need_checkout(ctx)?;
    let name = percent_decode(&query_param(query, "name").unwrap_or_default());
    chambers::validate_name(&name)?;
    let file = percent_decode(&query_param(query, "file").unwrap_or_default());
    let file: String = file.chars().filter(|c| !c.is_control()).take(120).collect();
    let file = if file.is_empty() { "a .zip".to_string() } else { file };
    let mut doc = chambers::load(&ctx.inst.chambers_path())?;
    if chambers::get(&doc, &name).is_some() {
        return Err(format!("there is already a chamber {name}").into());
    }
    if let Some(r) = ctx.jobs.running() {
        return Err(ApiError(409, format!("\"{}\" is still running; wait for it to finish", r["title"].as_str().unwrap_or("a step"))));
    }
    let mut entry = Map::new();
    entry.insert("name".into(), json!(name));
    let contacts = percent_decode(&query_param(query, "contacts").unwrap_or_default());
    if !contacts.trim().is_empty() {
        entry.insert("contacts".into(), json!(contacts.trim()));
    }
    chambers::upsert(&mut doc, &entry)?;
    let url_envs = chambers::url_envs(&doc);
    ctx.inst.check_override(&url_envs)?;

    // /var/tmp is everyone's: the upload goes into a directory of our own.
    let dir = upload_dir();
    util::private_dir(&dir)?;
    let zip = dir.join(format!("{name}-{}.zip", util::random_hex(4)));
    let saved = (|| -> Result<u64, ApiError> {
        let mut out = std::fs::File::create(&zip).map_err(|e| format!("{}: {e}", zip.display()))?;
        let n = std::io::copy(&mut req.as_reader().take(MAX_UPLOAD + 1), &mut out)
            .map_err(|e| format!("the upload broke off: {e}"))?;
        if n > MAX_UPLOAD {
            return Err(ApiError(413, format!("the .zip is larger than {} MiB", MAX_UPLOAD / 1024 / 1024)));
        }
        let mut head = [0u8; 4];
        let ok = std::fs::File::open(&zip).and_then(|mut f| f.read_exact(&mut head)).is_ok();
        if !ok || &head[..2] != b"PK" {
            return Err("this is not a .zip file".into());
        }
        Ok(n)
    })();
    if let Err(e) = saved {
        let _ = std::fs::remove_file(&zip);
        return Err(e);
    }
    let res = create_chamber(ctx, &doc, &url_envs, &name, &unzip_fill(), &[&file], Some(&zip));
    if res.is_err() {
        let _ = std::fs::remove_file(&zip);
    }
    res
}

fn gateways(ctx: &Ctx) -> ApiResult {
    need_docker(ctx)?;
    let env = ctx.inst.env()?;
    let groups = example(ctx)?;
    let example_keys: Vec<String> = groups.iter().flat_map(|g| g.keys.iter().map(|k| k.name.clone())).collect();
    let list = ctx.inst.gateways(&env, &example_keys).map_err(|e| ApiError(500, e))?;
    let out: Vec<Value> = list
        .into_iter()
        .map(|mut g| {
            let form: Vec<String> = strings(&g["keys"]);
            g["groups"] = json!(groups_json(&groups, &env, Some(&form)));
            // The shipped services have a setup form (src/messengers.rs).
            // "Set up" is then what the form needs, not just any variable of
            // the family (a fresh .env carries .env.example's sample number).
            if let Ok(setup) = crate::messengers::get(&env, g["service"].as_str().unwrap_or("")) {
                g["configured"] = json!(crate::messengers::is_set_up(&setup));
                g["setup"] = setup;
            }
            g
        })
        .collect();
    let domain = env.get("RETINUE_DOMAIN").unwrap_or_default();
    let dashboard = if domain.is_empty() { Value::Null } else { json!(format!("https://{domain}/gateways")) };
    Ok(json!({ "gateways": out, "dashboard": dashboard }))
}

/// Save a gateway's setup form; the change takes effect on the next Start.
fn save_gateway_setup(ctx: &Ctx, body: &Value) -> ApiResult {
    need_checkout(ctx)?;
    let service = body.get("service").and_then(Value::as_str).unwrap_or("");
    let mut env = ctx.inst.env()?;
    let notes = crate::messengers::save(&mut env, service, body)?;
    ctx.inst.save_env(&env)?;
    Ok(json!({"saved": true, "notes": notes, "setup": crate::messengers::get(&env, service)?}))
}

/// Log in to the calendar with the saved settings from a short-lived
/// caldav-gateway container, and list its calendars.
fn check_caldav(ctx: &Ctx) -> ApiResult {
    need_docker(ctx)?;
    let built = ctx.inst.containers().iter().any(|c| c["Service"] == "caldav-gateway");
    if !built {
        return Err("the calendar gateway is not built yet: Start Retinue once, then check".into());
    }
    let out = ctx
        .inst
        .compose(&["run", "--rm", "--no-deps", "-T", "--entrypoint", "python3", "caldav-gateway", "-c", crate::messengers::CALDAV_CHECK_PY])
        .map_err(|e| ApiError(502, format!("the check did not run: {e}")))?;
    Ok(crate::messengers::parse_check(&out)?)
}

fn remove_gateway(ctx: &Ctx, body: &Value) -> ApiResult {
    need_docker(ctx)?;
    let service = body.get("service").and_then(Value::as_str).unwrap_or("");
    service_name(service)?;
    if body.get("confirm").and_then(Value::as_str) != Some(service) {
        return Err("type the gateway's name to confirm".into());
    }
    let mut env = ctx.inst.env()?;
    let example_keys: Vec<String> = example(ctx)?.iter().flat_map(|g| g.keys.iter().map(|k| k.name.clone())).collect();
    let list = ctx.inst.gateways(&env, &example_keys).map_err(|e| ApiError(500, e))?;
    let g = list.iter().find(|g| g["service"] == service).ok_or("no such gateway")?;
    let chosen: Vec<&str> = body.get("volumes").and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_str).collect()).unwrap_or_default();
    let mut targets: Vec<String> = vec![];
    for v in g["volumes"].as_array().into_iter().flatten() {
        if chosen.contains(&v["name"].as_str().unwrap_or("")) {
            if v["shared"] == true {
                return Err(format!("{} is shared with another gateway and is not emptied with this one", v["name"].as_str().unwrap_or("")).into());
            }
            targets.push(v["target"].as_str().unwrap_or("").to_string());
        }
    }
    if targets.len() != chosen.len() {
        return Err("a chosen volume does not belong to this gateway".into());
    }
    let cleared: Vec<String> = strings(&g["clear"]).into_iter().filter(|k| env.get(k).is_some()).collect();
    for k in &cleared {
        env.unset(k);
    }
    // SMS brings its own server under the `sms` profile, which refuses to
    // start without the passwords just cleared: it goes with the gateway.
    let mut profile_off = false;
    if service == "sms-gateway" {
        let profiles: Vec<String> = ctx.inst.profiles(&env).into_iter().filter(|p| p != "sms").collect();
        if profiles.len() != ctx.inst.profiles(&env).len() {
            env.set("COMPOSE_PROFILES", &profiles.join(","));
            profile_off = true;
        }
    }
    let c = ctx.inst.compose_cmd();
    let mut script = format!("{c} stop {service}\n");
    if profile_off {
        script.push_str(&format!("{c} --profile sms stop sms-server sms-server-worker sms-db\n"));
    }
    if !targets.is_empty() {
        let quoted: Vec<String> = targets.iter().map(|t| sh_quote(t)).collect();
        script.push_str(&format!(
            "{c} run --rm --no-deps -T --entrypoint sh {service} -c 'for d in \"$@\"; do echo \"Emptying $d\"; find \"$d\" -mindepth 1 -delete; done' sh {}\n",
            quoted.join(" ")
        ));
    }
    script.push_str(&format!("{c} up -d --remove-orphans\n"));
    let files = [(ctx.inst.env_path(), 0o600)];
    let mut v = change_then_job(ctx, &files, || Ok(ctx.inst.save_env(&env)?), &format!("Remove {service}"), &script)?;
    v["cleared"] = json!(cleared);
    let mut notes: Vec<String> = vec![];
    if g["has_accounts"] == true {
        notes.push(format!("Its settings stay in .env: the further accounts of {service} in docker-compose.override.yml read them too."));
    }
    if g["family"] == "mail" {
        notes.push("The EMAIL_ settings stay: Retinue's own e-mail client reads them.".into());
    }
    if g["base"] != true {
        notes.push(format!("{service} is defined in docker-compose.override.yml: delete its service there too."));
    }
    if !notes.is_empty() {
        v["note"] = json!(notes.join(" "));
    }
    Ok(v)
}

#[cfg(test)]
mod tests {
    /// Runs the import step on a zip made by Python from `entries`
    /// (name, content; a content of "@link" makes a symbolic link) in a
    /// scratch directory, as the job would inside the container.
    fn import(entries: &[(&str, &str)]) -> (bool, String, std::path::PathBuf) {
        let root = std::env::temp_dir().join(format!("chamber-import-{}", crate::util::random_hex(4)));
        std::fs::create_dir_all(&root).unwrap();
        let zip = root.join("in.zip");
        let spec = serde_json::to_string(entries).unwrap();
        let make = "import json,sys,zipfile\nz=zipfile.ZipFile(sys.argv[1],'w')\n\
                    for n,c in json.loads(sys.argv[2]):\n  i=zipfile.ZipInfo(n)\n  \
                    i.external_attr=((0o120777 if c=='@link' else 0o100644)<<16)\n  z.writestr(i,c)\nz.close()\n";
        let made = std::process::Command::new("python3").args(["-c", make, &zip.to_string_lossy(), &spec]).status().unwrap();
        assert!(made.success());
        let script = format!("set -e\nd=\"$0/chamber\"\nmkdir -p \"$d\" && cd \"$d\"\n{}", super::unzip_fill());
        let out = std::process::Command::new("sh")
            .args(["-c", &script, &root.to_string_lossy(), "demo", "Demo.zip"])
            .stdin(std::fs::File::open(&zip).unwrap())
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .output()
            .unwrap();
        let text = format!("{}{}", String::from_utf8_lossy(&out.stdout), String::from_utf8_lossy(&out.stderr));
        (out.status.success(), text, root.join("chamber"))
    }

    #[test]
    fn zip_import() {
        // A zipped folder: its one folder is unwrapped, macOS junk dropped,
        // the result committed.
        let (ok, text, d) = import(&[("life/README.md", "# Life\n"), ("life/data/a.ttl", "<a> <b> <c> .\n"), ("__MACOSX/._x", "x"), ("life/.DS_Store", "x")]);
        assert!(ok, "{text}");
        assert!(text.contains("from its folder life/"), "{text}");
        assert_eq!(std::fs::read_to_string(d.join("data/a.ttl")).unwrap(), "<a> <b> <c> .\n");
        assert!(!d.join(".DS_Store").exists() && !d.join("__MACOSX").exists());
        let log = crate::util::run("git", &["-C", &d.to_string_lossy(), "log", "--format=%s"], None).unwrap();
        assert_eq!(log.trim(), "Imported from Demo.zip");
        let files = crate::util::run("git", &["-C", &d.to_string_lossy(), "ls-files"], None).unwrap();
        assert_eq!(files.lines().collect::<Vec<_>>(), ["README.md", "data/a.ttl"]);

        // Loose files at the top stay where they are; a .git is kept.
        let (ok, text, d) = import(&[("a.md", "a"), ("b/c.md", "c"), (".git/HEAD", "ref: refs/heads/main\n")]);
        assert!(ok, "{text}");
        assert!(text.contains("own Git history"), "{text}");
        assert!(d.join("a.md").exists() && d.join("b/c.md").exists());

        // Refused, and nothing left behind.
        for (bad, why) in [
            (vec![("ok.md", "x"), ("../evil", "x")], "outside the chamber"),
            (vec![("/etc/evil", "x")], "outside the chamber"),
            (vec![("link", "@link")], "symbolic link"),
            (vec![("__MACOSX/x", "x")], "no files"),
        ] {
            let (ok, text, d) = import(&bad);
            assert!(!ok && text.contains(why), "{why}: {text}");
            assert!(!d.exists(), "{why}: the directory stayed");
        }
    }

    /// Runs the job that makes a chamber, with a stand-in for `docker
    /// compose` that runs the container's script here (the chambers tree
    /// under the scratch directory `root`). Returns whether it succeeded and
    /// its output.
    #[cfg(unix)]
    fn create(root: &std::path::Path, fill: &str, with_zip: bool) -> (bool, String) {
        use std::os::unix::fs::PermissionsExt;
        std::fs::create_dir_all(root.join("chambers")).unwrap();
        let compose = root.join("fake-compose");
        std::fs::write(
            &compose,
            "#!/bin/sh\ncase \"$1\" in\n  run) shift 8; s=$(printf '%s' \"$1\" | sed \"s#/workspace/chambers#$FAKE_ROOT/chambers#g\"); shift; exec sh -c \"$s\" \"$@\" ;;\n  *) exit 0 ;;\nesac\n",
        )
        .unwrap();
        std::fs::set_permissions(&compose, std::fs::Permissions::from_mode(0o755)).unwrap();
        let manifest = root.join("chambers.json");
        std::fs::write(&manifest, "AFTER\n").unwrap();
        let zip = root.join("in.zip");
        if with_zip {
            std::fs::write(&zip, "PK").unwrap();
        }
        let script = super::create_script(
            &compose.to_string_lossy(),
            "demo",
            fill,
            &[],
            with_zip.then_some(zip.as_path()),
            false,
            &manifest,
            "{\"chambers\": [{\"name\": \"it's old\"}]}\n",
        );
        let out = std::process::Command::new("sh")
            .args(["-c", &format!("set -e\n{script}")])
            .env("FAKE_ROOT", root)
            .stdin(std::process::Stdio::null())
            .output()
            .unwrap();
        assert!(!zip.exists(), "the upload is removed when the job ends");
        (out.status.success(), format!("{}{}", String::from_utf8_lossy(&out.stdout), String::from_utf8_lossy(&out.stderr)))
    }

    #[cfg(unix)]
    #[test]
    fn a_chamber_that_cannot_be_made_leaves_no_entry() {
        let scratch = || std::env::temp_dir().join(format!("chamber-create-{}", crate::util::random_hex(4)));
        let manifest = |root: &std::path::Path| std::fs::read_to_string(root.join("chambers.json")).unwrap();

        // Made: the manifest keeps the new entry, Retinue is told.
        let root = scratch();
        let (ok, text) = create(&root, "echo hello > README.md\n", true);
        assert!(ok, "{text}");
        assert_eq!(manifest(&root), "AFTER\n");
        assert!(root.join("chambers/demo/README.md").exists());
        assert!(text.contains("Retinue is stopped"), "{text}");
        let _ = std::fs::remove_dir_all(&root);

        // Not made: the manifest is what it was before, and nothing of the
        // directory is left, so the name can be tried again.
        for with_zip in [true, false] {
            let root = scratch();
            let (ok, text) = create(&root, "echo half > README.md\nfalse\n", with_zip);
            assert!(!ok && text.contains("Not created"), "{text}");
            assert_eq!(manifest(&root), "{\"chambers\": [{\"name\": \"it's old\"}]}\n");
            assert!(!root.join("chambers/demo").exists(), "a half-made directory stayed");
            assert!(!text.contains("Retinue is stopped"), "{text}");
            let _ = std::fs::remove_dir_all(&root);
        }

        // A directory that was there already is not this job's to remove.
        let root = scratch();
        std::fs::create_dir_all(root.join("chambers/demo")).unwrap();
        std::fs::write(root.join("chambers/demo/keep.md"), "x").unwrap();
        let (ok, text) = create(&root, "echo hello > README.md\n", false);
        assert!(!ok && text.contains("exists already"), "{text}");
        assert_eq!(manifest(&root), "{\"chambers\": [{\"name\": \"it's old\"}]}\n");
        assert!(root.join("chambers/demo/keep.md").exists());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn body_limits() {
        assert!(!super::too_large("/api/settings", None));
        assert!(!super::too_large("/api/settings", Some(super::MAX_BODY as usize)));
        assert!(super::too_large("/api/settings", Some(super::MAX_BODY as usize + 1)));
        // Without a token too, and on any path: the check comes first.
        assert!(super::too_large("/", Some(usize::MAX)));
        assert!(!super::too_large("/api/chambers/upload", Some(super::MAX_UPLOAD as usize)));
        assert!(super::too_large("/api/chambers/upload", Some(super::MAX_UPLOAD as usize + 1)));
    }

    #[test]
    fn query_values() {
        assert_eq!(super::percent_decode("Meine%20Daten%C3%A4+x.zip"), "Meine Datenä x.zip");
        assert_eq!(super::percent_decode("50%"), "50%");
        assert_eq!(super::percent_decode("%zz"), "%zz");
    }

    fn ctr(service: &str, state: &str, health: &str, exit: i64, job: bool) -> Value {
        json!({"service": service, "state": state, "health": health, "exit_code": exit, "job": job})
    }

    #[test]
    fn stack_verdict() {
        let svc = vec![
            ("retinue".to_string(), false),
            ("traefik".to_string(), false),
            ("stt".to_string(), false),
            ("forgejo-init".to_string(), true),
        ];
        let up = |h: &str| ctr("traefik", "running", h, 0, false);
        let all = [ctr("retinue", "running", "", 0, false), up("healthy"), ctr("stt", "running", "", 0, false), ctr("forgejo-init", "exited", "", 0, true)];
        let v = stack_summary(&svc, &all);
        assert_eq!((v["state"].clone(), v["attention"].clone(), v["waiting"].clone()), (json!("running"), json!([]), json!([])));
        // A failed job or a sick side service does not stop "running".
        let side = [ctr("retinue", "running", "", 0, false), up("healthy"), ctr("stt", "restarting", "", 1, false), ctr("forgejo-init", "exited", "", 1, true)];
        let v = stack_summary(&svc, &side);
        assert_eq!((v["state"].clone(), v["attention"].clone()), (json!("running"), json!(["stt", "forgejo-init"])));
        // The core decides.
        let starting = [ctr("retinue", "running", "", 0, false), up("starting")];
        let v = stack_summary(&svc, &starting);
        assert_eq!((v["state"].clone(), v["waiting"].clone()), (json!("starting"), json!(["traefik", "stt", "forgejo-init"])));
        let sick = [ctr("retinue", "running", "", 0, false), up("unhealthy")];
        assert_eq!(stack_summary(&svc, &sick)["state"], "problem");
        let no_edge = vec![("retinue".to_string(), false)];
        assert_eq!(stack_summary(&no_edge, &[ctr("retinue", "running", "", 0, false)])["state"], "running");
        assert_eq!(stack_summary(&svc, &[ctr("retinue", "exited", "", 137, false)])["state"], "stopped");
    }

    use super::*;

    #[test]
    fn hosts() {
        for ok in ["localhost", "localhost:8787", "127.0.0.1:8787", "[::1]:8787"] {
            assert!(loopback_host(ok), "{ok}");
        }
        for bad in ["evil.example", "localhost.evil.example:8787", "127.0.0.1.nip.io", ""] {
            assert!(!loopback_host(bad), "{bad}");
        }
    }

    #[test]
    fn users() {
        let env = EnvFile::parse("TRAEFIK_BASIC_AUTH_USERS='a:$apr1$x$y,b:$apr1$z$w'\n");
        let u = auth_users(&env);
        assert_eq!(u, vec![("a".into(), "$apr1$x$y".into()), ("b".into(), "$apr1$z$w".into())]);
    }
}
