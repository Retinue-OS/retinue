//! The setup forms of the messenger and calendar gateways: what a person
//! enters (a phone number, an app password, what the phone app shows), out
//! of the dozen variables each gateway reads. Everything else is decided
//! here: shared tokens are generated, the send rule is written into the
//! gateway's JSON policy, the SMS profile and its passwords are set up.
//!
//! Only the shipped services have a form (`signal-gateway`, …); further
//! accounts defined in docker-compose.override.yml keep the plain settings.

use crate::envfile::EnvFile;
use crate::util;
use serde_json::{json, Value};

/// The send-rule categories every gateway's *_SEND_POLICY uses.
const CATEGORIES: [&str; 3] = ["verify", "trust", "allow"];

/// The families with a form, by service name.
pub fn family(service: &str) -> Option<&'static str> {
    match service {
        "signal-gateway" => Some("signal"),
        "whatsapp-gateway" => Some("whatsapp"),
        "telegram-gateway" => Some("telegram"),
        "sms-gateway" => Some("sms"),
        "caldav-gateway" => Some("caldav"),
        _ => None,
    }
}

/// A value copied from .env.example's examples is no setting: a fresh .env
/// may still carry one (`SIGNAL_ACCOUNT=+15551234567`).
fn placeholder(v: &str) -> bool {
    v.contains("5551234567") || v.contains("example.com") || v.contains("<RETINUE_DOMAIN>")
}

fn get_real(env: &EnvFile, key: &str) -> String {
    env.get(key).filter(|v| !placeholder(v)).unwrap_or_default()
}

/// A phone number in international form (+41791234567), from what a person
/// types: spaces, dashes, brackets and a leading 00 are fine.
pub fn phone(input: &str) -> Result<String, String> {
    let s: String = input.chars().filter(|c| !" -()/.\u{a0}".contains(*c)).collect();
    let s = match s.strip_prefix("00") {
        Some(rest) => format!("+{rest}"),
        None => s,
    };
    let digits = s.strip_prefix('+').unwrap_or("");
    if s.is_empty() {
        return Err("enter the phone number".into());
    }
    if !s.starts_with('+') {
        return Err(format!("{input}: write the number with its country code, like +41 79 123 45 67"));
    }
    if !(8..=15).contains(&digits.len()) || !digits.bytes().all(|b| b.is_ascii_digit()) || digits.starts_with('0') {
        return Err(format!("{input} is not a phone number"));
    }
    Ok(s)
}

/// The category a *_SEND_POLICY list gives the identity `who` under the key
/// `field` ("number", or "account" for CalDAV), else its `*` entry, else
/// "verify" (what every gateway falls back to).
pub fn category(policy: &str, field: &str, who: &str) -> String {
    let entries: Vec<Value> = serde_json::from_str(policy).unwrap_or_default();
    let find = |want: &str| {
        entries
            .iter()
            .find(|e| e[field].as_str().is_some_and(|v| v.trim() == want))
            .and_then(|e| e["category"].as_str())
            .map(str::to_string)
    };
    (if who.is_empty() { None } else { find(who) }).or_else(|| find("*")).unwrap_or_else(|| "verify".into())
}

/// The policy list with `who` set to `category`. An entry for `replaces`
/// (the identity before a change of number) is renamed rather than left
/// behind; every other entry stays as it was.
pub fn set_category(policy: &str, var: &str, field: &str, who: &str, replaces: &str, category: &str) -> Result<String, String> {
    if !CATEGORIES.contains(&category) {
        return Err("unknown send rule".into());
    }
    let mut entries: Vec<Value> = if policy.trim().is_empty() {
        vec![]
    } else {
        serde_json::from_str(policy).map_err(|e| format!("{var} is not a JSON list ({e}): fix it under All settings"))?
    };
    if !replaces.is_empty() && replaces != who {
        entries.retain(|e| e[field].as_str().map(str::trim) != Some(replaces));
    }
    match entries.iter_mut().find(|e| e[field].as_str().map(str::trim) == Some(who)) {
        Some(e) => e["category"] = json!(category),
        None => entries.push(json!({ field: who, "category": category })),
    }
    serde_json::to_string(&entries).map_err(|e| e.to_string())
}

fn ensure_token(env: &mut EnvFile, key: &str) {
    if env.get(key).unwrap_or_default().is_empty() {
        env.set(key, &util::random_hex(32));
    }
}

fn put(env: &mut EnvFile, key: &str, value: &str) {
    if value.is_empty() {
        env.unset(key);
    } else {
        env.set(key, value);
    }
}

/// The public host of the SMS endpoints the phone talks to.
fn sms_host(env: &EnvFile) -> Option<String> {
    env.get("RETINUE_DOMAIN").filter(|d| util::valid_domain(d)).map(|d| format!("sms.{d}"))
}

fn profiles(env: &EnvFile) -> Vec<String> {
    env.get("COMPOSE_PROFILES").unwrap_or_default().split(',').map(|p| p.trim().to_string()).filter(|p| !p.is_empty()).collect()
}

/// What the form of `service` shows.
pub fn get(env: &EnvFile, service: &str) -> Result<Value, String> {
    let g = |k: &str| get_real(env, k);
    let fam = family(service).ok_or("this gateway has no setup form")?;
    let domain = env.get("RETINUE_DOMAIN").unwrap_or_default();
    let mut v = match fam {
        "signal" | "whatsapp" => {
            let up = fam.to_uppercase();
            let number = g(&format!("{up}_ACCOUNT"));
            json!({
                "number": number,
                "send": category(&g(&format!("{up}_SEND_POLICY")), "number", &number),
                "mode": env.get(&format!("{up}_GATEWAY_MODE")).unwrap_or_else(|| "inbox".into()),
            })
        }
        "telegram" => {
            let number = g("TELEGRAM_PHONE");
            let account = { let a = g("TELEGRAM_ACCOUNT"); if a.is_empty() { number.clone() } else { a } };
            json!({
                "api_id": g("TELEGRAM_API_ID"),
                "has_api_hash": !g("TELEGRAM_API_HASH").is_empty(),
                "number": number,
                "send": category(&g("TELEGRAM_SEND_POLICY"), "number", &account),
                "mode": env.get("TELEGRAM_GATEWAY_MODE").unwrap_or_else(|| "inbox".into()),
            })
        }
        "sms" => {
            let number = g("SMS_ACCOUNT");
            let host = sms_host(env);
            json!({
                "enabled": profiles(env).iter().any(|p| p == "sms") && !g("SMS_GATEWAY_BASE_URL").is_empty(),
                "edge": profiles(env).iter().any(|p| p == "edge"),
                "number": number,
                "send": category(&g("SMS_SEND_POLICY"), "number", &number),
                "api_url": host.as_ref().map(|h| format!("https://{h}/api/mobile/v1")),
                // What the phone app asks for when it registers: shown so it
                // can be typed in there. The bootstrapper is the owner's tool.
                "private_token": g("SMS_SERVER_PRIVATE_TOKEN"),
                "username": g("SMS_SERVER_USERNAME"),
                "has_password": !g("SMS_SERVER_PASSWORD").is_empty(),
                "has_signing_key": !g("SMS_WEBHOOK_SIGNING_KEY").is_empty(),
            })
        }
        _ => {
            let account = env.get("CALDAV_ACCOUNT").filter(|a| !a.is_empty()).unwrap_or_else(|| "default".into());
            json!({
                "url": g("CALDAV_SERVER_URL"),
                "username": g("CALDAV_USERNAME"),
                "has_password": !g("CALDAV_PASSWORD").is_empty(),
                "calendar": g("CALDAV_CALENDAR_ID"),
                "send": category(&g("CALDAV_SEND_POLICY"), "account", &account),
                "listed": listed_on_dashboard(&g("MESSENGER_GATEWAYS")),
                // Read only, from an iCal address (Google Calendar's secret
                // address): the gateway uses it while no CalDAV server is set.
                "read_only": !g("CALDAV_ICS_URL").is_empty() && g("CALDAV_SERVER_URL").is_empty(),
            })
        }
    };
    v["family"] = json!(fam);
    v["service"] = json!(service);
    v["dashboard"] = if util::valid_domain(&domain) { json!(format!("https://{domain}/gateways")) } else { Value::Null };
    Ok(v)
}

/// Whether the form's essentials are there (what the card's "set up" says).
pub fn is_set_up(setup: &Value) -> bool {
    let has = |k: &str| setup[k].as_str().is_some_and(|v| !v.is_empty());
    match setup["family"].as_str() {
        Some("signal") | Some("whatsapp") => has("number"),
        Some("telegram") => has("api_id") && setup["has_api_hash"] == true,
        Some("sms") => setup["enabled"] == true,
        _ => (has("url") && setup["has_password"] == true) || setup["read_only"] == true,
    }
}

const CALDAV_BASE: &str = "http://caldav-gateway:8094";

fn listed_on_dashboard(gateways: &str) -> bool {
    serde_json::from_str::<Vec<Value>>(gateways)
        .unwrap_or_default()
        .iter()
        .any(|e| e["base_url"].as_str().is_some_and(|u| u.trim_end_matches('/') == CALDAV_BASE))
}

/// MESSENGER_GATEWAYS with the calendar enrolled (its status on the
/// dashboard's gateways page, and the connection monitor), with `token`.
pub fn enrol_calendar(gateways: &str, token: &str) -> Result<String, String> {
    let mut entries: Vec<Value> = if gateways.trim().is_empty() {
        vec![]
    } else {
        serde_json::from_str(gateways).map_err(|e| format!("MESSENGER_GATEWAYS is not a JSON list ({e}): fix it under All settings"))?
    };
    entries.retain(|e| e["base_url"].as_str().map(|u| u.trim_end_matches('/')) != Some(CALDAV_BASE));
    entries.push(json!({"base_url": CALDAV_BASE, "token": token, "label": "Calendar"}));
    serde_json::to_string(&entries).map_err(|e| e.to_string())
}

/// Apply the form of `service`. Returns what to tell.
pub fn save(env: &mut EnvFile, service: &str, body: &Value) -> Result<Vec<String>, String> {
    let s = |k: &str| body.get(k).and_then(Value::as_str).unwrap_or("").trim().to_string();
    let fam = family(service).ok_or("this gateway has no setup form")?;
    let send = { let c = s("send"); if c.is_empty() { "verify".to_string() } else { c } };
    let mut notes = vec![];
    match fam {
        "signal" | "whatsapp" => {
            let up = fam.to_uppercase();
            let number = phone(&s("number"))?;
            let old = get_real(env, &format!("{up}_ACCOUNT"));
            env.set(&format!("{up}_ACCOUNT"), &number);
            if env.get(&format!("{up}_GATEWAY_MODE")).unwrap_or_default().is_empty() {
                env.set(&format!("{up}_GATEWAY_MODE"), "inbox");
            }
            ensure_token(env, &format!("{up}_GATEWAY_TOKEN"));
            let var = format!("{up}_SEND_POLICY");
            let policy = set_category(&get_real(env, &var), &var, "number", &number, &old, &send)?;
            env.set(&var, &policy);
        }
        "telegram" => {
            let id = s("api_id");
            if !id.is_empty() && !id.bytes().all(|b| b.is_ascii_digit()) {
                return Err("the api_id is a number".into());
            }
            put(env, "TELEGRAM_API_ID", &id);
            let hash = s("api_hash");
            if !hash.is_empty() {
                if hash.len() != 32 || !hash.bytes().all(|b| b.is_ascii_hexdigit()) {
                    return Err("the api_hash is 32 letters and digits (0-9, a-f)".into());
                }
                env.set("TELEGRAM_API_HASH", &hash.to_ascii_lowercase());
            }
            if id.is_empty() || get_real(env, "TELEGRAM_API_HASH").is_empty() {
                return Err("enter both the api_id and the api_hash from my.telegram.org".into());
            }
            let number = phone(&s("number"))?;
            let old_phone = get_real(env, "TELEGRAM_PHONE");
            let old_account = get_real(env, "TELEGRAM_ACCOUNT");
            env.set("TELEGRAM_PHONE", &number);
            // The send rule keys on TELEGRAM_ACCOUNT, which the gateway would
            // otherwise take from the account once logged in (its @username):
            // named here, the rule written below is the one that applies.
            let account = if old_account.is_empty() || old_account == old_phone { number.clone() } else { old_account.clone() };
            env.set("TELEGRAM_ACCOUNT", &account);
            if env.get("TELEGRAM_GATEWAY_MODE").unwrap_or_default().is_empty() {
                env.set("TELEGRAM_GATEWAY_MODE", "inbox");
            }
            ensure_token(env, "TELEGRAM_GATEWAY_TOKEN");
            let replaced = if old_account.is_empty() { old_phone } else { old_account };
            let policy = set_category(&get_real(env, "TELEGRAM_SEND_POLICY"), "TELEGRAM_SEND_POLICY", "number", &account, &replaced, &send)?;
            env.set("TELEGRAM_SEND_POLICY", &policy);
        }
        "sms" => match s("step").as_str() {
            "phone" => {
                // What the app shows once it has registered with the server.
                for (field, key) in [("username", "SMS_SERVER_USERNAME"), ("password", "SMS_SERVER_PASSWORD"), ("signing_key", "SMS_WEBHOOK_SIGNING_KEY")] {
                    let v = s(field);
                    if !v.is_empty() {
                        env.set(key, &v);
                    }
                }
                for (key, what) in [("SMS_SERVER_USERNAME", "the user name"), ("SMS_SERVER_PASSWORD", "the password"), ("SMS_WEBHOOK_SIGNING_KEY", "the signing key")] {
                    if get_real(env, key).is_empty() {
                        return Err(format!("enter {what} the app shows"));
                    }
                }
            }
            _ => {
                let host = sms_host(env).ok_or("SMS needs the instance's domain first (Essentials): the phone reaches the server there")?;
                let number = phone(&s("number"))?;
                let old = get_real(env, "SMS_ACCOUNT");
                let mut p = profiles(env);
                if !p.iter().any(|x| x == "sms") {
                    p.push("sms".into());
                    env.set("COMPOSE_PROFILES", &p.join(","));
                }
                if !p.iter().any(|x| x == "edge") {
                    notes.push("The phone reaches the server through the shipped Traefik (the edge profile), which is off here: route sms.<domain> yourself (docs/messaging.md, SMS).".into());
                }
                env.set("SMS_GATEWAY_BASE_URL", "http://sms-gateway:8095");
                env.set("SMS_WEBHOOK_URL", &format!("https://{host}/webhook"));
                env.set("SMS_ACCOUNT", &number);
                for key in ["SMS_DB_PASSWORD", "SMS_SERVER_PRIVATE_TOKEN", "SMS_GATEWAY_TOKEN"] {
                    if get_real(env, key).is_empty() {
                        env.set(key, &util::random_hex(24));
                    }
                }
                let policy = set_category(&get_real(env, "SMS_SEND_POLICY"), "SMS_SEND_POLICY", "number", &number, &old, &send)?;
                env.set("SMS_SEND_POLICY", &policy);
            }
        },
        _ if s("mode") == "ics" => {
            // Read only: the calendar's address in iCal format. It is a
            // secret in itself (whoever has it reads the calendar).
            let ics = s("ics_url");
            if !ics.is_empty() {
                if !ics.starts_with("https://") || ics.contains(char::is_whitespace) {
                    return Err("the secret address starts with https:// (copy it whole from the calendar's settings)".into());
                }
                if ics.contains("/public/") {
                    return Err("that is the public address: copy the secret address in iCal format instead".into());
                }
                env.set("CALDAV_ICS_URL", &ics);
            }
            if get_real(env, "CALDAV_ICS_URL").is_empty() {
                return Err("paste the secret address in iCal format".into());
            }
            // The gateway reads the feed only while no CalDAV server is set.
            for key in ["CALDAV_SERVER_URL", "CALDAV_USERNAME", "CALDAV_PASSWORD", "CALDAV_CALENDAR_ID"] {
                env.unset(key);
            }
            ensure_token(env, "CALDAV_GATEWAY_TOKEN");
            let token = env.get("CALDAV_GATEWAY_TOKEN").unwrap_or_default();
            let gateways = enrol_calendar(&get_real(env, "MESSENGER_GATEWAYS"), &token)?;
            env.set("MESSENGER_GATEWAYS", &gateways);
        }
        _ => {
            let url = s("url");
            if !(url.starts_with("https://") || url.starts_with("http://")) || url.contains(char::is_whitespace) {
                return Err("the calendar address starts with https://".into());
            }
            let user = s("username");
            if user.is_empty() {
                return Err("enter the user name (usually your e-mail address)".into());
            }
            env.set("CALDAV_SERVER_URL", &url);
            env.set("CALDAV_USERNAME", &user);
            env.unset("CALDAV_ICS_URL");
            if let Some(p) = body.get("password").and_then(Value::as_str).filter(|p| !p.trim().is_empty()) {
                // App passwords shown in groups ("abcd-efgh-…" at Apple,
                // "abcd efgh …" elsewhere) are typed in as one word, but the
                // dashes of an Apple password are part of it: only spaces go.
                env.set("CALDAV_PASSWORD", &p.trim().replace(' ', ""));
            }
            if get_real(env, "CALDAV_PASSWORD").is_empty() {
                return Err("enter the app password".into());
            }
            if body.get("calendar").is_some() {
                put(env, "CALDAV_CALENDAR_ID", &s("calendar"));
            }
            let account = env.get("CALDAV_ACCOUNT").filter(|a| !a.is_empty()).unwrap_or_else(|| "default".into());
            let policy = set_category(&get_real(env, "CALDAV_SEND_POLICY"), "CALDAV_SEND_POLICY", "account", &account, "", &send)?;
            env.set("CALDAV_SEND_POLICY", &policy);
            ensure_token(env, "CALDAV_GATEWAY_TOKEN");
            let token = env.get("CALDAV_GATEWAY_TOKEN").unwrap_or_default();
            let gateways = enrol_calendar(&get_real(env, "MESSENGER_GATEWAYS"), &token)?;
            env.set("MESSENGER_GATEWAYS", &gateways);
        }
    }
    Ok(notes)
}

/// The calendar check: log in as the gateway would and list the calendars,
/// in a short-lived container of the gateway's own image. Prints one JSON
/// line with "caldav".
pub const CALDAV_CHECK_PY: &str = r#"
import json, os, socket
env = os.environ.get
def why(e):
    name, text = type(e).__name__, str(e)
    if isinstance(e, ImportError):
        return "the calendar gateway's image lacks the caldav package: Start Retinue to rebuild it"
    if "Authoriz" in name or "401" in text or "403" in text:
        return "the server refused the user name or the password: use an app password, and check the user name"
    if "NotFound" in name or "404" in text:
        if env("CALDAV_ICS_URL", "") and not env("CALDAV_SERVER_URL", ""):
            return "nothing found at that address: copy the secret address again (it changes when it is reset)"
        return "nothing found at that address: check the calendar address (the provider's help names it)"
    if isinstance(e, socket.gaierror) or "Name or service not known" in text or "NameResolution" in text:
        return "the server's name is not found: check the calendar address"
    if "Timeout" in name or "timed out" in text:
        return "the server did not answer in time"
    if "SSL" in name or "CERTIFICATE" in text:
        return "the server's certificate is not valid"
    if "Connection" in name:
        return "the server cannot be reached: check the calendar address"
    return f"{name}: {text}"[:300]
out = {"caldav": None, "calendars": []}
ics = env("CALDAV_ICS_URL", "") if not env("CALDAV_SERVER_URL", "") else ""
try:
    if ics:
        # Read only: download the feed and read its name.
        import icalendar, urllib.request
        with urllib.request.urlopen(urllib.request.Request(ics, headers={"User-Agent": "retinue-bootstrapper"}), timeout=20) as r:
            cal = icalendar.Calendar.from_ical(r.read())
        n = len(list(cal.walk("VEVENT")))
        out.update(caldav="ok", read_only=True, events=n,
                   calendars=[{"name": str(cal.get("X-WR-CALNAME") or "Calendar"), "id": "ics"}])
        print(json.dumps(out))
        raise SystemExit
    import caldav
    client = caldav.DAVClient(url=env("CALDAV_SERVER_URL", ""), username=env("CALDAV_USERNAME", ""),
                              password=env("CALDAV_PASSWORD", ""), timeout=20)
    principal = client.principal()
    for cal in principal.calendars():
        try:
            name = cal.get_display_name()
        except Exception:
            name = None
        out["calendars"].append({"name": name or str(cal.url), "id": str(cal.url)})
    out["caldav"] = "ok"
except Exception as e:
    out["caldav"] = why(e)
print(json.dumps(out))
"#;

/// The JSON line CALDAV_CHECK_PY printed, from the run's whole output.
pub fn parse_check(output: &str) -> Result<Value, String> {
    output
        .lines()
        .rev()
        .find_map(|l| serde_json::from_str::<Value>(l.trim()).ok().filter(|v| v.get("caldav").is_some()))
        .ok_or_else(|| format!("the check printed no result: {}", output.trim()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn phone_numbers() {
        assert_eq!(phone("+41 79 123 45 67").unwrap(), "+41791234567");
        assert_eq!(phone("0041 (79) 123-45-67").unwrap(), "+41791234567");
        assert!(phone("079 123 45 67").unwrap_err().contains("country code"));
        assert!(phone("+41 79 abc").is_err());
        assert!(phone("").is_err());
    }

    #[test]
    fn send_rules() {
        let p = r#"[{"number":"+1555","category":"allow"},{"number":"*","category":"trust"}]"#;
        assert_eq!(category(p, "number", "+1555"), "allow");
        assert_eq!(category(p, "number", "+4179"), "trust");
        assert_eq!(category("", "number", "+4179"), "verify");
        // A change of number renames the entry; others stay.
        let q = set_category(p, "X", "number", "+4179", "+1555", "verify").unwrap();
        let v: Vec<Value> = serde_json::from_str(&q).unwrap();
        assert_eq!(v.len(), 2);
        assert!(v.iter().any(|e| e["number"] == "+4179" && e["category"] == "verify"));
        assert!(v.iter().any(|e| e["number"] == "*"));
        assert!(set_category("not json", "X_SEND_POLICY", "number", "+4179", "", "allow").unwrap_err().contains("X_SEND_POLICY"));
        assert!(set_category("", "X", "number", "+4179", "", "maybe").is_err());
    }

    #[test]
    fn example_values_are_no_settings() {
        let env = EnvFile::parse("SIGNAL_ACCOUNT=+15551234567\nSIGNAL_GATEWAY_MODE=inbox\n");
        let v = get(&env, "signal-gateway").unwrap();
        assert_eq!(v["number"], "");
        assert_eq!(v["send"], "verify");
    }

    #[test]
    fn signal_save() {
        let mut env = EnvFile::parse("SIGNAL_ACCOUNT=+15551234567\nSIGNAL_GATEWAY_MODE=inbox\n");
        save(&mut env, "signal-gateway", &json!({"number": "+41 79 123 45 67", "send": "trust"})).unwrap();
        assert_eq!(env.get("SIGNAL_ACCOUNT").unwrap(), "+41791234567");
        assert_eq!(env.get("SIGNAL_GATEWAY_TOKEN").unwrap().len(), 64);
        assert_eq!(env.get("SIGNAL_SEND_POLICY").unwrap(), r#"[{"category":"trust","number":"+41791234567"}]"#);
        let token = env.get("SIGNAL_GATEWAY_TOKEN");
        save(&mut env, "signal-gateway", &json!({"number": "+41791234568"})).unwrap();
        assert_eq!(env.get("SIGNAL_GATEWAY_TOKEN"), token, "the token is kept");
        assert_eq!(env.get("SIGNAL_SEND_POLICY").unwrap(), r#"[{"category":"verify","number":"+41791234568"}]"#);
    }

    #[test]
    fn telegram_save() {
        let mut env = EnvFile::parse("");
        assert!(save(&mut env, "telegram-gateway", &json!({"api_id": "123", "number": "+41791234567"})).is_err());
        let hash = "0123456789abcdef0123456789ABCDEF";
        save(&mut env, "telegram-gateway", &json!({"api_id": "123", "api_hash": hash, "number": "+41791234567", "send": "allow"})).unwrap();
        assert_eq!(env.get("TELEGRAM_API_HASH").unwrap(), hash.to_ascii_lowercase());
        assert_eq!(env.get("TELEGRAM_ACCOUNT").unwrap(), "+41791234567");
        assert_eq!(get(&env, "telegram-gateway").unwrap()["send"], "allow");
        // A hash left empty keeps the stored one.
        save(&mut env, "telegram-gateway", &json!({"api_id": "123", "number": "+41791234568"})).unwrap();
        assert_eq!(env.get("TELEGRAM_ACCOUNT").unwrap(), "+41791234568");
        assert_eq!(get(&env, "telegram-gateway").unwrap()["send"], "verify");
    }

    #[test]
    fn sms_save() {
        let mut env = EnvFile::parse("COMPOSE_PROFILES=edge,forge\n");
        assert!(save(&mut env, "sms-gateway", &json!({"number": "+41791234567"})).unwrap_err().contains("domain"));
        env.set("RETINUE_DOMAIN", "203-0-113-7.nip.io");
        let notes = save(&mut env, "sms-gateway", &json!({"number": "+41791234567"})).unwrap();
        assert!(notes.is_empty());
        assert_eq!(env.get("COMPOSE_PROFILES").unwrap(), "edge,forge,sms");
        assert_eq!(env.get("SMS_WEBHOOK_URL").unwrap(), "https://sms.203-0-113-7.nip.io/webhook");
        let v = get(&env, "sms-gateway").unwrap();
        assert_eq!(v["enabled"], true);
        assert_eq!(v["api_url"], "https://sms.203-0-113-7.nip.io/api/mobile/v1");
        assert_eq!(v["private_token"].as_str().unwrap().len(), 48);
        assert!(save(&mut env, "sms-gateway", &json!({"step": "phone", "username": "ABC"})).is_err());
        save(&mut env, "sms-gateway", &json!({"step": "phone", "password": "p", "signing_key": "k"})).unwrap();
        assert_eq!(get(&env, "sms-gateway").unwrap()["has_signing_key"], true);
    }

    #[test]
    fn caldav_save() {
        let mut env = EnvFile::parse("MESSENGER_GATEWAYS=[{\"base_url\":\"http://signal-gateway-p:8090\",\"token\":\"t\"}]\n");
        let body = json!({"url": "https://caldav.icloud.com/", "username": "me@icloud.com", "password": "abcd-efgh-ijkl-mnop"});
        save(&mut env, "caldav-gateway", &body).unwrap();
        assert_eq!(env.get("CALDAV_PASSWORD").unwrap(), "abcd-efgh-ijkl-mnop");
        let v = get(&env, "caldav-gateway").unwrap();
        assert_eq!(v["listed"], true);
        assert_eq!(v["send"], "verify");
        let gws: Vec<Value> = serde_json::from_str(&env.get("MESSENGER_GATEWAYS").unwrap()).unwrap();
        assert_eq!(gws.len(), 2, "the other entry stays");
        assert_eq!(gws[1]["token"].as_str().unwrap(), env.get("CALDAV_GATEWAY_TOKEN").unwrap());
        // Saving again neither duplicates the entry nor needs the password.
        save(&mut env, "caldav-gateway", &json!({"url": "https://caldav.icloud.com/", "username": "me@icloud.com", "send": "allow"})).unwrap();
        let gws: Vec<Value> = serde_json::from_str(&env.get("MESSENGER_GATEWAYS").unwrap()).unwrap();
        assert_eq!(gws.len(), 2);
        assert_eq!(get(&env, "caldav-gateway").unwrap()["send"], "allow");
        assert!(save(&mut env, "caldav-gateway", &json!({"url": "caldav.icloud.com", "username": "x"})).is_err());
    }

    #[test]
    fn google_read_only() {
        let mut env = EnvFile::parse("CALDAV_SERVER_URL=https://caldav.icloud.com/\nCALDAV_USERNAME=u\nCALDAV_PASSWORD=p\n");
        let public = "https://calendar.google.com/calendar/ical/me%40gmail.com/public/basic.ics";
        assert!(save(&mut env, "caldav-gateway", &json!({"mode": "ics", "ics_url": public})).unwrap_err().contains("public"));
        assert!(save(&mut env, "caldav-gateway", &json!({"mode": "ics"})).is_err());
        let secret = "https://calendar.google.com/calendar/ical/me%40gmail.com/private-0123abcd/basic.ics";
        save(&mut env, "caldav-gateway", &json!({"mode": "ics", "ics_url": secret})).unwrap();
        assert_eq!(env.get("CALDAV_SERVER_URL"), None, "CalDAV would win over the feed");
        assert_eq!(env.get("CALDAV_PASSWORD"), None);
        let v = get(&env, "caldav-gateway").unwrap();
        assert_eq!(v["read_only"], true);
        assert!(is_set_up(&v));
        // Saving again keeps the stored address; back to CalDAV drops it.
        save(&mut env, "caldav-gateway", &json!({"mode": "ics"})).unwrap();
        save(&mut env, "caldav-gateway", &json!({"url": "https://caldav.fastmail.com/", "username": "u", "password": "p"})).unwrap();
        assert_eq!(env.get("CALDAV_ICS_URL"), None);
        assert_eq!(get(&env, "caldav-gateway").unwrap()["read_only"], false);
    }

    #[test]
    fn check_output() {
        let v = parse_check("pulling…\n{\"caldav\": \"ok\", \"calendars\": [{\"name\": \"Home\", \"id\": \"https://x/1/\"}]}\n").unwrap();
        assert_eq!(v["calendars"][0]["name"], "Home");
        assert!(parse_check("Traceback").is_err());
    }
}
