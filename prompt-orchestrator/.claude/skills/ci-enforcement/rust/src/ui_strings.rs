//! The module ports ui_strings.py and extracts the user-facing strings of locale files and UI templates.
//!
//! The path of a locale file, a template, or a TOML or script file qualifies when the path lies under a
//! locale-like folder or under a folder that `ui_paths` names in the nearest `.harness.toml`.
//! folder or under a folder named by `ui_paths` in the nearest `.harness.toml`.

use crate::py;
use crate::pyre::{Re, IGNORECASE};
use std::path::PathBuf;
use std::sync::{LazyLock, OnceLock};

static UI_PATH: LazyLock<Re> = LazyLock::new(|| {
    Re::new(
        r"(^|/)(locales?|i18n|l10n|lang|languages|messages|strings|translations|copy)(/|\.|$)",
        IGNORECASE,
    )
});
const LOCALE_SUFFIXES: &[&str] = &[".json", ".yml", ".yaml", ".properties", ".toml"];
const TEMPLATE_SUFFIXES: &[&str] = &[".tsx", ".jsx", ".vue", ".svelte", ".html", ".htm"];
const SCRIPT_SUFFIXES: &[&str] = &[".js", ".ts", ".mjs", ".cjs", ".rs"];
const MIN_WORDS: usize = 3;

static TEXT_NODE: LazyLock<Re> = LazyLock::new(|| Re::new(r">\s*([^<>{}\n]{12,}?)\s*<", 0));
static ATTRIBUTE: LazyLock<Re> = LazyLock::new(|| {
    Re::new(
        r#"\b(?:aria-label|title|placeholder|alt|label|description|helperText|tooltip)\s*=\s*["']([^"']{8,})["']"#,
        0,
    )
});
static LITERAL: LazyLock<Re> = LazyLock::new(|| Re::new(r#"(["'`])((?:(?!\1)[^\\\n]|\\.){12,}?)\1"#, 0));
static RUST_LITERAL: LazyLock<Re> = LazyLock::new(|| Re::new(r#"r(#*)"(.*?)"\1|"((?:[^"\\\n]|\\.)*)""#, 0));
static PLACEHOLDER: LazyLock<Re> = LazyLock::new(|| Re::new(r"\{[^{}]*\}|\\[nrt]", 0));
static YAML_VALUE: LazyLock<Re> =
    LazyLock::new(|| Re::new(r#"^\s*(?:-\s+)?[\w.\-"']+\s*[:=]\s*(?:["'](.*)["']|([^#\n]+?))\s*$"#, 0));
static COPY_REJECT: LazyLock<Re> = LazyLock::new(|| Re::new(r"[{}<>$]|://|\\|^\s*[./#@]", 0));
static UPPER: LazyLock<Re> = LazyLock::new(|| Re::new(r"[A-Z]", 0));
static PUNCT: LazyLock<Re> = LazyLock::new(|| Re::new(r"[.,!?;]", 0));

/// `configured_paths` reads the folders that `ui_paths` names in the nearest `.harness.toml` at or above
/// the working directory. The process computes the answer once.
fn configured_paths() -> &'static Vec<String> {
    static PATHS: OnceLock<Vec<String>> = OnceLock::new();
    PATHS.get_or_init(|| {
        let cwd = std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
        for folder in cwd.ancestors() {
            let config = folder.join(".harness.toml");
            if config.is_file() {
                let Ok(bytes) = std::fs::read(&config) else {
                    return Vec::new();
                };
                let Ok(table) = py::decode(&bytes).parse::<toml::Table>() else {
                    return Vec::new();
                };
                return table
                    .get("ui_paths")
                    .and_then(|v| v.as_array())
                    .map(|items| {
                        items
                            .iter()
                            .filter_map(|v| v.as_str())
                            .map(|p| p.replace('\\', "/"))
                            .collect()
                    })
                    .unwrap_or_default();
            }
        }
        Vec::new()
    })
}

/// `applies` tells whether the path holds user-facing strings.
pub fn applies(path: &str) -> bool {
    let suffix = py::suffix_lower(path);
    if TEMPLATE_SUFFIXES.contains(&suffix.as_str()) {
        return true;
    }
    let posix = path.replace('\\', "/");
    if !LOCALE_SUFFIXES.contains(&suffix.as_str()) && !SCRIPT_SUFFIXES.contains(&suffix.as_str()) {
        return false;
    }
    UI_PATH.is_match(&posix)
        || configured_paths()
            .iter()
            .any(|p| posix.starts_with(p.as_str()) || posix.contains(&format!("/{p}")))
}

/// `looks_like_copy` keeps sentences and phrases and drops class lists, selectors, paths and identifiers.
pub fn looks_like_copy(text: &str) -> bool {
    if py::split_words(text).len() < MIN_WORDS || COPY_REJECT.is_match(text) {
        return false;
    }
    UPPER.is_match(text) || PUNCT.is_match(text)
}

/// `locate` returns the one-based number of the first line from `start` that holds the first 24
/// characters of the needle, or `start + 1`.
fn locate(lines: &[&str], needle: &str, start: usize) -> usize {
    let probe = py::head_chars(needle, 24);
    for (i, line) in lines.iter().enumerate().skip(start) {
        if line.contains(probe) {
            return i + 1;
        }
    }
    start + 1
}

fn walk_json(node: &serde_json::Value, out: &mut Vec<String>) {
    match node {
        serde_json::Value::String(s) => out.push(s.clone()),
        serde_json::Value::Object(map) => map.values().for_each(|v| walk_json(v, out)),
        serde_json::Value::Array(items) => items.iter().for_each(|v| walk_json(v, out)),
        _ => {}
    }
}

fn walk_toml(node: &toml::Value, out: &mut Vec<String>) {
    match node {
        toml::Value::String(s) => out.push(s.clone()),
        toml::Value::Table(map) => map.values().for_each(|v| walk_toml(v, out)),
        toml::Value::Array(items) => items.iter().for_each(|v| walk_toml(v, out)),
        _ => {}
    }
}

fn located(lines: &[&str], strings: Vec<String>) -> Vec<(usize, String)> {
    let mut cursor = 0;
    let mut found = Vec::new();
    for value in strings {
        if looks_like_copy(&value) {
            let number = locate(lines, &value, cursor);
            cursor = number - 1;
            found.push((number, value));
        }
    }
    found
}

/// `extract` returns the line number and the text of the strings in one file.
pub fn extract(path: &str, text: &str) -> Vec<(usize, String)> {
    let suffix = py::suffix_lower(path);
    let lines = py::splitlines(text);
    if suffix == ".toml" {
        let Ok(table) = text.parse::<toml::Table>() else {
            return Vec::new();
        };
        let mut strings = Vec::new();
        walk_toml(&toml::Value::Table(table), &mut strings);
        return located(&lines, strings);
    }
    if suffix == ".json" {
        let Ok(value) = serde_json::from_str::<serde_json::Value>(text) else {
            return Vec::new();
        };
        let mut strings = Vec::new();
        walk_json(&value, &mut strings);
        return located(&lines, strings);
    }
    let mut found = Vec::new();
    for (index, line) in lines.iter().enumerate() {
        let number = index + 1;
        if matches!(suffix.as_str(), ".yml" | ".yaml" | ".properties") {
            if let Some(caps) = YAML_VALUE.captures(line) {
                let value = match caps.text(1) {
                    Some(v) if !v.is_empty() => v,
                    _ => caps.text(2).unwrap_or(""),
                };
                let value = py::strip(value);
                if !value.is_empty() && looks_like_copy(value) {
                    found.push((number, value.to_string()));
                }
            }
            continue;
        }
        if suffix == ".rs" {
            if py::lstrip(line).starts_with("//") {
                continue;
            }
            for caps in RUST_LITERAL.captures_iter(line) {
                let raw = match caps.text(2) {
                    Some(v) => v,
                    None => caps.text(3).unwrap_or(""),
                };
                let value = PLACEHOLDER.replace_all(raw, |_| "X".to_string());
                let value = py::strip(&value);
                if looks_like_copy(value) {
                    found.push((number, value.to_string()));
                }
            }
            continue;
        }
        let mut candidates: Vec<String> = Vec::new();
        for c in TEXT_NODE.captures_iter(line) {
            candidates.push(c.text(1).unwrap_or("").to_string());
        }
        for c in ATTRIBUTE.captures_iter(line) {
            candidates.push(c.text(1).unwrap_or("").to_string());
        }
        for c in LITERAL.captures_iter(line) {
            candidates.push(c.text(2).unwrap_or("").to_string());
        }
        for value in candidates {
            if looks_like_copy(&value) {
                found.push((number, py::strip(&value).to_string()));
            }
        }
    }
    found
}
