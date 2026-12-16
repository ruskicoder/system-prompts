//! Port of addendum_a.py with the line detectors for the sentence-level rules of Addendum A.
//!
//! The module check.rs passes one masked prose line to the detectors. The detectors are
//! heuristics and find the shapes that the addendum names. The token `prose-allow` on a line
//! waives `prose.quantifier` and no other id.

use crate::py;
use crate::pyre::{Re, IGNORECASE};
use std::sync::LazyLock;

pub const WAIVER: &str = "prose-allow";
pub const LONG_LINE: usize = 2000;

/// One finding on one line, with the checker id and the message.
pub type Hit = (&'static str, String);

macro_rules! re {
    ($name:ident, $pat:expr) => {
        static $name: LazyLock<Re> = LazyLock::new(|| Re::new($pat, 0));
    };
    ($name:ident, $pat:expr, $flags:expr) => {
        static $name: LazyLock<Re> = LazyLock::new(|| Re::new($pat, $flags));
    };
}

const NUMBER_WORD: &str = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|other)\b";
const SENTENCE_START: &str = r"(?:^|[.!?]\s+)";

re!(LIST_MARKER, r"^\s*(?:[-*+]|\d+[.)])\s+");
re!(URL, r"https?://\S+|www\.\S+");
re!(LINK_TARGET, r"\]\([^)]{0,500}\)");
re!(HTML_TAG, r"</?[A-Za-z][^>]{0,300}>");
re!(HEADING, r"^#{1,6}\s");

static QUANTIFIER: LazyLock<Re> = LazyLock::new(|| {
    Re::new(
        &format!(r"(?<![\w-])(every(?!\s+{NUMBER_WORD})|any|all|each|always|never)(?![\w-])"),
        IGNORECASE,
    )
});
static PRONOUN_START: LazyLock<Re> = LazyLock::new(|| {
    Re::new(
        &format!(r"{SENTENCE_START}(?:It(?!\s+(?:is|was)\s+\w+\s+(?:that|to)\b)|They|These|Those)\b"),
        0,
    )
});
static DEMONSTRATIVE_START: LazyLock<Re> = LazyLock::new(|| {
    Re::new(
        &format!(
            "{SENTENCE_START}(This|That)\\s+(?:is|was|means|will|can|could|should|must|may|might|has|have|does|did|\
             causes|lets|makes|allows|ensures|keeps|gives|takes|runs|reads|writes|returns|happens|fails|works)\\b"
        ),
        0,
    )
});
re!(PRONOUN_MID, r"(?<![\w'’-])(them|they|themselves)(?![\w'’-])");
re!(
    IT_MID,
    r"(?<![\w'’-])it(?![\w'’-])(?!\s+(?:is|was|takes|depends|matters|seems|appears|looks|does\s+not\s+matter)\b)"
);
re!(COMMA_NOT, r",\s+not\s+(?!only\b)\w", IGNORECASE);
re!(
    TWO_BEAT,
    r"\b(?:is|are|was|were|does|do|did)\s+not\s+(?:a|an|the|just|merely|simply)?\s*[^.;!?]{1,50}[,;]\s+(?:but|it\s+is|it's|it\s+was|this\s+is|they\s+are)\b|\b(?:isn't|aren't|wasn't|weren't|doesn't|don't|didn't)\s+(?:a|an|the|just|merely|simply)?\s*[^.;!?]{1,50}[,;]\s+(?:but|it's|it\s+is|this\s+is|they're)\b",
    IGNORECASE
);
re!(
    CROSS_BEAT,
    r"\b(?:it['’]s|it\s+is|this\s+is|that['’]s|that\s+is|these\s+are|they['’]re|they\s+are)\s+not\b[^.!?]{1,80}[.!?]\s+(?:it['’]s|it\s+is|this\s+is|that['’]s|that\s+is|these\s+are|they['’]re|they\s+are|rather)\b",
    IGNORECASE
);
re!(
    NOT_JUST,
    r"\bnot\s+(?:just|merely|simply)\b[^.!?;]{1,80}[,;]\s+(?:but|it|this|that)\b",
    IGNORECASE
);
re!(
    APHORISM_REPEAT,
    r"\b(?:a|an|the)\s+(\w{3,})\b[^.!?]{0,60}\bis\s+(?:a|an|the)\s+\1\b",
    IGNORECASE
);
re!(APHORISM_NEITHER, r"\bis\s+neither\s*(?:[.!?]|$)", IGNORECASE);
re!(APHORISM_NEW, r"\bis\s+the\s+new\s+\w+", IGNORECASE);
re!(APHORISM_LESS, r"\b(?:less\s+is\s+more|more\s+is\s+less)\b", IGNORECASE);
re!(
    PRECISION,
    r"(?<![\w.])\d[\d,]*(?:\.\d+)?\s?(?:%|percent\b|ms\b|seconds?\b|minutes?\b|hours?\b|days?\b|x\s+faster|times\b|lines?\b|files?\b|tokens?\b|bytes\b|KB\b|MB\b|GB\b)|\b[0-9a-f]{7,40}\b(?<![0-9]{7})",
    IGNORECASE
);
re!(
    EVIDENCE,
    r"`|https?://|\((?:unverified|untested|needs check|measured)\)|\b(?:measured|counted|ran|reported by)\b",
    IGNORECASE
);
re!(SPACED_DASH, r"(\S) (?:-|--) (\S)");
re!(
    CONVENTIONAL_PREFIX,
    r"^(?:feat|fix|chore|docs|style|refactor|perf|test|build|ci|revert|merge|release)(?:\([^)]{0,40}\))?!?:[ \t]+"
);
re!(INLINE_COLON, r#"(?<=[\w)\]"'’*]):[ \t]+(?=\S)"#);
re!(
    SEQUENCE,
    r"(?<![,;:.!?]\s)(?<![,;:.!?])\b(?!and\b|if\b|but\b|or\b|so\b|when\b|just\b|back\b)(\w+)\s+then\s+[a-z]+s\b"
);
re!(
    OPEN_ARTICLE,
    r"(?:^[\s>*+\-\d.)]*|[.!?]\s+)(?:A|An)\s+(?!(?:and|or|to|is|as|in|of|if|few|lot|bit|couple|number|pair|set)\b)[a-z]"
);

/// `clean` drops list markers, emphasis marks, link targets, URLs and HTML tags before the matching.
pub fn clean(line: &str) -> String {
    let text = LIST_MARKER.replace_all(line, |_| String::new());
    let text = LINK_TARGET.replace_all(&text, |_| "]".to_string());
    let text = URL.replace_all(&text, |_| " ".to_string());
    let text = HTML_TAG.replace_all(&text, |_| " ".to_string());
    py::strip(&text.replace("**", "").replace("__", "")).to_string()
}

/// `chunks` splits a long line at spaces, so the pattern passes work on bounded slices.
pub fn chunks(text: &str, size: usize) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    let mut out = Vec::new();
    let mut start = 0;
    while chars.len() - start > size {
        let window = &chars[start..start + size];
        // The cut falls on the last space in the window, or at the window end when no space exists.
        let cut = match window.iter().rposition(|&c| c == ' ') {
            Some(p) if start + p > start => start + p,
            _ => start + size,
        };
        out.push(chars[start..cut].iter().collect());
        start = cut;
    }
    out.push(chars[start..].iter().collect());
    out
}

fn char_len(s: &str) -> usize {
    s.chars().count()
}

/// `scan_line` returns the (checker id, message) pairs for one masked line. The argument `raw`
/// holds the unmasked line. The function scans a line over `LONG_LINE` characters in slices,
/// so the time stays linear.
pub fn scan_line(line: &str, raw: &str) -> Vec<Hit> {
    if char_len(line) > LONG_LINE {
        let mut seen: Vec<Hit> = Vec::new();
        for piece in chunks(line, LONG_LINE) {
            let piece_raw = if raw.contains(WAIVER) {
                format!("{piece}{WAIVER}")
            } else {
                piece.clone()
            };
            for (checker, message) in scan_line(&piece, &piece_raw) {
                if !seen.iter().any(|(c, _)| *c == checker) {
                    seen.push((checker, message));
                }
            }
        }
        return seen;
    }
    let stripped = py::strip(line);
    if stripped.is_empty() || stripped.starts_with('|') || HEADING.is_match(stripped) {
        return Vec::new();
    }
    let text = clean(line);
    let mut hits: Vec<Hit> = Vec::new();
    for caps in SPACED_DASH.find_iter(&text).iter().map(|m| m.as_str()) {
        let first = caps.chars().next().unwrap();
        let last = caps.chars().last().unwrap();
        if py::is_digit(first) && py::is_digit(last) {
            continue;
        }
        hits.push((
            "prose.spaced-dash",
            "spaced hyphen used as a dash: use a comma, a period or parentheses".into(),
        ));
        break;
    }
    if COMMA_NOT.is_match(&text) || TWO_BEAT.is_match(&text) || CROSS_BEAT.is_match(&text) || NOT_JUST.is_match(&text) {
        hits.push(("prose.x-not-y", "X-not-Y contrast: state the positive fact only".into()));
    }
    let without_prefix = CONVENTIONAL_PREFIX.replace_all(&text, |_| String::new());
    if INLINE_COLON.is_match(&without_prefix) {
        hits.push((
            "prose.inline-list-colon",
            "colon inside a sentence: write the sentence with and, or and other linking words; end a line with the colon only to start a bullet list".into(),
        ));
    }
    if PRONOUN_START.is_match(&text)
        || DEMONSTRATIVE_START.is_match(&text)
        || PRONOUN_MID.is_match(&text)
        || IT_MID.is_match(&text)
    {
        hits.push((
            "prose.back-reference",
            "back-reference pronoun: repeat the noun or merge the verbs".into(),
        ));
    }
    let waiver_source = if raw.is_empty() { line } else { raw };
    if let Some(m) = QUANTIFIER.captures(&text) {
        if !waiver_source.contains(WAIVER) {
            hits.push((
                "prose.quantifier",
                format!(
                    "sweeping quantifier {}: name the items, or mark a stated universal rule with {WAIVER}",
                    py::repr(m.text(1).unwrap())
                ),
            ));
        }
    }
    if OPEN_ARTICLE.is_match(&text) {
        hits.push((
            "prose.opening-article",
            "sentence opens with A or An: use the, or drop the article, and name the known item".into(),
        ));
    }
    if APHORISM_REPEAT.is_match(&text)
        || APHORISM_NEITHER.is_match(&text)
        || APHORISM_NEW.is_match(&text)
        || APHORISM_LESS.is_match(&text)
    {
        hits.push((
            "prose.aphorism",
            "aphorism formula: state the accurate fact in plain words".into(),
        ));
    }
    if PRECISION.is_match(&text) && !EVIDENCE.is_match(waiver_source) {
        hits.push((
            "prose.precision",
            "figure, duration or hash with no evidence on the line: cite the command or file, or mark (unverified)"
                .into(),
        ));
    }
    if SEQUENCE.is_match(&text) {
        hits.push((
            "prose.sequence-word",
            "sequence word inside the sentence: write 'Then,' at the start".into(),
        ));
    }
    hits
}

/// `skip_front_matter` returns the index of the first line after a leading YAML block, or 0.
pub fn skip_front_matter(lines: &[&str]) -> usize {
    if lines.first().map(|l| py::strip(l)) == Some("---") {
        for (i, line) in lines.iter().enumerate().skip(1) {
            if py::strip(line) == "---" {
                return i + 1;
            }
        }
    }
    0
}

/// `scan` returns the line number, the checker id and the message of the hits in a masked document.
pub fn scan(masked: &str, raw: &str) -> Vec<(usize, &'static str, String)> {
    let masked_lines = py::splitlines(masked);
    let raw_lines = py::splitlines(raw);
    let start = skip_front_matter(&raw_lines);
    let mut out = Vec::new();
    for (i, masked_line) in masked_lines.iter().enumerate().skip(start) {
        let original = raw_lines.get(i).copied().unwrap_or("");
        for (checker, message) in scan_line(masked_line, original) {
            out.push((i + 1, checker, message));
        }
    }
    out
}
