//! The test compares the character classes with Python for the assigned code points. The test
//! covers the space, digit and word classes, the printable test behind `repr` and the
//! case-insensitive match of the ASCII letters.
//!
//! Python ships an older Unicode table than the Rust crates. The test skips the code points that
//! Python leaves unassigned, so a character that only the newer table knows cannot fail the run.
//! The port classifies such a character by the Rust table until Python catches up.

use prose_check::{py, pyre};
use std::collections::HashSet;
use std::process::Command;

const SCRIPT: &str = r#"
import json, re, sys, unicodedata
chars = [chr(c) for c in range(0x110000) if not 0xD800 <= c <= 0xDFFF and unicodedata.category(chr(c)) != "Cn"]
text = "".join(chars)
word = re.compile(r"\w")
digit = re.compile(r"\d")
out = {
    "text": text,
    "space": [i for i, c in enumerate(chars) if c.isspace()],
    "isdigit": [i for i, c in enumerate(chars) if c.isdigit()],
    "word": [i for i, c in enumerate(chars) if word.match(c)],
    "redigit": [i for i, c in enumerate(chars) if digit.match(c)],
    "repr": repr(text),
    "casei": {},
}
for letter in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ":
    out["casei"][letter] = [m.start() for m in re.finditer(letter, text, re.IGNORECASE)]
    out["casei"]["[" + letter + "]"] = [m.start() for m in re.finditer("[" + letter + "]", text, re.IGNORECASE)]
out["casei"]["[a-z]"] = [m.start() for m in re.finditer("[a-z]", text, re.IGNORECASE)]
out["casei"]["[A-Z]"] = [m.start() for m in re.finditer("[A-Z]", text, re.IGNORECASE)]
sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
"#;

fn python_data() -> serde_json::Value {
    let python = std::env::var("PYTHON").unwrap_or_else(|_| "python3".to_string());
    let out = Command::new(python)
        .args(["-B", "-c", SCRIPT])
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .output()
        .expect("python runs");
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
    serde_json::from_slice(&out.stdout).unwrap()
}

fn indexes(value: &serde_json::Value) -> HashSet<usize> {
    value
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_u64().unwrap() as usize)
        .collect()
}

fn compare(name: &str, chars: &[char], expected: &HashSet<usize>, actual: impl Fn(char) -> bool) {
    let wrong: Vec<String> = chars
        .iter()
        .enumerate()
        .filter(|(i, c)| expected.contains(i) != actual(**c))
        .take(8)
        .map(|(_, c)| format!("U+{:04X}", *c as u32))
        .collect();
    assert!(wrong.is_empty(), "{name} differs from Python for {wrong:?}");
}

#[test]
fn character_classes_match_python() {
    let data = python_data();
    let text = data["text"].as_str().unwrap();
    let chars: Vec<char> = text.chars().collect();
    compare("isspace", &chars, &indexes(&data["space"]), py::is_space);
    compare("isdigit", &chars, &indexes(&data["isdigit"]), py::is_digit);
    let word = pyre::Re::new(r"\w", 0);
    compare("\\w", &chars, &indexes(&data["word"]), |c| {
        word.is_match(&c.to_string())
    });
    let digit = pyre::Re::new(r"\d", 0);
    compare("\\d", &chars, &indexes(&data["redigit"]), |c| {
        digit.is_match(&c.to_string())
    });
    assert_eq!(
        py::repr(text),
        data["repr"].as_str().unwrap(),
        "repr differs from Python"
    );
}

#[test]
fn the_fast_path_applies_only_where_rust_and_python_agree() {
    let data = python_data();
    let text = data["text"].as_str().unwrap();
    let chars: Vec<char> = text.chars().collect();
    let python_word = indexes(&data["word"]);
    let python_space = indexes(&data["space"]);
    let rust_word = regex::Regex::new(r"^\w$").unwrap();
    let rust_space = regex::Regex::new(r"^\s$").unwrap();
    let mut disagree = 0;
    for (i, c) in chars.iter().enumerate() {
        let s = c.to_string();
        let same =
            rust_word.is_match(&s) == python_word.contains(&i) && rust_space.is_match(&s) == python_space.contains(&i);
        if !same {
            disagree += 1;
            assert!(
                pyre::needs_python_classes(&s),
                "U+{:04X} differs in Rust but takes the fast path",
                *c as u32
            );
        }
    }
    assert!(
        disagree > 0,
        "the Rust and Python classes are expected to differ for some characters"
    );
}

#[test]
fn case_insensitive_letters_match_python() {
    let data = python_data();
    let text = data["text"].as_str().unwrap();
    let byte_to_index: Vec<usize> = {
        let mut map = vec![0; text.len() + 1];
        for (i, (b, _)) in text.char_indices().enumerate() {
            map[b] = i;
        }
        map
    };
    for (pattern, expected) in data["casei"].as_object().unwrap() {
        let re = pyre::Re::new(pattern, pyre::IGNORECASE);
        let found: HashSet<usize> = re.find_iter(text).iter().map(|m| byte_to_index[m.start()]).collect();
        let expected = indexes(expected);
        let mut extra: Vec<usize> = found.difference(&expected).copied().collect();
        let mut missing: Vec<usize> = expected.difference(&found).copied().collect();
        extra.sort();
        missing.sort();
        let show = |v: &[usize]| -> Vec<String> {
            let chars: Vec<char> = text.chars().collect();
            v.iter()
                .take(6)
                .map(|i| format!("U+{:04X}", chars[*i] as u32))
                .collect()
        };
        assert!(
            extra.is_empty() && missing.is_empty(),
            "{pattern}: rust-only {:?}, python-only {:?}",
            show(&extra),
            show(&missing)
        );
    }
}
