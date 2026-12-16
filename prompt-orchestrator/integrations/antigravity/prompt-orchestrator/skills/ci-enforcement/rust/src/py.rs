//! The helpers reproduce the Python string behaviour that the checker relies on.
//!
//! Python measures strings in code points, splits lines on more separators than Rust and
//! defines whitespace and digits through the Unicode database. The doc comment of a helper
//! names the Python function that the helper mirrors.

use regex::Regex;
use std::sync::LazyLock;

/// Mirrors `str.isspace()` for one character.
pub fn is_space(c: char) -> bool {
    matches!(c,
        '\t' | '\n' | '\x0b' | '\x0c' | '\r' | '\x1c'..='\x1f' | ' ' | '\u{85}' | '\u{a0}' | '\u{1680}'
        | '\u{2000}'..='\u{200a}' | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}')
}

/// Mirrors `str.strip()` with no argument.
pub fn strip(s: &str) -> &str {
    s.trim_matches(is_space)
}

/// Mirrors `str.lstrip()` with no argument.
pub fn lstrip(s: &str) -> &str {
    s.trim_start_matches(is_space)
}

/// Mirrors `str.rstrip()` with no argument.
pub fn strip_end(s: &str) -> &str {
    s.trim_end_matches(is_space)
}

/// Mirrors `str.split()` with no argument and returns the non-empty runs between whitespace characters.
pub fn split_words(s: &str) -> Vec<&str> {
    s.split(is_space).filter(|part| !part.is_empty()).collect()
}

/// Mirrors `str.splitlines()`. The line boundaries are `\n`, `\r`, `\r\n`, `\v`, `\f`, `\x1c` to `\x1e`,
/// `\x85`, U+2028 and U+2029. The final boundary adds no empty line.
pub fn splitlines(s: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    let mut iter = s.char_indices().peekable();
    while let Some((i, c)) = iter.next() {
        if matches!(
            c,
            '\n' | '\r' | '\x0b' | '\x0c' | '\x1c' | '\x1d' | '\x1e' | '\u{85}' | '\u{2028}' | '\u{2029}'
        ) {
            out.push(&s[start..i]);
            let mut end = i + c.len_utf8();
            if c == '\r' && s[end..].starts_with('\n') {
                iter.next();
                end += 1;
            }
            start = end;
        }
    }
    if start < s.len() {
        out.push(&s[start..]);
    }
    out
}

/// Mirrors the universal newlines of text mode. `Path.read_text()`, `sys.stdin.read()` and `subprocess`
/// in text mode turn `\r\n` and a lone `\r` into `\n`.
pub fn universal_newlines(s: &str) -> String {
    if !s.contains('\r') {
        return s.to_string();
    }
    s.replace("\r\n", "\n").replace('\r', "\n")
}

/// Mirrors `bytes.decode("utf-8", errors="replace")`.
pub fn decode(bytes: &[u8]) -> String {
    String::from_utf8_lossy(bytes).into_owned()
}

/// Mirrors `str.strip(chars)`.
pub fn strip_chars<'a>(s: &'a str, chars: &str) -> &'a str {
    s.trim_matches(|c| chars.contains(c))
}

/// Mirrors `str.lstrip(chars)`.
pub fn lstrip_chars<'a>(s: &'a str, chars: &str) -> &'a str {
    s.trim_start_matches(|c| chars.contains(c))
}

/// Mirrors `text[:n]`, counted in code points.
pub fn head_chars(s: &str, n: usize) -> &str {
    match s.char_indices().nth(n) {
        Some((i, _)) => &s[..i],
        None => s,
    }
}

/// Returns the byte offset `n` code points before `pos`, or the start of the string.
pub fn back_chars(s: &str, pos: usize, n: usize) -> usize {
    let mut at = pos;
    for (i, _) in s[..pos].char_indices().rev().take(n) {
        at = i;
    }
    at
}

/// Returns the byte offset `n` code points after `pos`, or the end of the string.
pub fn forward_chars(s: &str, pos: usize, n: usize) -> usize {
    match s[pos..].char_indices().nth(n) {
        Some((i, _)) => pos + i,
        None => s.len(),
    }
}

/// Mirrors `str.isdigit()` for one character. The class holds the decimal digits and the digit-type
/// characters (superscripts, subscripts and enclosed digits).
pub fn is_digit(c: char) -> bool {
    if c.is_ascii() {
        return c.is_ascii_digit();
    }
    static DECIMAL: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^\p{Nd}$").unwrap());
    let mut buf = [0u8; 4];
    DECIMAL.is_match(c.encode_utf8(&mut buf)) || DIGIT_TYPE.iter().any(|&(lo, hi)| (lo..=hi).contains(&(c as u32)))
}

/// The code points that Python reports as digits and that the Unicode decimal category lacks.
/// The list comes from Python 3.13 with the filter `c.isdigit() and not c.isdecimal()`.
const DIGIT_TYPE: &[(u32, u32)] = &[
    (0xb2, 0xb3),
    (0xb9, 0xb9),
    (0x1369, 0x1371),
    (0x19da, 0x19da),
    (0x2070, 0x2070),
    (0x2074, 0x2079),
    (0x2080, 0x2089),
    (0x2460, 0x2468),
    (0x2474, 0x247c),
    (0x2488, 0x2490),
    (0x24ea, 0x24ea),
    (0x24f5, 0x24fd),
    (0x24ff, 0x24ff),
    (0x2776, 0x277e),
    (0x2780, 0x2788),
    (0x278a, 0x2792),
    (0x10a40, 0x10a43),
    (0x10e60, 0x10e68),
    (0x11052, 0x1105a),
    (0x1f100, 0x1f10a),
];

/// Mirrors `repr(str)`.
pub fn repr(s: &str) -> String {
    static NONPRINT: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[\p{C}\p{Z}]$").unwrap());
    let quote = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::with_capacity(s.len() + 2);
    out.push(quote);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c => {
                let mut buf = [0u8; 4];
                if c == ' ' || !NONPRINT.is_match(c.encode_utf8(&mut buf)) {
                    out.push(c);
                } else if (c as u32) < 0x100 {
                    out.push_str(&format!("\\x{:02x}", c as u32));
                } else if (c as u32) < 0x10000 {
                    out.push_str(&format!("\\u{:04x}", c as u32));
                } else {
                    out.push_str(&format!("\\U{:08x}", c as u32));
                }
            }
        }
    }
    out.push(quote);
    out
}

/// Mirrors `fnmatch.fnmatch(name, pattern)` on a POSIX path. The star matches a run of characters and includes the slash.
pub fn fnmatch(name: &str, pattern: &str) -> bool {
    let chars: Vec<char> = pattern.chars().collect();
    let mut re = String::from("(?s)^");
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        i += 1;
        match c {
            '*' => re.push_str(".*"),
            '?' => re.push('.'),
            '[' => {
                let mut j = i;
                if j < chars.len() && chars[j] == '!' {
                    j += 1;
                }
                if j < chars.len() && chars[j] == ']' {
                    j += 1;
                }
                while j < chars.len() && chars[j] != ']' {
                    j += 1;
                }
                if j >= chars.len() {
                    re.push_str("\\[");
                } else {
                    let mut stuff: String = chars[i..j].iter().collect();
                    stuff = stuff.replace('\\', "\\\\");
                    let negate = stuff.starts_with('!');
                    if negate {
                        stuff = format!("^{}", &stuff[1..]);
                    } else if stuff.starts_with('^') || stuff.starts_with('[') {
                        stuff = format!("\\{stuff}");
                    }
                    re.push('[');
                    re.push_str(&stuff.replace('[', "\\["));
                    re.push(']');
                    i = j + 1;
                }
            }
            c => re.push_str(&regex::escape(&c.to_string())),
        }
    }
    re.push_str("\\z");
    Regex::new(&re).map(|r| r.is_match(name)).unwrap_or(false)
}

/// Mirrors `Path(name).suffix.lower()` for Python 3.13.
pub fn suffix_lower(path: &str) -> String {
    let name = path.rsplit('/').next().unwrap_or("");
    match name.rfind('.') {
        Some(i) if i > 0 && i < name.len() - 1 => name[i..].to_lowercase(),
        _ => String::new(),
    }
}
