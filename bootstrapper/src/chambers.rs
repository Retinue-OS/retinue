//! The instance's `chambers.json`: which chambers the entrypoint mounts.
//! Entries are kept as JSON objects, so fields this tool does not know about
//! survive an edit.

use serde_json::{json, Map, Value};
use std::fs;
use std::io;
use std::path::Path;

/// The manifest at `path`, or an empty one if there is none.
pub fn load(path: &Path) -> Result<Value, String> {
    match fs::read_to_string(path) {
        Ok(t) => {
            let v: Value = serde_json::from_str(&t).map_err(|e| format!("{}: {e}", path.display()))?;
            if !v.get("chambers").is_some_and(Value::is_array) {
                return Err(format!("{}: no \"chambers\" list", path.display()));
            }
            Ok(v)
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(json!({ "chambers": [] })),
        Err(e) => Err(format!("{}: {e}", path.display())),
    }
}

pub fn save(path: &Path, doc: &Value) -> Result<(), String> {
    let mut text = serde_json::to_string_pretty(doc).map_err(|e| e.to_string())?;
    text.push('\n');
    crate::util::write_atomic(path, &text, 0o644).map_err(|e| format!("{}: {e}", path.display()))
}

/// A name the entrypoint can mount: it becomes a directory under
/// /workspace/chambers and a Forgejo repository name.
pub fn validate_name(name: &str) -> Result<(), String> {
    let ok = !name.is_empty()
        && name.len() <= 64
        && name.bytes().next().is_some_and(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
        && name.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_' || b == b'.')
        && !name.ends_with(".git");
    if !ok {
        return Err("a chamber name is lowercase letters, digits, '-', '_' and '.', starting with a letter or digit".into());
    }
    if name == "inbox" {
        return Err("'inbox' is the letterbox".into());
    }
    Ok(())
}

fn entries(doc: &mut Value) -> &mut Vec<Value> {
    if !doc.get("chambers").is_some_and(Value::is_array) {
        doc["chambers"] = json!([]);
    }
    doc["chambers"].as_array_mut().expect("chambers is an array")
}

/// Find an entry by name.
pub fn get<'a>(doc: &'a Value, name: &str) -> Option<&'a Value> {
    doc.get("chambers")?.as_array()?.iter().find(|c| c.get("name").and_then(Value::as_str) == Some(name))
}

/// Add an entry, or update the one with the same name. Fields given as
/// empty strings are removed; fields not given are kept.
pub fn upsert(doc: &mut Value, fields: &Map<String, Value>) -> Result<(), String> {
    let name = fields.get("name").and_then(Value::as_str).unwrap_or("").to_string();
    validate_name(&name)?;
    for (k, v) in fields {
        match k.as_str() {
            "name" => {}
            "url" | "url_env" | "path" | "contacts" => {
                if !v.is_string() {
                    return Err(format!("{k} must be text"));
                }
            }
            _ => return Err(format!("unknown field {k}")),
        }
    }
    if let Some(env) = fields.get("url_env").and_then(Value::as_str).filter(|s| !s.is_empty()) {
        let valid = env.bytes().next().is_some_and(|b| b.is_ascii_uppercase())
            && env.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_');
        if !valid {
            return Err("url_env names an environment variable (A-Z, 0-9, _)".into());
        }
    }
    if let Some(path) = fields.get("path").and_then(Value::as_str).filter(|s| !s.is_empty()) {
        if path.starts_with('/') || path.split('/').any(|p| p == "..") {
            return Err("path is relative to the Retinue checkout and stays inside it".into());
        }
    }
    let list = entries(doc);
    let idx = list.iter().position(|c| c.get("name").and_then(Value::as_str) == Some(name.as_str()));
    let mut entry = match idx {
        Some(i) => list[i].as_object().cloned().unwrap_or_default(),
        None => Map::new(),
    };
    entry.insert("name".into(), Value::String(name.clone()));
    for (k, v) in fields {
        if k == "name" {
            continue;
        }
        if v.as_str() == Some("") {
            entry.remove(k);
        } else {
            entry.insert(k.clone(), v.clone());
        }
    }
    let sources = ["url", "url_env", "path"].iter().filter(|k| entry.contains_key(**k)).count();
    if entry.contains_key("path") && sources > 1 {
        return Err("a chamber comes from a path or from a URL, not both".into());
    }
    match idx {
        Some(i) => list[i] = Value::Object(entry),
        None => list.push(Value::Object(entry)),
    }
    Ok(())
}

/// Remove the entry; false if there was none.
/// The variables the entries name in `url_env`, sorted, without repeats.
pub fn url_envs(doc: &Value) -> Vec<String> {
    let mut v: Vec<String> = doc["chambers"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|e| e.get("url_env").and_then(Value::as_str))
        .filter(|s| !s.is_empty())
        .map(String::from)
        .collect();
    v.sort();
    v.dedup();
    v
}

pub fn remove(doc: &mut Value, name: &str) -> bool {
    let list = entries(doc);
    let before = list.len();
    list.retain(|c| c.get("name").and_then(Value::as_str) != Some(name));
    list.len() != before
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fields(v: Value) -> Map<String, Value> {
        v.as_object().unwrap().clone()
    }

    #[test]
    fn names() {
        for ok in ["life", "my-chamber", "c2", "a.b_c"] {
            assert!(validate_name(ok).is_ok(), "{ok}");
        }
        for bad in ["", "Life", "-x", ".x", "_generated", "inbox", "a/b", "x.git", "a b"] {
            assert!(validate_name(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn add_update_remove() {
        let mut doc = json!({"chambers": [{"name": "a", "path": "examples/a", "extra": 1}]});
        upsert(&mut doc, &fields(json!({"name": "b", "url": "https://example.org/b.git"}))).unwrap();
        upsert(&mut doc, &fields(json!({"name": "a", "contacts": "people"}))).unwrap();
        let a = get(&doc, "a").unwrap();
        assert_eq!(a["extra"], 1, "unknown fields survive");
        assert_eq!(a["contacts"], "people");
        upsert(&mut doc, &fields(json!({"name": "a", "contacts": ""}))).unwrap();
        assert!(get(&doc, "a").unwrap().get("contacts").is_none());
        assert!(upsert(&mut doc, &fields(json!({"name": "a", "url": "x"}))).is_err());
        assert!(upsert(&mut doc, &fields(json!({"name": "c", "path": "../etc"}))).is_err());
        assert!(upsert(&mut doc, &fields(json!({"name": "c", "url_env": "lower"}))).is_err());
        assert!(remove(&mut doc, "b"));
        assert!(!remove(&mut doc, "b"));
        assert_eq!(doc["chambers"].as_array().unwrap().len(), 1);
    }
}
