//! What the bootstrapper knows about the instance it manages: the checkout,
//! its files, Docker, the Compose project and the scripts for the long steps.

use crate::envfile::EnvFile;
use crate::util::{has_command, run, sh_quote};
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};

pub const OVERRIDE_MARK: &str = "# Written by retinue-bootstrapper";

pub struct Instance {
    pub dir: PathBuf,
    pub repo: String,
}

impl Instance {
    pub fn env_path(&self) -> PathBuf {
        self.dir.join(".env")
    }
    pub fn example_path(&self) -> PathBuf {
        self.dir.join(".env.example")
    }
    pub fn chambers_path(&self) -> PathBuf {
        self.dir.join("chambers.json")
    }
    pub fn override_path(&self) -> PathBuf {
        self.dir.join("docker-compose.override.yml")
    }

    /// The framework checkout is there.
    pub fn checked_out(&self) -> bool {
        self.dir.join("docker-compose.yml").is_file()
    }

    pub fn env(&self) -> Result<EnvFile, String> {
        EnvFile::load(&self.env_path()).map_err(|e| format!("{}: {e}", self.env_path().display()))
    }

    pub fn save_env(&self, env: &EnvFile) -> Result<(), String> {
        env.save(&self.env_path()).map_err(|e| format!("{}: {e}", self.env_path().display()))
    }

    /// The compose profiles the instance runs with.
    pub fn profiles(&self, env: &EnvFile) -> Vec<String> {
        env.get("COMPOSE_PROFILES")
            .unwrap_or_default()
            .split(',')
            .map(|p| p.trim().to_string())
            .filter(|p| !p.is_empty())
            .collect()
    }

    /// Run `docker compose` in the checkout and return its output.
    pub fn compose(&self, args: &[&str]) -> Result<String, String> {
        let mut all = vec!["compose"];
        all.extend_from_slice(args);
        run("docker", &all, Some(&self.dir))
    }

    /// The resolved Compose configuration (base, override, .env applied).
    pub fn config(&self) -> Result<Value, String> {
        let out = self.compose(&["config", "--format", "json"])?;
        serde_json::from_str(&out).map_err(|e| format!("docker compose config: {e}"))
    }

    /// The project's containers, as `docker compose ps` reports them.
    pub fn containers(&self) -> Vec<Value> {
        let Ok(out) = self.compose(&["ps", "--all", "--format", "json"]) else { return vec![] };
        let t = out.trim();
        // Older Compose prints one JSON array, newer one object per line.
        if t.starts_with('[') {
            return serde_json::from_str::<Vec<Value>>(t).unwrap_or_default();
        }
        t.lines().filter_map(|l| serde_json::from_str::<Value>(l).ok()).collect()
    }

    /// The checkout's branch, commit and whether it has local changes.
    pub fn git_state(&self) -> Value {
        if !self.dir.join(".git").exists() {
            return Value::Null;
        }
        let g = |args: &[&str]| -> String {
            let mut all = vec!["-C", self.dir.to_str().unwrap_or(".")];
            all.extend_from_slice(args);
            run("git", &all, None).map(|s| s.trim().to_string()).unwrap_or_default()
        };
        json!({
            "branch": g(&["rev-parse", "--abbrev-ref", "HEAD"]),
            "commit": g(&["rev-parse", "--short", "HEAD"]),
            "subject": g(&["log", "-1", "--format=%s"]),
            "date": g(&["log", "-1", "--format=%cs"]),
            "changes": g(&["status", "--porcelain", "--untracked-files=no"]).lines().count(),
        })
    }

    /// Files Compose needs before the first start: a chambers manifest of
    /// the instance's own, and an override that mounts it (the base compose
    /// mounts the example manifest). An override that exists is left alone.
    pub fn ensure_files(&self) -> Result<Vec<String>, String> {
        let mut notes = vec![];
        let chambers = self.chambers_path();
        if !chambers.exists() {
            crate::chambers::save(&chambers, &json!({ "chambers": [] }))?;
            notes.push("created chambers.json (no chambers yet)".to_string());
        }
        let ov = self.override_path();
        if !ov.exists() {
            let text = format!(
                "{OVERRIDE_MARK}: mounts this instance's chambers.json over the\n\
                 # example manifest. Add your own changes below; the bootstrapper only\n\
                 # writes this file when there is none.\n\
                 services:\n  retinue:\n    volumes:\n      - ./chambers.json:/workspace/chambers.json:ro\n"
            );
            crate::util::write_atomic(&ov, &text, 0o644).map_err(|e| format!("{}: {e}", ov.display()))?;
            notes.push("created docker-compose.override.yml".to_string());
        }
        if !self.env_path().exists() {
            self.save_env(&EnvFile::parse("# Settings of this Retinue instance (see .env.example).\n"))?;
            notes.push("created .env".to_string());
        }
        Ok(notes)
    }

    /// Whether the override mounts chambers.json (a text check: the file is
    /// the operator's, and only its effect matters here).
    pub fn override_mounts_chambers(&self) -> Option<bool> {
        let text = fs::read_to_string(self.override_path()).ok()?;
        Some(text.lines().any(|l| !l.trim_start().starts_with('#') && l.contains("chambers.json")))
    }

    /// The host's addresses, public ones first, for suggesting a nip.io name.
    pub fn addresses(&self) -> Vec<String> {
        let out = run("hostname", &["-I"], None).unwrap_or_default();
        let mut v4: Vec<String> = out
            .split_whitespace()
            .filter(|a| a.parse::<std::net::Ipv4Addr>().is_ok())
            .map(String::from)
            .collect();
        v4.sort_by_key(|a| {
            let ip: std::net::Ipv4Addr = a.parse().unwrap();
            let o = ip.octets();
            // Private, loopback, link-local and carrier-grade NAT sort last.
            ip.is_private() || ip.is_loopback() || ip.is_link_local() || (o[0] == 100 && (64..128).contains(&o[1]))
        });
        v4
    }

    /// The gateways: services named `<something>-gateway`, with the
    /// variables and volumes each one owns.
    pub fn gateways(&self, env: &EnvFile) -> Result<Vec<Value>, String> {
        let cfg = self.config()?;
        let services = cfg.get("services").and_then(Value::as_object).ok_or("no services in the configuration")?;
        let env_of = |svc: &Value| -> Vec<String> {
            match svc.get("environment") {
                Some(Value::Object(m)) => m.keys().cloned().collect(),
                Some(Value::Array(a)) => a
                    .iter()
                    .filter_map(Value::as_str)
                    .map(|s| s.split('=').next().unwrap_or(s).to_string())
                    .collect(),
                _ => vec![],
            }
        };
        let names: Vec<&String> = services.keys().filter(|n| n.ends_with("-gateway") || n.contains("-gateway-")).collect();
        let mut out = vec![];
        for name in &names {
            let svc = &services[name.as_str()];
            let own = env_of(svc);
            // A variable another gateway (or any service but retinue) also
            // reads is shared: it is never cleared with this one.
            let shared: Vec<String> = services
                .iter()
                .filter(|(n, _)| n != name && n.as_str() != "retinue")
                .flat_map(|(_, s)| env_of(s))
                .collect();
            let mut keys: Vec<String> = own.into_iter().filter(|k| !shared.contains(k)).collect();
            keys.sort();
            let prefix = name.split("-gateway").next().unwrap_or("").to_uppercase().replace('-', "_");
            let base = !name.contains("-gateway-");
            let volumes: Vec<Value> = svc
                .get("volumes")
                .and_then(Value::as_array)
                .map(|vs| {
                    vs.iter()
                        .filter(|v| v.get("type").and_then(Value::as_str) == Some("volume"))
                        .filter_map(|v| {
                            Some(json!({
                                "name": v.get("source")?.as_str()?,
                                "target": v.get("target")?.as_str()?,
                            }))
                        })
                        .collect()
                })
                .unwrap_or_default();
            let configured = keys.iter().any(|k| env.get(k).is_some_and(|v| !v.is_empty()));
            let profiles = svc.get("profiles").cloned().unwrap_or(json!([]));
            out.push(json!({
                "service": name,
                "prefix": prefix,
                "base": base,
                "keys": keys,
                "volumes": volumes,
                "configured": configured,
                "profiles": profiles,
            }));
        }
        Ok(out)
    }

    pub fn compose_cmd(&self) -> String {
        format!("cd {} && docker compose", sh_quote(&self.dir.to_string_lossy()))
    }

    /// The first-run script: packages, Docker, the checkout.
    pub fn install_script(&self) -> String {
        let dir = sh_quote(&self.dir.to_string_lossy());
        let repo = sh_quote(&self.repo);
        format!(
            r#"need() {{ command -v "$1" >/dev/null 2>&1; }}
if need apt-get; then PM=apt; elif need dnf; then PM=dnf; elif need yum; then PM=yum;
elif need apk; then PM=apk; elif need zypper; then PM=zypper; elif need pacman; then PM=pacman; else PM=; fi
pkgs() {{
  case "$PM" in
    apt) apt-get update -q && apt-get install -y -q "$@" ;;
    dnf) dnf install -y "$@" ;;
    yum) yum install -y "$@" ;;
    apk) apk add --no-cache "$@" ;;
    zypper) zypper --non-interactive install "$@" ;;
    pacman) pacman -Sy --noconfirm "$@" ;;
    *) echo "No package manager found: install $* by hand." >&2; return 1 ;;
  esac
}}
echo "== Packages"
need git || pkgs git
need curl || pkgs curl
echo "== Docker"
if need docker && docker compose version >/dev/null 2>&1; then
  echo "Docker and Compose are already installed."
elif [ "$PM" = apk ]; then
  pkgs docker docker-cli-compose
  rc-update add docker default || true
  service docker start || true
elif [ "$PM" = pacman ]; then
  pkgs docker docker-compose
else
  # Docker's own installer (https://get.docker.com) knows the distributions
  # and adds the Compose plugin.
  curl -fsSL https://get.docker.com -o /tmp/get-docker.sh
  sh /tmp/get-docker.sh
  rm -f /tmp/get-docker.sh
fi
if need systemctl; then systemctl enable --now docker || true; fi
docker compose version
echo "== Retinue"
if [ -f {dir}/docker-compose.yml ]; then
  echo "Retinue is already at {dir}."
elif [ -e {dir} ] && [ -n "$(ls -A {dir} 2>/dev/null)" ]; then
  echo "{dir} exists and is not a Retinue checkout; choose another directory." >&2
  exit 1
else
  mkdir -p "$(dirname {dir})"
  git clone {repo} {dir}
fi
echo "Done. Next: the essential settings, then Start."
"#
        )
    }
}
