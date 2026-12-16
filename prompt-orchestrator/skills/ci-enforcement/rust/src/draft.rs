//! The module ports concision-and-logic/scripts/draft_scan.py and reports the shape-level tells and the length findings.
//!
//! The module check.rs reads the line, the category and the matched text of the findings. The advice text
//! and the metrics of the Python module stay out of the port, because check.rs reads neither.

use crate::py;
use crate::pyre::{Re, IGNORECASE, MULTILINE};
use std::sync::LazyLock;

#[derive(Debug, Clone)]
pub struct Finding {
    pub line: usize,
    pub category: &'static str,
    pub matched: String,
}

const RULES: &[(&str, &str)] = &[
    (
        "universal",
        r"\b(every|each|any|all)\s+(?:[\w-]+\s+){0,4}?(is|are|can|could|will|must|serves?|counts?|becomes?|acts?)\b",
    ),
    (
        "universal",
        r"\b(always|never|universally|without exception|in all cases|no matter)\b",
    ),
    (
        "verdict",
        r",\s*(and|but|while|whereas)\s+[^,;.]{1,90}?\b(is|are|was|were|does|do|did|can|will)\s+not\b[^,;.]{0,40}[.;]?\s*$",
    ),
    (
        "verdict",
        r"\b(does not|do not|cannot) (by itself |on its own |alone )?(establish|prove|guarantee|imply|mean)\b",
    ),
    (
        "verdict",
        r"\b(rather than( simply| merely| just)?|not (simply|merely|just|only)|more than (a|an|just)|should be (treated|read|understood|seen) as|not necessarily)\b",
    ),
    (
        "meta",
        r"\b(this means( that)?|note that|it is (worth|important to) not(e|ing)|importantly|notably|in other words|put simply|to be clear|for clarity|sample values?|as (mentioned|noted|stated|discussed) (above|earlier|before|previously)|this (section|document|report|table|figure|chapter) (describes|presents|outlines|explains|shows|covers|walks)|the following (section|table|list)|below (we|is|are)|here(?:'|’)s|let(?:'|’)s|we will now)\b",
    ),
    (
        "importance",
        r"\b(this matters|why [\w\s]{1,30} matters|matters because|plays? an? (crucial|key|pivotal|vital|critical|significant) role|crucial(ly)?|pivotal|paramount|of (great|utmost) importance)\b",
    ),
    (
        "summary",
        r"^(in (summary|conclusion|short|essence)|overall|to (sum up|summari[sz]e|conclude)|taken together|all in all|ultimately|looking ahead)\b",
    ),
    (
        "hedge",
        r"\b(may|might|could|can) (potentially|possibly|perhaps|help( to)?|serve to|provide)\b|\bit is (possible|likely|plausible) that\b|\bto some (extent|degree)\b|\barguably\b",
    ),
    ("copula", r"\b(serves?|stands?|acts?|functions?) as (a|an|the)\b"),
    (
        "participle-tail",
        r",\s+(highlighting|underscoring|showcasing|emphasi[sz]ing|ensuring|enabling|fostering|reflecting|demonstrating|paving|setting the stage|making it)\b",
    ),
    (
        "ai-vocab",
        r"\b(delve|delves|delving|tapestry|testament|underscores?|showcas(e|es|ing)|intricate|meticulous(ly)?|interplay|landscape|realm|bolster(ed|s)?|garner(ed|s)?|vibrant|seamless(ly)?|robust|leverag(e|es|ed|ing)|multifaceted|dependable|steady|quietly|load-bearing|holistic|synerg(y|ies)|empower(s|ing)?|unlock(s|ing)?|navigat(e|ing) the)\b",
    ),
];

static COMPILED: LazyLock<Vec<(&'static str, Re)>> = LazyLock::new(|| {
    RULES
        .iter()
        .map(|(category, pattern)| (*category, Re::new(pattern, IGNORECASE)))
        .collect()
});

static PAREN: LazyLock<Re> = LazyLock::new(|| Re::new(r"\(([^()]*)\)", 0));
static CITATION: LazyLock<Re> = LazyLock::new(|| {
    Re::anchored(
        r"\s*(\d{4}[a-z]?|[A-Z][\w-]+( et al\.?)?,? \d{4}|e\.g\.,?.*\d{4}|see [^)]*\d|\d+(\.\d+)*|[A-Z0-9]{2,8}s?|[ivx]+|[a-z])\s*$",
        0,
    )
});
static SENT_SPLIT: LazyLock<Re> = LazyLock::new(|| Re::new(r#"(?<=[.!?])\s+(?=[A-Z0-9"“(\[])"#, 0));
static HEADER_MARK: LazyLock<Re> = LazyLock::new(|| Re::new(r"^(#+|[-*+]|\d+[.)])\s+", 0));
static WORDS: LazyLock<Re> = LazyLock::new(|| Re::new(r"[A-Za-z0-9][\w'’-]*", 0));
static FENCE: LazyLock<Re> = LazyLock::new(|| Re::new(r"```[\s\S]*?```", 0));
static INLINE: LazyLock<Re> = LazyLock::new(|| Re::new(r"`[^`\n]+`", 0));
static QUOTE_LINE: LazyLock<Re> = LazyLock::new(|| Re::new(r"^>.*$", MULTILINE));

fn blank(text: &str) -> String {
    text.chars().map(|c| if c == '\n' { '\n' } else { ' ' }).collect()
}

/// `mask` blanks code fences, inline code and block quotes, and keeps the line numbers.
fn mask(text: &str) -> String {
    let text = FENCE.replace_all(text, blank);
    let text = INLINE.replace_all(&text, blank);
    QUOTE_LINE.replace_all(&text, blank)
}

/// `sentences` yields the line number and the sentence of the prose lines. Table rows yield one sentence per cell.
fn sentences(text: &str) -> Vec<(usize, String)> {
    let mut out = Vec::new();
    for (index, line) in py::splitlines(text).into_iter().enumerate() {
        let lineno = index + 1;
        let stripped = py::strip(line);
        if stripped.is_empty() || stripped.chars().all(|c| "|-: ".contains(c)) {
            continue;
        }
        if stripped.starts_with('|') {
            for cell in py::strip_chars(stripped, "|").split('|') {
                if !py::strip(cell).is_empty() {
                    out.push((lineno, py::strip(cell).to_string()));
                }
            }
            continue;
        }
        let stripped = HEADER_MARK.replace_all(stripped, |_| String::new());
        for sentence in SENT_SPLIT.split(&stripped) {
            if !py::strip(sentence).is_empty() {
                out.push((lineno, py::strip(sentence).to_string()));
            }
        }
    }
    out
}

/// `scan` returns the findings of `draft_scan.scan(text)` for the default genre. The result leaves out the dash
/// findings, because check.py skips the dash findings.
pub fn scan(text: &str) -> Vec<Finding> {
    let text = mask(text);
    let mut findings = Vec::new();
    for (lineno, sentence) in sentences(&text) {
        let word_count = WORDS.find_iter(&sentence).len();
        for (category, pattern) in COMPILED.iter() {
            let found = if *category == "summary" {
                pattern
                    .search(py::lstrip_chars(&sentence, "*_ "))
                    .map(|m| m.as_str().to_string())
            } else {
                pattern.search(&sentence).map(|m| m.as_str().to_string())
            };
            if let Some(matched) = found {
                findings.push(Finding {
                    line: lineno,
                    category,
                    matched: py::strip(&matched).to_string(),
                });
            }
        }
        for caps in PAREN.find_iter(&sentence) {
            let inner = &caps.as_str()[1..caps.as_str().len() - 1];
            if CITATION.search(inner).is_some() {
                continue;
            }
            findings.push(Finding {
                line: lineno,
                category: "parenthesis",
                matched: format!("({})", py::head_chars(inner, 60)),
            });
        }
        if word_count > 40 {
            findings.push(Finding {
                line: lineno,
                category: "long-sentence",
                matched: format!("{word_count} words"),
            });
        }
    }
    findings
}
