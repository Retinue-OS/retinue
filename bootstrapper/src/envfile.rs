//! The instance's `.env`, edited line by line so comments and the order of
//! everything the bootstrapper does not touch survive, and `.env.example`,
//! read as the description of every setting: its sections, the comment above
//! each key (the help text) and the example value.

use std::fs;
use std::io;
use std::path::Path;

/// A `.env` file as its lines.
#[derive(Debug, Default, Clone)]
pub struct EnvFile {
    lines: Vec<String>,
}

fn is_key(s: &str) -> bool {
    let mut b = s.bytes();
    matches!(b.next(), Some(c) if c.is_ascii_uppercase())
        && b.all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == b'_')
}

/// The key and raw value of an active `KEY=value` line (optionally prefixed
/// with `export `).
fn active_line(line: &str) -> Option<(&str, &str)> {
    let t = line.trim_start();
    let t = t.strip_prefix("export ").unwrap_or(t);
    let (k, v) = t.split_once('=')?;
    is_key(k).then_some((k, v))
}

/// The value a raw `.env` value stands for, as Docker Compose reads it:
/// single quotes literal, double quotes with backslash escapes, unquoted up
/// to an inline ` #` comment; `$$` is a literal `$` outside single quotes.
pub fn decode(raw: &str) -> String {
    let t = raw.trim();
    if let Some(rest) = t.strip_prefix('\'') {
        if let Some(end) = rest.find('\'') {
            return rest[..end].to_string();
        }
    }
    if let Some(rest) = t.strip_prefix('"') {
        let mut out = String::new();
        let mut chars = rest.chars();
        while let Some(c) = chars.next() {
            match c {
                '"' => return out.replace("$$", "$"),
                '\\' => match chars.next() {
                    Some('n') => out.push('\n'),
                    Some(o) => out.push(o),
                    None => break,
                },
                _ => out.push(c),
            }
        }
    }
    let mut cut = t.len();
    let b = t.as_bytes();
    for i in 1..b.len() {
        if b[i] == b'#' && (b[i - 1] == b' ' || b[i - 1] == b'\t') {
            cut = i;
            break;
        }
    }
    t[..cut].trim_end().replace("$$", "$")
}

/// `value` written so Compose reads it back unchanged: bare when it is
/// plain, otherwise in single quotes (no interpolation at all), and in
/// double quotes with escapes only when it contains a single quote.
pub fn encode(value: &str) -> String {
    let plain = value
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || b"-_./:@+,=*%".contains(&b));
    if plain {
        value.to_string()
    } else if !value.contains('\'') && !value.contains('\n') {
        format!("'{value}'")
    } else {
        let esc = value
            .replace('\\', "\\\\")
            .replace('"', "\\\"")
            .replace('\n', "\\n")
            .replace('$', "$$");
        format!("\"{esc}\"")
    }
}

impl EnvFile {
    pub fn parse(text: &str) -> EnvFile {
        EnvFile { lines: text.lines().map(str::to_string).collect() }
    }

    /// The file at `path`, or an empty one if there is none.
    pub fn load(path: &Path) -> io::Result<EnvFile> {
        match fs::read_to_string(path) {
            Ok(t) => Ok(EnvFile::parse(&t)),
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(EnvFile::default()),
            Err(e) => Err(e),
        }
    }

    /// The value of `key`; the last assignment wins, as in Compose.
    pub fn get(&self, key: &str) -> Option<String> {
        self.lines
            .iter()
            .rev()
            .filter_map(|l| active_line(l))
            .find(|(k, _)| *k == key)
            .map(|(_, v)| decode(v))
    }

    /// Set `key`: rewrite its (last) line in place, or append it.
    pub fn set(&mut self, key: &str, value: &str) {
        let line = format!("{key}={}", encode(value));
        let pos = self.lines.iter().rposition(|l| matches!(active_line(l), Some((k, _)) if k == key));
        match pos {
            Some(i) => {
                self.lines[i] = line;
                // Earlier assignments of the same key would only confuse a reader.
                let mut j = 0;
                self.lines.retain(|l| {
                    let keep = j >= i || !matches!(active_line(l), Some((k, _)) if k == key);
                    j += 1;
                    keep
                });
            }
            None => {
                if self.lines.last().is_some_and(|l| !l.trim().is_empty()) {
                    // Keep appended keys apart from a trailing comment block.
                    if self.lines.last().is_some_and(|l| l.trim_start().starts_with('#')) {
                        self.lines.push(String::new());
                    }
                }
                self.lines.push(line);
            }
        }
    }

    /// Remove every assignment of `key`.
    pub fn unset(&mut self, key: &str) {
        self.lines.retain(|l| !matches!(active_line(l), Some((k, _)) if k == key));
    }

    /// The keys assigned in the file, in order, each once.
    pub fn keys(&self) -> Vec<String> {
        let mut out: Vec<String> = Vec::new();
        for (k, _) in self.lines.iter().filter_map(|l| active_line(l)) {
            if !out.iter().any(|o| o == k) {
                out.push(k.to_string());
            }
        }
        out
    }

    pub fn render(&self) -> String {
        let mut s = self.lines.join("\n");
        s.push('\n');
        s
    }

    /// Write the file, readable by its owner only: it holds secrets.
    pub fn save(&self, path: &Path) -> io::Result<()> {
        crate::util::write_atomic(path, &self.render(), 0o600)
    }
}

/// One key as `.env.example` shows it.
#[derive(Debug, Clone, PartialEq)]
pub struct ExampleKey {
    pub name: String,
    /// The example value (inline comment removed).
    pub example: String,
    /// The inline comment after the value, if any.
    pub hint: String,
    /// Shown commented out: optional, nothing is set by default.
    pub optional: bool,
}

/// A run of help text and the keys it describes, under a section title.
#[derive(Debug, Clone, PartialEq)]
pub struct Group {
    pub section: String,
    pub help: String,
    pub keys: Vec<ExampleKey>,
}

/// Split a line's value part into the example value and an inline comment.
fn split_inline(v: &str) -> (String, String) {
    let b = v.as_bytes();
    for i in 1..b.len() {
        if b[i] == b'#' && (b[i - 1] == b' ' || b[i - 1] == b'\t') {
            return (v[..i].trim().to_string(), v[i + 1..].trim().to_string());
        }
    }
    (v.trim().to_string(), String::new())
}

/// The keys a line declares: `KEY=value`, `# KEY=value`, or several
/// `# A=  B=` on one line. Indented comment text (`#   KEY: …`) is prose.
fn example_keys(line: &str) -> Option<Vec<ExampleKey>> {
    let (body, optional) = match line.strip_prefix('#') {
        Some(rest) => (rest.strip_prefix(' ').unwrap_or(rest), true),
        None => (line, false),
    };
    if body.starts_with(' ') || body.starts_with('\t') {
        return None;
    }
    let (k, v) = body.split_once('=')?;
    if !is_key(k) {
        return None;
    }
    let (value, hint) = split_inline(v);
    let tokens: Vec<&str> = value.split_whitespace().collect();
    // `# A=  B=  C=`: the first key's value is empty and the rest of the line
    // is more assignments.
    let several = v.starts_with(char::is_whitespace)
        && !tokens.is_empty()
        && tokens.iter().all(|t| t.split_once('=').is_some_and(|(k, _)| is_key(k)));
    if several {
        let mut keys = vec![ExampleKey { name: k.into(), example: String::new(), hint: String::new(), optional }];
        for t in tokens {
            let (tk, tv) = t.split_once('=').unwrap_or((t, ""));
            keys.push(ExampleKey { name: tk.into(), example: tv.into(), hint: String::new(), optional });
        }
        return Some(keys);
    }
    Some(vec![ExampleKey { name: k.into(), example: value, hint, optional }])
}

/// A `# --- Title ----` line's title.
fn section_title(line: &str) -> Option<String> {
    let rest = line.strip_prefix("# ---")?;
    let t = rest.trim().trim_end_matches('-').trim();
    Some(t.to_string())
}

/// Read `.env.example` into groups. Blank lines end a group; inside a
/// comment block, help text after a key (or after a bare `#`) starts the
/// next group, so each key keeps the paragraph written above it.
pub fn parse_example(text: &str) -> Vec<Group> {
    let mut groups: Vec<Group> = Vec::new();
    let mut section = String::from("General");
    let mut help: Vec<String> = Vec::new();
    let mut keys: Vec<ExampleKey> = Vec::new();

    fn flush(groups: &mut Vec<Group>, section: &str, help: &mut Vec<String>, keys: &mut Vec<ExampleKey>) {
        while help.last().is_some_and(|l| l.is_empty()) {
            help.pop();
        }
        while help.first().is_some_and(|l| l.is_empty()) {
            help.remove(0);
        }
        if !help.is_empty() || !keys.is_empty() {
            groups.push(Group {
                section: section.to_string(),
                help: help.join("\n"),
                keys: std::mem::take(keys),
            });
        }
        help.clear();
    }

    for line in text.lines() {
        let line = line.trim_end();
        if line.trim().is_empty() {
            flush(&mut groups, &section, &mut help, &mut keys);
            continue;
        }
        if let Some(title) = section_title(line) {
            flush(&mut groups, &section, &mut help, &mut keys);
            section = title;
            continue;
        }
        if let Some(ks) = example_keys(line) {
            keys.extend(ks);
            continue;
        }
        if line == "#" {
            if !keys.is_empty() {
                flush(&mut groups, &section, &mut help, &mut keys);
            } else {
                help.push(String::new());
            }
            continue;
        }
        if let Some(text) = line.strip_prefix('#') {
            if !keys.is_empty() {
                flush(&mut groups, &section, &mut help, &mut keys);
            }
            help.push(text.strip_prefix(' ').unwrap_or(text).to_string());
        }
    }
    flush(&mut groups, &section, &mut help, &mut keys);

    // A key described twice (an active default and a commented alternative)
    // gets its field in the first group only.
    let mut seen: Vec<String> = Vec::new();
    for g in &mut groups {
        g.keys.retain(|k| {
            if seen.contains(&k.name) {
                false
            } else {
                seen.push(k.name.clone());
                true
            }
        });
    }
    groups
}

/// Whether a key holds a secret by its name: its value is never sent to the
/// page.
pub fn is_secret(key: &str) -> bool {
    const MARKS: [&str; 9] =
        ["TOKEN", "PASSWORD", "SECRET", "_KEY", "API_HASH", "_PASS", "AUTH_USERS", "CREDENTIAL", "COOKIE"];
    // Values that carry credentials under a neutral name: an
    // `x-litellm-api-key: Bearer …` header, a list of gateway URLs with
    // their tokens (docker-compose.override.example.yml).
    // A secret calendar address works without any password.
    const NAMES: [&str; 4] = ["DATABASE_URL", "ANTHROPIC_CUSTOM_HEADERS", "MESSENGER_GATEWAYS", "CALDAV_ICS_URL"];
    MARKS.iter().any(|m| key.contains(m)) || NAMES.contains(&key) || key.ends_with("_CUSTOM_HEADERS")
}

/// Whether a value carries a credential whatever its key is called: a URL
/// with a password in it, or a bearer token.
pub fn looks_secret(value: &str) -> bool {
    if value.contains("Bearer ") || value.contains("bearer ") {
        return true;
    }
    value.split("://").skip(1).any(|rest| {
        let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
        authority.rsplit_once('@').is_some_and(|(userinfo, _)| userinfo.contains(':'))
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decode_and_encode() {
        assert_eq!(decode("abc"), "abc");
        assert_eq!(decode("abc # note"), "abc");
        assert_eq!(decode("a#b"), "a#b");
        assert_eq!(decode("'$apr1$x$y'"), "$apr1$x$y");
        assert_eq!(decode("user:$$apr1$$x"), "user:$apr1$x");
        assert_eq!(decode(r#""a \"b\" $$c""#), r#"a "b" $c"#);
        for v in ["plain", "with space", "user:$apr1$ab$cd", "it's $x", "a#b c", "", "x=y"] {
            assert_eq!(decode(&encode(v)), v, "{v:?} -> {}", encode(v));
        }
    }

    #[test]
    fn edits_keep_everything_else() {
        let mut f = EnvFile::parse("# comment\nA=1\n\n# B=commented\nC='x y'\nA=2\n");
        assert_eq!(f.get("A").as_deref(), Some("2"));
        assert_eq!(f.get("B"), None);
        assert_eq!(f.get("C").as_deref(), Some("x y"));
        f.set("A", "3");
        f.set("D", "new value");
        f.unset("C");
        assert_eq!(f.render(), "# comment\n\n# B=commented\nA=3\nD='new value'\n");
        assert_eq!(f.keys(), vec!["A", "D"]);
    }

    #[test]
    fn example_lines() {
        let k = example_keys("# CLAUDE_AUTH_WARN_DAYS=3          # heads-up").unwrap();
        assert_eq!(k[0].name, "CLAUDE_AUTH_WARN_DAYS");
        assert_eq!(k[0].example, "3");
        assert_eq!(k[0].hint, "heads-up");
        assert!(k[0].optional);
        let k = example_keys("# CLAUDE_OAUTH_AUTHORIZE_URL=  CLAUDE_OAUTH_TOKEN_URL=  CLAUDE_OAUTH_REDIRECT_URI=").unwrap();
        let names: Vec<&str> = k.iter().map(|k| k.name.as_str()).collect();
        assert_eq!(names, ["CLAUDE_OAUTH_AUTHORIZE_URL", "CLAUDE_OAUTH_TOKEN_URL", "CLAUDE_OAUTH_REDIRECT_URI"]);
        let k = example_keys("COMPOSE_PROFILES=edge,forge").unwrap();
        assert!(!k[0].optional);
        assert_eq!(k[0].example, "edge,forge");
        assert!(example_keys("#   TELEGRAM_API_ID / TELEGRAM_API_HASH: your").is_none());
        assert!(example_keys("#   RETINUE_TRIAGE_MIGRATION=off   hold the boot run").is_none());
        let k = example_keys(r#"# PIPER_MODEL_MAP={"en":"en_US-lessac-medium","de":"de_DE-thorsten-high"}"#).unwrap();
        assert_eq!(k.len(), 1);
    }

    #[test]
    fn the_shipped_example_parses() {
        let groups = parse_example(include_str!("../../.env.example"));
        let find = |name: &str| {
            groups.iter().find(|g| g.keys.iter().any(|k| k.name == name)).cloned()
        };
        let g = find("COMPOSE_PROFILES").expect("COMPOSE_PROFILES");
        assert!(g.section.contains("edge"), "{}", g.section);
        assert!(g.help.contains("Traefik"));
        let g = find("RETINUE_DOMAIN").expect("RETINUE_DOMAIN");
        assert!(g.help.contains("nip.io"), "{}", g.help);
        assert!(find("SIGNAL_ACCOUNT").is_some());
        assert!(find("TELEGRAM_API_HASH").is_some());
        // Each key has one field.
        let mut all: Vec<&str> = groups.iter().flat_map(|g| g.keys.iter().map(|k| k.name.as_str())).collect();
        let n = all.len();
        all.sort();
        all.dedup();
        assert_eq!(all.len(), n);
        assert!(n > 100, "only {n} keys");
    }

    #[test]
    fn secrets() {
        for k in ["UPDATER_TOKEN", "LITELLM_DB_PASSWORD", "OPENROUTER_API_KEY", "TELEGRAM_API_HASH",
                  "TRAEFIK_BASIC_AUTH_USERS", "CALDAV_PASSWORD"] {
            assert!(is_secret(k), "{k}");
        }
        for k in ["RETINUE_DOMAIN", "SIGNAL_ACCOUNT", "COMPOSE_PROFILES"] {
            assert!(!is_secret(k), "{k}");
        }
        for k in ["ANTHROPIC_CUSTOM_HEADERS", "MESSENGER_GATEWAYS", "CALDAV_ICS_URL"] {
            assert!(is_secret(k), "{k}");
        }
        assert!(looks_secret("x-litellm-api-key: Bearer sk-1"));
        assert!(looks_secret("postgresql://litellm:pw@litellm-db:5432/litellm"));
        assert!(looks_secret("signal=http://signal-gateway:8080?x, mail=https://u:t@mail:1"));
        assert!(!looks_secret("https://git.example.org/a/b.git"));
        assert!(!looks_secret("http://user@host/x"));
    }
}
