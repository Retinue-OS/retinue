//! What the bootstrapper knows about the instance it manages: the checkout,
//! its files, Docker, the Compose project and the scripts for the long steps.

use crate::envfile::EnvFile;
use crate::util::{run, sh_quote};
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;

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
    /// the instance's own, an override that mounts it (the base compose
    /// mounts the example manifest), and `.env`. An override of the
    /// operator's own is left alone.
    pub fn ensure_files(&self) -> Result<Vec<String>, String> {
        let mut notes = vec![];
        let chambers = self.chambers_path();
        if !chambers.exists() {
            crate::chambers::save(&chambers, &json!({ "chambers": [] }))?;
            notes.push("created chambers.json (no chambers yet)".to_string());
        }
        let url_envs = crate::chambers::url_envs(&crate::chambers::load(&chambers)?);
        if self.sync_override(&url_envs)? {
            notes.push("wrote docker-compose.override.yml".to_string());
        }
        if !self.env_path().exists() {
            self.save_env(&EnvFile::parse("# Settings of this Retinue instance (see .env.example).
"))?;
            notes.push("created .env".to_string());
        }
        Ok(notes)
    }

    /// The override the bootstrapper writes: it mounts chambers.json and
    /// passes the variables the manifest names in `url_env` into `retinue`,
    /// whose environment is an allowlist.
    pub fn override_text(url_envs: &[String]) -> String {
        // Each line ends in `\n\`, so the source indentation stays out of the
        // YAML: `services:` must start in column one.
        let mut text = format!(
            "{OVERRIDE_MARK}, which rewrites it while this first line\n\
             # stays. To make changes of your own, delete this line: from then on the\n\
             # bootstrapper leaves the file alone and tells you what to add.\n\
             #\n\
             # It mounts this instance's chambers.json over the example manifest and\n\
             # passes the variables chambers.json names in url_env into retinue.\n\
             services:\n\
             \x20 retinue:\n\
             \x20   volumes:\n\
             \x20     - ./chambers.json:/workspace/chambers.json:ro\n"
        );
        if !url_envs.is_empty() {
            text.push_str("    environment:\n");
            for k in url_envs {
                text.push_str(&format!("      - {k}\n"));
            }
        }
        text
    }

    /// Whether the override is the bootstrapper's (or there is none yet).
    fn override_is_ours(&self) -> bool {
        match fs::read_to_string(self.override_path()) {
            Ok(text) => text.starts_with(OVERRIDE_MARK),
            Err(_) => !self.override_path().exists(),
        }
    }

    /// Refuse url_env variables an override of the operator's own does not
    /// pass through: the entrypoint would find no URL and stop.
    pub fn check_override(&self, url_envs: &[String]) -> Result<(), String> {
        if self.override_is_ours() {
            return Ok(());
        }
        let text = fs::read_to_string(self.override_path()).unwrap_or_default();
        let missing: Vec<&String> = url_envs.iter().filter(|k| !text.contains(k.as_str())).collect();
        if missing.is_empty() {
            return Ok(());
        }
        let names: Vec<&str> = missing.iter().map(|k| k.as_str()).collect();
        Err(format!(
            "Retinue only sees the variables its environment names. Add {} under services › retinue › environment in docker-compose.override.yml (as `- {}`), then save this chamber again.",
            names.join(", "),
            names[0]
        ))
    }

    /// Write the bootstrapper's override when it is ours and differs.
    /// Returns whether it wrote the file.
    pub fn sync_override(&self, url_envs: &[String]) -> Result<bool, String> {
        if !self.override_is_ours() {
            return self.check_override(url_envs).map(|_| false);
        }
        let ov = self.override_path();
        let text = Self::override_text(url_envs);
        if fs::read_to_string(&ov).ok().as_deref() == Some(text.as_str()) {
            return Ok(false);
        }
        crate::util::write_atomic(&ov, &text, 0o644).map_err(|e| format!("{}: {e}", ov.display()))?;
        Ok(true)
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

    /// The gateways: services named `<family>-gateway` (shipped) or
    /// `<family>-gateway-<account>` (a further account in the override),
    /// with the settings and volumes that belong to each.
    ///
    /// Settings belong by name, not by the resolved environment: the
    /// gateways that load `env_file: .env` see every variable there. A
    /// family's variables start with its prefix (`SIGNAL_`, and for mail
    /// `MAIL_` plus the `EMAIL_` account settings); a further account's end
    /// in `_<ACCOUNT>`. `example_keys` are the names `.env.example` lists.
    pub fn gateways(&self, env: &EnvFile, example_keys: &[String]) -> Result<Vec<Value>, String> {
        let cfg = self.config()?;
        let services = cfg.get("services").and_then(Value::as_object).ok_or("no services in the configuration")?;
        let names: Vec<&String> = services.keys().filter(|n| gateway_parts(n).is_some()).collect();
        let mut candidates: Vec<String> = env.keys();
        candidates.extend(example_keys.iter().cloned());
        candidates.sort();
        candidates.dedup();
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
        let volumes_of = |svc: &Value| -> Vec<(String, String)> {
            svc.get("volumes")
                .and_then(Value::as_array)
                .map(|vs| {
                    vs.iter()
                        .filter(|v| v.get("type").and_then(Value::as_str) == Some("volume"))
                        .filter_map(|v| Some((v.get("source")?.as_str()?.to_string(), v.get("target")?.as_str()?.to_string())))
                        .collect()
                })
                .unwrap_or_default()
        };
        // Which volumes exist: a gateway that was never started has none,
        // and then nothing of it is left to remove. The Docker name is the
        // top-level entry's `name` (the project's prefix applied).
        let existing: Vec<String> = run("docker", &["volume", "ls", "--format", "{{.Name}}"], None)
            .map(|o| o.lines().map(str::to_string).collect())
            .unwrap_or_default();
        let exists = |source: &str| -> bool {
            let full = cfg.pointer(&format!("/volumes/{source}/name")).and_then(Value::as_str).unwrap_or(source);
            existing.iter().any(|e| e == full)
        };
        let mut out = vec![];
        for name in &names {
            let (family, account) = gateway_parts(name).unwrap();
            let svc = &services[name.as_str()];
            let upper = family.to_uppercase().replace('-', "_");
            let form_prefixes: Vec<String> = if family == "mail" {
                vec!["MAIL_".into(), "EMAIL_".into()]
            } else {
                vec![format!("{upper}_")]
            };
            // Mail's EMAIL_ settings stay: Retinue's own e-mail client reads them.
            let clear_prefix = format!("{upper}_");
            let siblings: Vec<String> = names
                .iter()
                .filter(|n| **n != *name)
                .filter_map(|n| gateway_parts(n))
                .filter(|(f, _)| *f == family)
                .filter_map(|(_, a)| a.map(|a| format!("_{}", a.to_uppercase().replace('-', "_"))))
                .collect();
            let suffix = account.map(|a| format!("_{}", a.to_uppercase().replace('-', "_")));
            let mine = |k: &String| -> bool {
                form_prefixes.iter().any(|p| k.starts_with(p.as_str()))
                    && match &suffix {
                        Some(sfx) => k.ends_with(sfx.as_str()),
                        None => !siblings.iter().any(|sfx| k.ends_with(sfx.as_str())),
                    }
            };
            let mut keys: Vec<String> = candidates.iter().filter(|k| mine(k)).cloned().collect();
            keys.sort();
            // What removal clears: the variables with this gateway's prefix,
            // unless a service of the same family that is not a gateway (the
            // SMS server and its database) reads them. A shipped gateway with
            // further accounts in the override shares its unsuffixed
            // variables with them (`extends`), so then nothing is cleared.
            let family_reads: Vec<String> = services
                .iter()
                .filter(|(n, _)| n.starts_with(&format!("{family}-")) && gateway_parts(n).is_none())
                .flat_map(|(_, s)| env_of(s))
                .collect();
            let clear: Vec<String> = if suffix.is_none() && !siblings.is_empty() {
                vec![]
            } else {
                env.keys()
                    .into_iter()
                    .filter(|k| k.starts_with(&clear_prefix))
                    .filter(|k| suffix.as_ref().is_none_or(|sfx| k.ends_with(sfx.as_str())))
                    .filter(|k| !family_reads.contains(k))
                    .collect()
            };
            // A volume another gateway also mounts (the mail ledger, shared by
            // every mail account) is never emptied with this one.
            let volumes: Vec<Value> = volumes_of(svc)
                .into_iter()
                .map(|(source, target)| {
                    let shared = names.iter().any(|n| *n != *name && volumes_of(&services[n.as_str()]).iter().any(|(s, _)| *s == source));
                    json!({ "name": source, "target": target, "shared": shared, "exists": exists(&source) })
                })
                .collect();
            let configured = keys.iter().any(|k| env.get(k).is_some_and(|v| !v.is_empty()));
            let profiles = svc.get("profiles").cloned().unwrap_or(json!([]));
            out.push(json!({
                "service": name,
                "family": family,
                "base": account.is_none(),
                "keys": keys,
                "clear": clear,
                "has_accounts": suffix.is_none() && !siblings.is_empty(),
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
need openssl || pkgs openssl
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
  GD=$(mktemp)
  curl -fsSL https://get.docker.com -o "$GD"
  sh "$GD"
  rm -f "$GD"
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

/// `signal-gateway` → ("signal", None); `mail-gateway-ari` → ("mail",
/// Some("ari")); anything else → None.
pub fn gateway_parts(service: &str) -> Option<(&str, Option<&str>)> {
    if let Some(family) = service.strip_suffix("-gateway") {
        return (!family.is_empty() && family != "web").then_some((family, None));
    }
    let (family, account) = service.split_once("-gateway-")?;
    (!family.is_empty() && !account.is_empty()).then_some((family, Some(account)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gateway_names() {
        assert_eq!(gateway_parts("signal-gateway"), Some(("signal", None)));
        assert_eq!(gateway_parts("mail-gateway-ari"), Some(("mail", Some("ari"))));
        assert_eq!(gateway_parts("web-gateway"), None);
        assert_eq!(gateway_parts("retinue"), None);
        assert_eq!(gateway_parts("-gateway"), None);
    }

    #[test]
    fn override_is_valid_yaml_layout() {
        let text = Instance::override_text(&["GIT_TOKEN_X".to_string()]);
        let lines: Vec<&str> = text.lines().collect();
        assert!(lines[0].starts_with(OVERRIDE_MARK));
        // Comments and the top-level key start in column one.
        let top = lines.iter().position(|l| *l == "services:").expect("services: in column one");
        for l in &lines[1..top] {
            assert!(l.starts_with('#'), "{l:?}");
        }
        assert!(text.ends_with(
            "services:\n  retinue:\n    volumes:\n      - ./chambers.json:/workspace/chambers.json:ro\n    environment:\n      - GIT_TOKEN_X\n"
        ));
    }
}
