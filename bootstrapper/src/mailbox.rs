//! The Mailbox form of the mail gateway: the handful of settings a person
//! sets, out of the forty-odd the gateway reads.
//!
//! It edits the default account (EMAIL_USER, EMAIL_PASS, IMAP_*, SMTP_*), the
//! send rule for that address in EMAIL_SEND_POLICY, and the opt-in
//! MAIL_GATEWAY_TOKEN (generated here: it is a shared secret, not a choice).
//! The connection check runs a short-lived container of the mail gateway's
//! own image, so it tests what the gateway will do: IMAP over implicit TLS,
//! SMTP with STARTTLS (scripts/email_client.py), with the saved settings.

use crate::envfile::EnvFile;
use crate::util;
use serde_json::{json, Value};

/// The categories of EMAIL_SEND_POLICY (see .env.example).
const CATEGORIES: [&str; 3] = ["verify", "trust", "allow"];

/// What the form shows.
pub fn get(env: &EnvFile) -> Value {
    let g = |k: &str| env.get(k).unwrap_or_default();
    let email = g("EMAIL_USER");
    json!({
        "email": email,
        "has_password": !g("EMAIL_PASS").is_empty(),
        "imap_host": g("IMAP_HOST"),
        "imap_port": g("IMAP_PORT"),
        "smtp_host": g("SMTP_HOST"),
        "smtp_port": g("SMTP_PORT"),
        "mirror": !g("MAIL_GATEWAY_TOKEN").is_empty(),
        "send": policy_category(&g("EMAIL_SEND_POLICY"), &email),
        "own_addresses": g("MAIL_OWN_ADDRESSES"),
        "backfill_days": g("MAIL_BACKFILL_DAYS"),
        "from_name": g("EMAIL_FROM_NAME"),
        "sent_folder": g("SENT_FOLDER"),
        "drafts_folder": g("DRAFTS_FOLDER"),
    })
}

/// Apply the form. A password left empty keeps the stored one.
pub fn save(env: &mut EnvFile, body: &Value) -> Result<Vec<String>, String> {
    let s = |k: &str| body.get(k).and_then(Value::as_str).unwrap_or("").trim().to_string();
    let email = s("email");
    if !email.is_empty() && !plausible_address(&email) {
        return Err("that is not an e-mail address".into());
    }
    let mut notes = vec![];
    let put = |env: &mut EnvFile, key: &str, value: &str| {
        if value.is_empty() {
            env.unset(key);
        } else {
            env.set(key, value);
        }
    };
    put(env, "EMAIL_USER", &email);
    if let Some(p) = body.get("password").and_then(Value::as_str).filter(|p| !p.is_empty()) {
        // App passwords are often shown in groups ("abcd efgh ijkl mnop");
        // the spaces are not part of them.
        let p: String = if p.trim().contains(' ') && p.split(' ').all(|w| w.len() == 4) { p.replace(' ', "") } else { p.to_string() };
        env.set("EMAIL_PASS", &p);
    }
    for (field, key) in [("imap_host", "IMAP_HOST"), ("smtp_host", "SMTP_HOST")] {
        let h = s(field);
        if !h.is_empty() && !util::valid_domain(&h) {
            return Err(format!("{h} is not a server name"));
        }
        put(env, key, &h);
    }
    for (field, key) in [("imap_port", "IMAP_PORT"), ("smtp_port", "SMTP_PORT"), ("backfill_days", "MAIL_BACKFILL_DAYS")] {
        let v = s(field);
        if !v.is_empty() && v.parse::<u32>().is_err() {
            return Err(format!("{field}: a number, please"));
        }
        put(env, key, &v);
    }
    for (field, key) in [("own_addresses", "MAIL_OWN_ADDRESSES"), ("from_name", "EMAIL_FROM_NAME"), ("sent_folder", "SENT_FOLDER"), ("drafts_folder", "DRAFTS_FOLDER")] {
        put(env, key, &s(field));
    }
    // Gmail files a sent mail in Sent itself: a second copy would double it.
    if s("imap_host") == "imap.gmail.com" && env.get("SMTP_SAVE_SENT").is_none() {
        env.set("SMTP_SAVE_SENT", "false");
        notes.push("Gmail keeps its own copy of sent mail: SMTP_SAVE_SENT=false".into());
    }
    let category = s("send");
    if !email.is_empty() && !category.is_empty() {
        if !CATEGORIES.contains(&category.as_str()) {
            return Err("unknown send rule".into());
        }
        let policy = set_policy(&env.get("EMAIL_SEND_POLICY").unwrap_or_default(), &email, &category)?;
        env.set("EMAIL_SEND_POLICY", &policy);
    }
    match body.get("mirror").and_then(Value::as_bool) {
        Some(true) if env.get("MAIL_GATEWAY_TOKEN").unwrap_or_default().is_empty() => {
            env.set("MAIL_GATEWAY_TOKEN", &util::random_hex(32));
            notes.push("mail shows as chats once the mail gateway restarts".into());
        }
        Some(false) => env.unset("MAIL_GATEWAY_TOKEN"),
        _ => {}
    }
    Ok(notes)
}

fn plausible_address(a: &str) -> bool {
    let Some((local, domain)) = a.rsplit_once('@') else { return false };
    !local.is_empty() && !a.contains(char::is_whitespace) && util::valid_domain(domain)
}

/// The category EMAIL_SEND_POLICY gives `address` on the default account
/// (an entry without `account`), else its `*` entry, else "verify".
pub fn policy_category(policy: &str, address: &str) -> String {
    let entries: Vec<Value> = serde_json::from_str(policy).unwrap_or_default();
    let default_account = |e: &&Value| e.get("account").is_none_or(Value::is_null);
    let find = |want: &str| {
        entries
            .iter()
            .filter(default_account)
            .find(|e| e["address"].as_str().is_some_and(|a| a.eq_ignore_ascii_case(want)))
            .and_then(|e| e["category"].as_str())
            .map(str::to_string)
    };
    find(address).or_else(|| find("*")).unwrap_or_else(|| "verify".into())
}

/// EMAIL_SEND_POLICY with `address` (default account) set to `category`;
/// every other entry is kept as it was.
pub fn set_policy(policy: &str, address: &str, category: &str) -> Result<String, String> {
    let mut entries: Vec<Value> = if policy.trim().is_empty() {
        vec![]
    } else {
        serde_json::from_str(policy).map_err(|e| format!("EMAIL_SEND_POLICY is not a JSON list ({e}): fix it under All settings"))?
    };
    let mine = |e: &Value| {
        e["address"].as_str().is_some_and(|a| a.eq_ignore_ascii_case(address)) && e.get("account").is_none_or(Value::is_null)
    };
    match entries.iter_mut().find(|e| mine(e)) {
        Some(e) => e["category"] = json!(category),
        None => entries.push(json!({"address": address, "category": category})),
    }
    serde_json::to_string(&entries).map_err(|e| e.to_string())
}

/// Run in a container of the mail gateway's image, with its environment: log
/// in to IMAP and SMTP as the gateway does, and name the special folders.
/// Prints one JSON line.
pub const CHECK_PY: &str = r#"
import imaplib, json, os, re, smtplib, socket, ssl
env = os.environ.get
out = {"imap": None, "smtp": None, "folders": {}}
ctx = ssl.create_default_context()
user, pw = env("EMAIL_USER", ""), env("EMAIL_PASS", "")
def why(e, what):
    s = e.args[0] if getattr(e, "args", None) else e
    if isinstance(s, bytes):
        s = s.decode("utf-8", "replace")
    if isinstance(e, socket.gaierror):
        return f"the {what} server's name is not found: check it"
    if isinstance(e, (socket.timeout, TimeoutError)):
        return f"the {what} server does not answer: check its name and port"
    if isinstance(e, ConnectionRefusedError):
        return f"the {what} server refuses the connection: check the port"
    if isinstance(e, ssl.SSLError):
        return f"no secure connection to the {what} server ({s}): check the port"
    if isinstance(e, (imaplib.IMAP4.error, smtplib.SMTPAuthenticationError)):
        extra = ", and that IMAP is switched on at the provider" if what == "IMAP" else ""
        return f"the login was refused ({s}): check the address and the app password{extra}"
    return f"{type(e).__name__}: {s}"
def mutf7(name):
    # IMAP's modified UTF-7 (RFC 3501): "Entw&APw-rfe" is "Entwürfe".
    import base64
    def dec(m):
        b = m.group(1)
        if not b:
            return "&"
        b = b.replace(",", "/")
        return base64.b64decode(b + "=" * (-len(b) % 4)).decode("utf-16-be")
    return re.sub(r"&([A-Za-z0-9+,]*)-", dec, name)
try:
    m = imaplib.IMAP4_SSL(env("IMAP_HOST", ""), int(env("IMAP_PORT") or 993), ssl_context=ctx, timeout=20)
    m.login(user, pw)
    typ, lines = m.list()
    for raw in lines or []:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        g = re.match(r'\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$', line)
        if not g:
            continue
        name = mutf7(g.group("name").strip().strip('"'))
        for flag in g.group("flags").split():
            key = {"\\Sent": "sent", "\\Drafts": "drafts", "\\Archive": "archive", "\\Trash": "trash", "\\Junk": "junk"}.get(flag)
            if key:
                out["folders"].setdefault(key, name)
    m.logout()
    out["imap"] = "ok"
except Exception as e:
    out["imap"] = why(e, "IMAP")
try:
    with smtplib.SMTP(env("SMTP_HOST", ""), int(env("SMTP_PORT") or 587), timeout=20) as s:
        s.ehlo(); s.starttls(context=ctx); s.ehlo(); s.login(user, pw)
    out["smtp"] = "ok"
except Exception as e:
    out["smtp"] = why(e, "SMTP")
print(json.dumps(out))
"#;

/// The JSON line CHECK_PY printed, from the run's whole output.
pub fn parse_check(output: &str) -> Result<Value, String> {
    output
        .lines()
        .rev()
        .find_map(|l| serde_json::from_str::<Value>(l.trim()).ok().filter(|v| v.get("imap").is_some()))
        .ok_or_else(|| format!("the check printed no result: {}", output.trim()))
}

/// After a check: fill in the Sent and Drafts folders the server names, where
/// none is set (the gateway assumes "Sent" and "Drafts", which a localized
/// Gmail calls otherwise). Returns what it set.
pub fn adopt_folders(env: &mut EnvFile, check: &Value) -> Vec<String> {
    let mut set = vec![];
    for (key, kind) in [("SENT_FOLDER", "sent"), ("DRAFTS_FOLDER", "drafts")] {
        if let Some(name) = check["folders"][kind].as_str() {
            if env.get(key).unwrap_or_default().is_empty() {
                env.set(key, name);
                set.push(format!("{key}={name}"));
            }
        }
    }
    set
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn policy_round_trip() {
        let p = r#"[{"address":"me@example.org","category":"trust"},{"address":"bot@example.org","category":"allow","account":"bot"},{"address":"*","category":"verify"}]"#;
        assert_eq!(policy_category(p, "Me@Example.org"), "trust");
        assert_eq!(policy_category(p, "other@example.org"), "verify");
        assert_eq!(policy_category("", "me@example.org"), "verify");
        let q = set_policy(p, "me@example.org", "allow").unwrap();
        assert_eq!(policy_category(&q, "me@example.org"), "allow");
        assert!(q.contains(r#""account":"bot""#), "other entries stay: {q}");
        let r = set_policy("", "new@example.org", "trust").unwrap();
        assert_eq!(r, r#"[{"address":"new@example.org","category":"trust"}]"#);
        assert!(set_policy("not json", "a@b.c", "trust").is_err());
    }

    #[test]
    fn save_and_mirror() {
        let mut env = EnvFile::parse("");
        let body = json!({"email": "me@gmail.com", "password": "abcd efgh ijkl mnop", "imap_host": "imap.gmail.com",
                          "imap_port": "993", "smtp_host": "smtp.gmail.com", "smtp_port": "587", "send": "trust", "mirror": true});
        save(&mut env, &body).unwrap();
        assert_eq!(env.get("EMAIL_PASS").as_deref(), Some("abcdefghijklmnop"));
        assert_eq!(env.get("SMTP_SAVE_SENT").as_deref(), Some("false"));
        assert_eq!(env.get("MAIL_GATEWAY_TOKEN").map(|t| t.len()), Some(64));
        assert_eq!(policy_category(&env.get("EMAIL_SEND_POLICY").unwrap(), "me@gmail.com"), "trust");
        // An empty password keeps the stored one; mirror off removes the token.
        save(&mut env, &json!({"email": "me@gmail.com", "password": "", "mirror": false})).unwrap();
        assert_eq!(env.get("EMAIL_PASS").as_deref(), Some("abcdefghijklmnop"));
        assert_eq!(env.get("MAIL_GATEWAY_TOKEN"), None);
        assert!(save(&mut env, &json!({"email": "not an address"})).is_err());
        assert!(save(&mut env, &json!({"email": "a@b.ch", "imap_host": "bad host"})).is_err());
    }

    #[test]
    fn check_output() {
        let v = parse_check("Creating ...\n{\"imap\": \"ok\", \"smtp\": \"ok\", \"folders\": {\"sent\": \"[Gmail]/Gesendet\"}}\n").unwrap();
        let mut env = EnvFile::parse("DRAFTS_FOLDER=Entwürfe\n");
        assert_eq!(adopt_folders(&mut env, &v), vec!["SENT_FOLDER=[Gmail]/Gesendet".to_string()]);
        assert!(parse_check("error: no such service").is_err());
    }
}
