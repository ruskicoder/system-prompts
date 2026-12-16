//! The module runs Python regular expressions on top of fancy-regex.
//!
//! The patterns in addendum_a.py, banned_phrase_scan.py, draft_scan.py and check.py use
//! lookaround, backreferences and the Python meaning of `\w`, `\s` and `\b`. Python defines a
//! word character as a letter, a number or an underscore, and defines a space as `str.isspace()`.
//! The Rust engines define the two classes through other Unicode properties. For a text with no
//! character on which the definitions differ, the pattern runs unchanged. For other text,
//! `translate` rewrites `\w`, `\W`, `\s`, `\S`, `\b` and `\B` into explicit classes.
//! text, `translate` rewrites `\w`, `\W`, `\s`, `\S`, `\b` and `\B` into explicit classes.

use fancy_regex::{Match, Regex as Fancy, RegexBuilder};
use regex::Regex;
use std::sync::{LazyLock, OnceLock};

pub const IGNORECASE: u8 = 1;
pub const MULTILINE: u8 = 2;
pub const DOTALL: u8 = 4;

const WORD: &str = r"[\p{L}\p{N}_]";

/// The characters on which the Rust word and space definitions differ from Python.
static DIFFERS: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"[\w--[\p{L}\p{N}_]]|[[\p{L}\p{N}_]--\w]|[\x1c-\x1f]").unwrap());

pub fn needs_python_classes(hay: &str) -> bool {
    if hay.is_ascii() {
        return hay.bytes().any(|b| (0x1c..=0x1f).contains(&b));
    }
    DIFFERS.is_match(hay)
}

/// Returns true when the body of a character class covers an ASCII `i` or `I`, as a single character
/// or inside a range. The body holds the characters between the brackets in the Python source.
fn class_covers_i(body: &[char]) -> bool {
    let mut k = 0;
    while k < body.len() {
        if body[k] == '\\' {
            k += 2;
            continue;
        }
        if k + 2 < body.len() && body[k + 1] == '-' && body[k + 2] != '\\' {
            let (lo, hi) = (body[k], body[k + 2]);
            if (lo <= 'i' && 'i' <= hi) || (lo <= 'I' && 'I' <= hi) {
                return true;
            }
            k += 3;
            continue;
        }
        if body[k] == 'i' || body[k] == 'I' {
            return true;
        }
        k += 1;
    }
    false
}

/// Rewrites a Python pattern into the dialect of fancy-regex.
///
/// With `explicit` set, the word and space classes use the Python definitions. With `casei` set,
/// the letter `i` also matches the dotted capital and the dotless small letter. Python folds the
/// two letters onto `i` under IGNORECASE, and the Rust case tables do not.
pub fn translate(pattern: &str, explicit: bool, casei: bool) -> String {
    let chars: Vec<char> = pattern.chars().collect();
    let mut out = String::with_capacity(pattern.len() + 16);
    let mut in_class = false;
    let mut class_start = 0;
    let mut class_body: Vec<char> = Vec::new();
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        if c == '\\' && i + 1 < chars.len() {
            let next = chars[i + 1];
            i += 2;
            if in_class {
                class_body.push('\\');
                class_body.push(next);
            }
            match next {
                'Z' => out.push_str(r"\z"),
                'w' if explicit => out.push_str(if in_class { r"\p{L}\p{N}_" } else { WORD }),
                's' if explicit => out.push_str(if in_class { r"\s\x1c-\x1f" } else { r"[\s\x1c-\x1f]" }),
                'W' if explicit && !in_class => out.push_str(r"[^\p{L}\p{N}_]"),
                'S' if explicit && !in_class => out.push_str(r"[^\s\x1c-\x1f]"),
                'b' if explicit && !in_class => {
                    out.push_str(&format!("(?:(?<={WORD})(?!{WORD})|(?<!{WORD})(?={WORD}))"));
                }
                'B' if explicit && !in_class => {
                    out.push_str(&format!("(?:(?<={WORD})(?={WORD})|(?<!{WORD})(?!{WORD}))"));
                }
                _ => {
                    out.push('\\');
                    out.push(next);
                }
            }
            continue;
        }
        if in_class {
            if c == ']' {
                in_class = false;
                if casei && class_covers_i(&class_body) {
                    out.insert_str(class_start, "\u{131}\u{130}");
                }
            } else {
                class_body.push(c);
                if matches!(c, '[' | '&' | '~') {
                    out.push('\\');
                }
            }
            out.push(c);
            i += 1;
            continue;
        }
        if c == '[' {
            in_class = true;
            class_body.clear();
            out.push(c);
            i += 1;
            if chars.get(i) == Some(&'^') {
                out.push('^');
                i += 1;
            }
            class_start = out.len();
            if chars.get(i) == Some(&']') {
                out.push_str("\\]");
                class_body.push(']');
                i += 1;
            }
            continue;
        }
        if c == '('
            && chars.get(i + 1) == Some(&'?')
            && chars.get(i + 2).is_some_and(|f| f.is_ascii_alphabetic() || *f == '-')
        {
            // Copy an inline flag group such as (?i) or (?im) unchanged.
            while i < chars.len() && chars[i] != ')' && chars[i] != ':' {
                out.push(chars[i]);
                i += 1;
            }
            continue;
        }
        if casei && (c == 'i' || c == 'I') {
            out.push_str("[iI\u{131}\u{130}]");
            i += 1;
            continue;
        }
        out.push(c);
        i += 1;
    }
    out
}

fn build(pattern: &str, flags: u8, explicit: bool) -> Fancy {
    let mut prefix = String::new();
    if flags & IGNORECASE != 0 {
        prefix.push('i');
    }
    if flags & MULTILINE != 0 {
        prefix.push('m');
    }
    if flags & DOTALL != 0 {
        prefix.push('s');
    }
    let body = translate(pattern, explicit, flags & IGNORECASE != 0);
    let source = if prefix.is_empty() {
        body
    } else {
        format!("(?{prefix}){body}")
    };
    RegexBuilder::new(&source)
        .backtrack_limit(500_000_000)
        .build()
        .unwrap_or_else(|e| panic!("pattern {pattern:?} does not compile: {e}"))
}

/// The compiled form of a Python pattern.
pub struct Re {
    pattern: String,
    flags: u8,
    plain: Fancy,
    explicit: OnceLock<Fancy>,
}

pub struct Caps<'h> {
    inner: fancy_regex::Captures<'h, str>,
}

impl<'h> Caps<'h> {
    pub fn get(&self, i: usize) -> Option<Match<'h>> {
        self.inner.get(i)
    }

    pub fn text(&self, i: usize) -> Option<&'h str> {
        self.inner.get(i).map(|m| m.as_str())
    }
}

impl Re {
    pub fn new(pattern: &str, flags: u8) -> Re {
        Re {
            pattern: pattern.to_string(),
            flags,
            plain: build(pattern, flags, false),
            explicit: OnceLock::new(),
        }
    }

    fn pick(&self, hay: &str) -> &Fancy {
        if needs_python_classes(hay) {
            self.explicit.get_or_init(|| build(&self.pattern, self.flags, true))
        } else {
            &self.plain
        }
    }

    pub fn is_match(&self, hay: &str) -> bool {
        self.pick(hay).is_match(hay).expect("regex backtrack limit")
    }

    /// Mirrors `pattern.search(hay)`.
    pub fn search<'h>(&self, hay: &'h str) -> Option<Match<'h>> {
        self.pick(hay).find(hay).expect("regex backtrack limit")
    }

    /// Mirrors `pattern.search(hay)` and returns the capture groups.
    pub fn captures<'h>(&self, hay: &'h str) -> Option<Caps<'h>> {
        self.pick(hay)
            .captures(hay)
            .expect("regex backtrack limit")
            .map(|inner| Caps { inner })
    }

    /// Mirrors `pattern.match(hay)` and builds a pattern that must match at the start of the text.
    pub fn anchored(pattern: &str, flags: u8) -> Re {
        Re::new(&format!(r"\A(?:{pattern})"), flags)
    }

    /// Mirrors `pattern.finditer(hay)` and returns the capture groups of the matches.
    pub fn captures_iter<'h>(&self, hay: &'h str) -> Vec<Caps<'h>> {
        self.pick(hay)
            .captures_iter(hay)
            .map(|c| Caps {
                inner: c.expect("regex backtrack limit"),
            })
            .collect()
    }

    /// Mirrors `pattern.finditer(hay)`.
    pub fn find_iter<'h>(&self, hay: &'h str) -> Vec<Match<'h>> {
        self.pick(hay)
            .find_iter(hay)
            .map(|m| m.expect("regex backtrack limit"))
            .collect()
    }

    /// Mirrors `pattern.sub(f, hay)`. The closure `f` receives the matched text and returns the replacement.
    pub fn replace_all(&self, hay: &str, mut f: impl FnMut(&str) -> String) -> String {
        let mut out = String::with_capacity(hay.len());
        let mut last = 0;
        for m in self.find_iter(hay) {
            out.push_str(&hay[last..m.start()]);
            out.push_str(&f(m.as_str()));
            last = m.end();
        }
        out.push_str(&hay[last..]);
        out
    }

    /// Mirrors `pattern.split(hay)` for a pattern with no capture group.
    pub fn split<'h>(&self, hay: &'h str) -> Vec<&'h str> {
        let mut out = Vec::new();
        let mut last = 0;
        for m in self.find_iter(hay) {
            out.push(&hay[last..m.start()]);
            last = m.end();
        }
        out.push(&hay[last..]);
        out
    }
}

/// Mirrors `re.escape` for a literal phrase. Spaces stay unescaped because the engine reads spaces literally.
pub fn escape(text: &str) -> String {
    fancy_regex::escape(text).into_owned()
}
