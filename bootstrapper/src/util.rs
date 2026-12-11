//! Small helpers shared by the modules: randomness, shell quoting, running
//! commands, atomic file writes.

use std::fs;
use std::io::{self, Read, Write};
use std::path::Path;
use std::process::{Command, Stdio};

/// `n` random bytes from the kernel.
pub fn random_bytes(n: usize) -> Vec<u8> {
    let mut buf = vec![0u8; n];
    let ok = fs::File::open("/dev/urandom").and_then(|mut f| f.read_exact(&mut buf));
    if ok.is_err() {
        // No /dev/urandom is not a system this tool can install on anyway;
        // fail loudly rather than hand out a predictable token.
        panic!("cannot read /dev/urandom");
    }
    buf
}

/// `n` random bytes as lowercase hex.
pub fn random_hex(n: usize) -> String {
    random_bytes(n).iter().map(|b| format!("{b:02x}")).collect()
}

/// Quote `s` for a POSIX shell.
pub fn sh_quote(s: &str) -> String {
    if !s.is_empty()
        && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"-_./:@=+,".contains(&b))
    {
        return s.to_string();
    }
    format!("'{}'", s.replace('\'', r"'\''"))
}

/// Whether `name` is an executable on PATH.
pub fn has_command(name: &str) -> bool {
    let Some(path) = std::env::var_os("PATH") else { return false };
    std::env::split_paths(&path).any(|dir| {
        let p = dir.join(name);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            p.metadata().map(|m| m.is_file() && m.permissions().mode() & 0o111 != 0).unwrap_or(false)
        }
        #[cfg(not(unix))]
        {
            p.is_file()
        }
    })
}

/// Run a command to completion; Ok(stdout) on success, Err(stderr or the
/// reason it could not start) otherwise.
pub fn run(cmd: &str, args: &[&str], cwd: Option<&Path>) -> Result<String, String> {
    let mut c = Command::new(cmd);
    c.args(args).stdin(Stdio::null());
    if let Some(dir) = cwd {
        c.current_dir(dir);
    }
    c.env_remove(crate::TOKEN_ENV);
    match c.output() {
        Ok(out) if out.status.success() => Ok(String::from_utf8_lossy(&out.stdout).into_owned()),
        Ok(out) => {
            let err = String::from_utf8_lossy(&out.stderr).trim().to_string();
            Err(if err.is_empty() {
                format!("{cmd} exited with {}", out.status)
            } else {
                err
            })
        }
        Err(e) => Err(format!("cannot run {cmd}: {e}")),
    }
}

/// Write `data` to `path` through a temporary file and a rename, so a reader
/// never sees half a file. `mode` applies on Unix.
///
/// The temporary file is a new sibling with a random name, created
/// exclusively: a symlink planted at a predictable name (the checkout is
/// writable from inside Retinue) is never followed.
pub fn write_atomic(path: &Path, data: &str, mode: u32) -> io::Result<()> {
    let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let tmp = path.with_file_name(format!(".{name}.{}.bootstrapper-tmp", random_hex(8)));
    let result = (|| {
        let mut f = fs::OpenOptions::new().write(true).create_new(true).open(&tmp)?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::{MetadataExt, PermissionsExt};
            f.set_permissions(fs::Permissions::from_mode(mode))?;
            // The new file keeps the owner of the one it replaces. Started
            // through sudo on an instance that belongs to a user of its
            // own, a .env turned root's (mode 0600) would no longer be
            // readable to that user's `docker compose`.
            if let Ok(old) = fs::metadata(path) {
                let _ = std::os::unix::fs::fchown(&f, Some(old.uid()), Some(old.gid()));
            }
        }
        #[cfg(not(unix))]
        let _ = mode;
        f.write_all(data.as_bytes())?;
        f.sync_all()?;
        drop(f);
        fs::rename(&tmp, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result
}

/// Make `dir` a directory that only this user can enter, creating it (and
/// what is missing above it) if need be.
///
/// Where others can write too (/var/tmp, /tmp) another user of the machine
/// can make that name first: as a directory of their own, in which they read
/// and replace what is put there, or as a link to somewhere else. Such a
/// directory is refused rather than used.
pub fn private_dir(dir: &Path) -> Result<(), String> {
    fs::create_dir_all(dir).map_err(|e| format!("{}: {e}", dir.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        let me: u32 = run("id", &["-u"], None)?.trim().parse().map_err(|_| "id -u printed no number".to_string())?;
        // Not followed: a link is no directory here.
        let meta = fs::symlink_metadata(dir).map_err(|e| format!("{}: {e}", dir.display()))?;
        if !meta.file_type().is_dir() || meta.uid() != me {
            return Err(format!(
                "{} is not a directory of this user's own (someone else made it, or it is a link): remove it and try again",
                dir.display()
            ));
        }
        fs::set_permissions(dir, fs::Permissions::from_mode(0o700)).map_err(|e| format!("{}: {e}", dir.display()))?;
    }
    Ok(())
}

/// Seconds since the epoch.
pub fn now() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Constant-time comparison of two strings.
pub fn same(a: &str, b: &str) -> bool {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

/// Whether `domain` is a host name the shipped Traefik accepts (the same
/// rules as deploy/traefik/edge/render.sh).
pub fn valid_domain(domain: &str) -> bool {
    if domain.is_empty() || domain.len() > 253 || domain.starts_with('.') || domain.ends_with('.') {
        return false;
    }
    let labels: Vec<&str> = domain.split('.').collect();
    labels.len() >= 2
        && labels.iter().all(|l| {
            !l.is_empty()
                && l.len() <= 63
                && !l.starts_with('-')
                && !l.ends_with('-')
                && l.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quoting() {
        assert_eq!(sh_quote("abc/def"), "abc/def");
        assert_eq!(sh_quote(""), "''");
        assert_eq!(sh_quote("a b"), "'a b'");
        assert_eq!(sh_quote("it's"), r"'it'\''s'");
        assert_eq!(sh_quote("$(x)"), "'$(x)'");
    }

    #[test]
    fn domains() {
        assert!(valid_domain("203-0-113-7.nip.io"));
        assert!(valid_domain("retinue.example.org"));
        for bad in ["", "org", ".org", "org.", "a..b", "-a.org", "a-.org", "A.org", "a_b.org",
                    "a.org/x", "a.org\n"] {
            assert!(!valid_domain(bad), "{bad:?}");
        }
        assert!(!valid_domain(&format!("{}.org", "x".repeat(64))));
    }

    #[cfg(unix)]
    #[test]
    fn atomic_writes() {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        let base = std::env::temp_dir().join(format!("write-atomic-test-{}", random_hex(4)));
        fs::create_dir_all(&base).unwrap();
        let file = base.join(".env");
        write_atomic(&file, "A=1\n", 0o600).expect("a new file");
        let first = fs::metadata(&file).unwrap();
        assert_eq!(first.permissions().mode() & 0o777, 0o600);
        fs::set_permissions(&file, fs::Permissions::from_mode(0o644)).unwrap();
        write_atomic(&file, "A=2\n", 0o600).expect("replacing it");
        let second = fs::metadata(&file).unwrap();
        assert_eq!(fs::read_to_string(&file).unwrap(), "A=2\n");
        assert_eq!(second.permissions().mode() & 0o777, 0o600, "the mode asked for, whatever it was");
        assert_eq!((second.uid(), second.gid()), (first.uid(), first.gid()), "the owner stays");
        assert_eq!(fs::read_dir(&base).unwrap().count(), 1, "no temporary file is left");
        let _ = fs::remove_dir_all(&base);
    }

    #[cfg(unix)]
    #[test]
    fn private_directories() {
        use std::os::unix::fs::PermissionsExt;
        let base = std::env::temp_dir().join(format!("private-dir-test-{}", random_hex(4)));
        let dir = base.join("a/b");
        private_dir(&dir).expect("a new directory");
        assert_eq!(fs::metadata(&dir).unwrap().permissions().mode() & 0o777, 0o700);
        // One that is there and ours is taken, and closed to others.
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o755)).unwrap();
        private_dir(&dir).expect("our own directory");
        assert_eq!(fs::metadata(&dir).unwrap().permissions().mode() & 0o777, 0o700);
        // A link is refused, and what it points at is left as it is.
        let target = base.join("elsewhere");
        fs::create_dir(&target).unwrap();
        fs::set_permissions(&target, fs::Permissions::from_mode(0o755)).unwrap();
        let link = base.join("link");
        std::os::unix::fs::symlink(&target, &link).unwrap();
        assert!(private_dir(&link).is_err());
        assert_eq!(fs::metadata(&target).unwrap().permissions().mode() & 0o777, 0o755);
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn comparison() {
        assert!(same("abc", "abc"));
        assert!(!same("abc", "abd"));
        assert!(!same("abc", "ab"));
    }
}
