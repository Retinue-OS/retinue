//! Long steps (installing Docker, building images, updates) run detached
//! from the bootstrapper, so a dropped SSH connection does not cut them off.
//! Each job is a shell script with a log; reconnecting shows them again.
//! Only one job runs at a time: two Compose runs on one project interfere.

use serde_json::{json, Value};
use std::fs;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

const KEEP: usize = 30;
const LOG_CHUNK: u64 = 256 * 1024;

pub struct Jobs {
    dir: PathBuf,
}

fn is_root() -> bool {
    crate::util::run("id", &["-u"], None).map(|s| s.trim() == "0").unwrap_or(false)
}

impl Jobs {
    /// The job directory: under /run for root (gone after a reboot, like the
    /// jobs themselves), else under the user's runtime directory.
    pub fn new() -> Result<Jobs, String> {
        let dir = if is_root() {
            PathBuf::from("/run/retinue-bootstrapper/jobs")
        } else if let Some(rt) = std::env::var_os("XDG_RUNTIME_DIR") {
            PathBuf::from(rt).join("retinue-bootstrapper/jobs")
        } else {
            let user = std::env::var("USER").unwrap_or_else(|_| "user".into());
            std::env::temp_dir().join(format!("retinue-bootstrapper-{user}/jobs"))
        };
        fs::create_dir_all(&dir).map_err(|e| format!("{}: {e}", dir.display()))?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            if let Some(parent) = dir.parent() {
                let _ = fs::set_permissions(parent, fs::Permissions::from_mode(0o700));
            }
            let _ = fs::set_permissions(&dir, fs::Permissions::from_mode(0o700));
        }
        Ok(Jobs { dir })
    }

    fn path(&self, id: &str, ext: &str) -> PathBuf {
        self.dir.join(format!("{id}.{ext}"))
    }

    fn ids(&self) -> Vec<String> {
        let mut ids: Vec<String> = fs::read_dir(&self.dir)
            .map(|rd| {
                rd.filter_map(|e| e.ok())
                    .filter_map(|e| e.file_name().to_str().and_then(|n| n.strip_suffix(".json")).map(String::from))
                    .collect()
            })
            .unwrap_or_default();
        ids.sort();
        ids
    }

    fn meta(&self, id: &str) -> Option<Value> {
        serde_json::from_str(&fs::read_to_string(self.path(id, "json")).ok()?).ok()
    }

    /// "running", "done", "failed" or "interrupted", and the exit code.
    fn state(&self, id: &str, meta: &Value) -> (&'static str, Option<i64>) {
        if let Ok(code) = fs::read_to_string(self.path(id, "exit")) {
            let code: i64 = code.trim().parse().unwrap_or(-1);
            return (if code == 0 { "done" } else { "failed" }, Some(code));
        }
        let pid = meta.get("pid").and_then(Value::as_u64).unwrap_or(0);
        let alive = pid > 0
            && fs::read_to_string(format!("/proc/{pid}/cmdline"))
                .map(|c| c.contains(&*self.path(id, "sh").to_string_lossy()))
                .unwrap_or(false);
        if alive {
            ("running", None)
        } else {
            ("interrupted", None)
        }
    }

    fn summary(&self, id: &str) -> Option<Value> {
        let meta = self.meta(id)?;
        let (state, code) = self.state(id, &meta);
        Some(json!({
            "id": id,
            "title": meta.get("title").cloned().unwrap_or(Value::Null),
            "started": meta.get("started").cloned().unwrap_or(Value::Null),
            "state": state,
            "exit": code,
        }))
    }

    /// The job that is still running, if any.
    pub fn running(&self) -> Option<Value> {
        self.ids().iter().rev().filter_map(|id| self.summary(id)).find(|s| s["state"] == "running")
    }

    /// Recent jobs, newest first.
    pub fn list(&self) -> Vec<Value> {
        self.ids().iter().rev().filter_map(|id| self.summary(id)).collect()
    }

    /// Start `script` (POSIX sh, run with `set -e`) in `cwd`, detached.
    pub fn start(&self, title: &str, script: &str, cwd: &Path) -> Result<Value, String> {
        if let Some(r) = self.running() {
            return Err(format!("\"{}\" is still running; wait for it to finish", r["title"].as_str().unwrap_or("a job")));
        }
        self.prune();
        let slug: String = title
            .chars()
            .map(|c| if c.is_ascii_alphanumeric() { c.to_ascii_lowercase() } else { '-' })
            .collect::<String>()
            .split('-')
            .filter(|s| !s.is_empty())
            .take(5)
            .collect::<Vec<_>>()
            .join("-");
        // The random part keeps two runs started within the same second
        // apart: a reused id would inherit the earlier run's exit marker.
        let id = format!("{}-{}-{}", crate::util::now(), slug, crate::util::random_hex(3));
        let sh = self.path(&id, "sh");
        let exit = self.path(&id, "exit");
        let body = format!(
            "#!/bin/sh\n# {title}\nset -e\n{script}\n",
        );
        fs::write(&sh, body).map_err(|e| e.to_string())?;
        let log = fs::File::create(self.path(&id, "log")).map_err(|e| e.to_string())?;
        let log2 = log.try_clone().map_err(|e| e.to_string())?;
        // The wrapper records the exit code even when the script fails;
        // nohup and a process group of its own keep it alive when the
        // terminal that started the bootstrapper goes away.
        let wrapper = format!(
            "sh {} ; echo $? > {}",
            crate::util::sh_quote(&sh.to_string_lossy()),
            crate::util::sh_quote(&exit.to_string_lossy())
        );
        let mut cmd = Command::new("nohup");
        cmd.args(["sh", "-c", &wrapper])
            .current_dir(if cwd.is_dir() { cwd } else { Path::new("/") })
            .stdin(Stdio::null())
            .stdout(log)
            .stderr(log2)
            .env_remove(crate::TOKEN_ENV)
            .env("DEBIAN_FRONTEND", "noninteractive");
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            cmd.process_group(0);
        }
        let mut child = cmd.spawn().map_err(|e| format!("cannot start the job: {e}"))?;
        let meta = json!({ "id": id, "title": title, "started": crate::util::now(), "pid": child.id() });
        fs::write(self.path(&id, "json"), meta.to_string()).map_err(|e| e.to_string())?;
        // Reap it when it ends while this process still runs; if this process
        // goes first, the job carries on regardless.
        std::thread::spawn(move || {
            let _ = child.wait();
        });
        Ok(self.summary(&id).unwrap_or(meta))
    }

    /// The log of `id` from byte `offset` on (at most a chunk), and the job's state.
    pub fn log(&self, id: &str, offset: u64) -> Result<Value, String> {
        if id.contains('/') || id.contains("..") {
            return Err("no such job".into());
        }
        let summary = self.summary(id).ok_or("no such job")?;
        let mut f = fs::File::open(self.path(id, "log")).map_err(|e| e.to_string())?;
        let len = f.metadata().map(|m| m.len()).unwrap_or(0);
        let from = offset.min(len);
        f.seek(SeekFrom::Start(from)).map_err(|e| e.to_string())?;
        let mut buf = Vec::new();
        f.take(LOG_CHUNK).read_to_end(&mut buf).map_err(|e| e.to_string())?;
        let next = from + buf.len() as u64;
        Ok(json!({ "job": summary, "text": String::from_utf8_lossy(&buf), "next": next, "eof": next >= len }))
    }

    fn prune(&self) {
        let ids = self.ids();
        if ids.len() < KEEP {
            return;
        }
        for id in &ids[..ids.len() + 1 - KEEP] {
            for ext in ["json", "sh", "log", "exit"] {
                let _ = fs::remove_file(self.path(id, ext));
            }
        }
    }
}
