//! retinue-bootstrapper: installs a Retinue instance and edits its
//! configuration through a web page it serves while it runs.
//!
//! It has no configuration of its own. Everything it changes belongs to the
//! instance (`.env`, `chambers.json`, the Compose project); the instance is
//! found by `--dir`. Replacing this binary with a newer one loses nothing.
//! It reaches the network only for an action the user starts (installing,
//! updating).

mod apr1;
mod chambers;
mod envfile;
mod instance;
mod jobs;
mod server;
mod util;

use std::path::PathBuf;

pub const VERSION: &str = env!("CARGO_PKG_VERSION");
pub const COMMIT: Option<&str> = option_env!("BOOTSTRAPPER_COMMIT");
/// Hands the page's token to the process that replaces this one after a
/// self-update, so the open page keeps working.
pub const TOKEN_ENV: &str = "RETINUE_BOOTSTRAPPER_TOKEN";

const DEFAULT_DIR: &str = "/opt/retinue";
const DEFAULT_REPO: &str = "https://github.com/Retinue-OS/retinue.git";
const DEFAULT_RELEASE: &str = "https://github.com/Retinue-OS/retinue/releases/download/bootstrapper";
const DEFAULT_PORT: u16 = 8787;

const USAGE: &str = "\
retinue-bootstrapper: install and configure a Retinue instance.

Usage: retinue-bootstrapper [options]

  --dir DIR          the instance's directory (default /opt/retinue)
  --socket PATH      listen on a Unix socket (root-only), for an SSH forward:
                       ssh -t -L 8787:/run/retinue-bootstrapper.sock HOST ...
  --listen ADDR      listen on a TCP address instead (default 127.0.0.1:8787
                     when no --socket is given)
  --port N           the local port in the printed link (default: the
                     --listen port, else 8787)
  --repo URL         where Install clones Retinue from
  --release-url URL  where Update bootstrapper downloads from
  --version          print the version and exit
  --help             this text
";

struct Options {
    dir: PathBuf,
    socket: Option<PathBuf>,
    listen: Option<String>,
    port: Option<u16>,
    repo: String,
    release_url: String,
}

fn parse_args() -> Result<Options, String> {
    let mut o = Options {
        dir: PathBuf::from(DEFAULT_DIR),
        socket: None,
        listen: None,
        port: None,
        repo: DEFAULT_REPO.into(),
        release_url: DEFAULT_RELEASE.into(),
    };
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        let (name, inline) = match arg.split_once('=') {
            Some((n, v)) if n.starts_with("--") => (n.to_string(), Some(v.to_string())),
            _ => (arg.clone(), None),
        };
        let mut value = |n: &str| -> Result<String, String> {
            inline.clone().or_else(|| args.next()).ok_or(format!("{n} needs a value"))
        };
        match name.as_str() {
            "--help" | "-h" => {
                print!("{USAGE}");
                std::process::exit(0);
            }
            "--version" | "-V" => {
                match COMMIT {
                    Some(c) => println!("retinue-bootstrapper {VERSION} ({c})"),
                    None => println!("retinue-bootstrapper {VERSION}"),
                }
                std::process::exit(0);
            }
            "--dir" => o.dir = PathBuf::from(value("--dir")?),
            "--socket" => o.socket = Some(PathBuf::from(value("--socket")?)),
            "--listen" => o.listen = Some(value("--listen")?),
            "--port" => o.port = Some(value("--port")?.parse().map_err(|_| "--port needs a number".to_string())?),
            "--repo" => o.repo = value("--repo")?,
            "--release-url" => o.release_url = value("--release-url")?,
            other => return Err(format!("unknown option {other} (see --help)")),
        }
    }
    if o.socket.is_some() && o.listen.is_some() {
        return Err("--socket and --listen exclude each other".into());
    }
    if !o.dir.is_absolute() {
        o.dir = std::env::current_dir().map_err(|e| e.to_string())?.join(&o.dir);
    }
    Ok(o)
}

#[cfg(unix)]
fn bind_socket(path: &std::path::Path) -> Result<tiny_http::Server, String> {
    use std::os::unix::fs::{FileTypeExt, PermissionsExt};
    // A socket left behind by an earlier run (killed, or replaced by a
    // self-update) would make the bind fail; anything else at that path is
    // not ours to remove.
    if let Ok(meta) = std::fs::symlink_metadata(path) {
        if meta.file_type().is_socket() {
            let _ = std::fs::remove_file(path);
        } else {
            return Err(format!("{} exists and is not a socket", path.display()));
        }
    }
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
    }
    let server = tiny_http::Server::http_unix(path).map_err(|e| format!("{}: {e}", path.display()))?;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600)).map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(server)
}

#[cfg(not(unix))]
fn bind_socket(_path: &std::path::Path) -> Result<tiny_http::Server, String> {
    Err("Unix sockets need a Unix system".into())
}

fn main() {
    let opts = match parse_args() {
        Ok(o) => o,
        Err(e) => {
            eprintln!("retinue-bootstrapper: {e}");
            std::process::exit(2);
        }
    };
    let token = std::env::var(TOKEN_ENV).ok().filter(|t| t.len() >= 32).unwrap_or_else(|| util::random_hex(24));

    let (server, port) = match &opts.socket {
        Some(path) => (bind_socket(path), opts.port.unwrap_or(DEFAULT_PORT)),
        None => {
            let addr = opts.listen.clone().unwrap_or_else(|| format!("127.0.0.1:{DEFAULT_PORT}"));
            let port = addr.rsplit(':').next().and_then(|p| p.parse().ok()).unwrap_or(DEFAULT_PORT);
            (tiny_http::Server::http(addr.as_str()).map_err(|e| format!("{addr}: {e}")), opts.port.unwrap_or(port))
        }
    };
    let server = match server {
        Ok(s) => s,
        Err(e) => {
            eprintln!("retinue-bootstrapper: cannot listen: {e}");
            std::process::exit(1);
        }
    };
    let jobs = match jobs::Jobs::new() {
        Ok(j) => j,
        Err(e) => {
            eprintln!("retinue-bootstrapper: {e}");
            std::process::exit(1);
        }
    };
    let ctx = server::Ctx {
        inst: instance::Instance { dir: opts.dir.clone(), repo: opts.repo.clone() },
        jobs,
        token: token.clone(),
        release_url: opts.release_url.clone(),
    };

    let link = format!("http://localhost:{port}/#t={token}");
    println!("Retinue bootstrapper {VERSION}, for the instance in {}", opts.dir.display());
    println!();
    println!("Open this link in your browser:");
    println!();
    println!("    {link}");
    println!();
    println!("Keep this terminal open: closing it (or Ctrl-C) stops the bootstrapper.");
    println!("Steps it starts (installing, building, updating) carry on without it.");
    if opts.socket.is_none() && (std::env::var_os("DISPLAY").is_some() || std::env::var_os("WAYLAND_DISPLAY").is_some()) {
        let _ = std::process::Command::new("xdg-open")
            .arg(&link)
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .spawn();
    }

    let mut exec_into: Option<PathBuf> = None;
    for mut req in server.incoming_requests() {
        let (resp, after) = server::handle(&ctx, &mut req);
        let _ = req.respond(resp);
        if let server::After::Exec(exe) = after {
            exec_into = Some(exe);
            break;
        }
    }
    drop(server);
    if let Some(exe) = exec_into {
        println!("Updated: starting the new bootstrapper.");
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            let err = std::process::Command::new(&exe).args(std::env::args_os().skip(1)).env(TOKEN_ENV, &token).exec();
            eprintln!("retinue-bootstrapper: could not start {}: {err}", exe.display());
            std::process::exit(1);
        }
    }
}
