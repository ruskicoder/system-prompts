//! The module ports human/scripts/banned_phrase_scan.py. The function `scan_for_violations` runs with the quoted spans masked.

use crate::banned_data::{PHRASES, STRUCTURAL};
use crate::py;
use crate::pyre::{escape, Re, IGNORECASE, MULTILINE};
use std::sync::LazyLock;

#[derive(Debug, Clone)]
pub struct Violation {
    pub phrase: String,
    pub category: &'static str,
    pub severity: &'static str,
    pub line_number: usize,
    pub column: usize,
    pub suggestion: Option<&'static str>,
}

fn blank(text: &str) -> String {
    text.chars().map(|c| if c == '\n' { '\n' } else { ' ' }).collect()
}

static FENCE: LazyLock<Re> = LazyLock::new(|| Re::new(r"```[\s\S]*?```", 0));
static INLINE: LazyLock<Re> = LazyLock::new(|| Re::new(r"`[^`\n]+`", 0));
static QUOTE_LINE: LazyLock<Re> = LazyLock::new(|| Re::new(r"^>.*$", MULTILINE));
static QUOTE_STRAIGHT: LazyLock<Re> = LazyLock::new(|| Re::new(r#""[^"]*""#, 0));
static QUOTE_CURLY: LazyLock<Re> = LazyLock::new(|| Re::new(r"“[^”]*”", 0));

/// `mask_ignored_spans` masks code spans, quotes and block quotes, as the Python function does with `include_quoted=False`.
pub fn mask_ignored_spans(text: &str) -> String {
    let masked = FENCE.replace_all(text, blank);
    let masked = INLINE.replace_all(&masked, blank);
    let masked = QUOTE_LINE.replace_all(&masked, blank);
    let masked = QUOTE_STRAIGHT.replace_all(&masked, blank);
    QUOTE_CURLY.replace_all(&masked, blank)
}

/// `_phrase_pattern_ci` builds the pattern of a phrase with word-edge lookarounds and ignores case.
fn phrase_pattern(phrase: &str) -> Re {
    let first = phrase.chars().next().unwrap();
    let last = phrase.chars().last().unwrap();
    let left = if first.is_alphanumeric() { "(?<![a-z0-9_-])" } else { "" };
    let right = if last.is_alphanumeric() { "(?![a-z0-9_-])" } else { "" };
    let body = format!("{left}{}{right}", escape(phrase)).replace('\'', "['’]");
    Re::new(&body, IGNORECASE)
}

static PHRASE_RES: LazyLock<Vec<Re>> = LazyLock::new(|| PHRASES.iter().map(|(p, ..)| phrase_pattern(p)).collect());
static STRUCTURAL_RES: LazyLock<Vec<Re>> =
    LazyLock::new(|| STRUCTURAL.iter().map(|(p, ..)| Re::new(p, IGNORECASE)).collect());

const LEGAL: &str = r"\b(?:act|agreement|agency|clause|contract|court|defendant|filing|hearing|judge|jury|landlord|law|lease|legal|liabilit(?:y|ies)|ordinance|part(?:y|ies)|plaintiff|proceedings?|provision|pursuant|regulat(?:e|ed|ion|ory)|rights?|section|statute|subsection|tenant\w*|warrant)\b";
const HISTORICAL: &str = r"\b(?:archaeolog\w*|archive\w*|artifact\w*|catalog\w*|chronicle\w*|document\w*|histor\w*|museum\w*|preserv\w*|record\w*|tradition\w*|custom\w*|excavat\w*|ancestr\w*)\b";
const PROMOTIONAL: &str = r"\b(?:boast\w*|celebrat\w*|famous|known|renowned|touris\w*|visitor\w*|destination|vibrant|stunning|impressive|rich\s+in)\b";
const SOURCE: &str = r"\b(?:according\s+to|per|citing|based\s+on|as\s+(?:reported|stated|estimated)\s+by)\b|\b(?:survey|report|study|data|figures?)\s+(?:from|by|of|says?|shows?|finds?|estimates?|projects?|predicts?)\b";
const MEDICAL: &str = r"\b(?:anatom\w*|biolog\w*|cancer|cell\w*|clinical\w*|diagnos\w*|disease\w*|dose\w*|drug\w*|genes?\b|genetic\w*|genomic\w*|health\w*|immune\w*|infection\w*|inflamm\w*|kidney\w*|liver\w*|medical\w*|medicine|patient\w*|patholog\w*|physiolog\w*|symptom\w*|therapy|tissue\w*|treatment\w*|tumou?r\w*|syndrome\w*)\b";
const PLAYS: &str = r"plays?\s+an?\s+(?:crucial|key|vital|pivotal|significant|central|important|critical|defining|major)\s+(?:role|part)\b";

static LEGAL_RE: LazyLock<Re> = LazyLock::new(|| Re::new(LEGAL, IGNORECASE));
static HISTORICAL_RE: LazyLock<Re> = LazyLock::new(|| Re::new(HISTORICAL, IGNORECASE));
static PROMOTIONAL_RE: LazyLock<Re> = LazyLock::new(|| Re::new(PROMOTIONAL, IGNORECASE));
static SOURCE_RE: LazyLock<Re> = LazyLock::new(|| Re::new(SOURCE, IGNORECASE));
static MEDICAL_RE: LazyLock<Re> = LazyLock::new(|| Re::new(MEDICAL, IGNORECASE));
static PLAYS_RE: LazyLock<Re> = LazyLock::new(|| Re::anchored(PLAYS, IGNORECASE));
static TODAYS_RE: LazyLock<Re> = LazyLock::new(|| {
    Re::anchored(
        r"\s+(?:hearing|court\s+hearing|trial|session|proceedings?)\b",
        IGNORECASE,
    )
});
static ROBUST_TAIL: LazyLock<Re> = LazyLock::new(|| {
    Re::anchored(
        r"\s+(?:hash\s+verification|retry\s+mechanism|error\s+handling|test\s+suite)\b",
        IGNORECASE,
    )
});
static COMPREHENSIVE_TAIL: LazyLock<Re> =
    LazyLock::new(|| Re::anchored(r"\s+(?:visual\s+survey|needs\s+screen)\b", IGNORECASE));

/// `_sentence_context` returns the text between the nearest sentence marks around the span.
fn sentence_context(text: &str, start: usize, end: usize) -> &str {
    let left = text[..start].rfind(['.', '!', '?', '\n']).map(|i| i + 1).unwrap_or(0);
    let right = text[end..]
        .find(['.', '!', '?', '\n'])
        .map(|i| end + i)
        .unwrap_or(text.len());
    &text[left..right]
}

/// `_context_has` tests the pattern in the sentence and in a window of 180 characters on both sides of the span.
fn context_has(re: &Re, text: &str, start: usize, end: usize) -> bool {
    if re.is_match(sentence_context(text, start, end)) {
        return true;
    }
    let lo = py::back_chars(text, start, 180);
    let hi = py::forward_chars(text, end, 180);
    re.is_match(&text[lo..hi])
}

/// `_suppress_contextual_match` drops the matches that the context makes legitimate.
fn suppress(phrase: &str, category: &str, text: &str, start: usize, end: usize) -> bool {
    if phrase == "rich cultural heritage" {
        let sentence = sentence_context(text, start, end);
        return HISTORICAL_RE.is_match(sentence) && !PROMOTIONAL_RE.is_match(sentence);
    }
    if phrase == "in today's" {
        return TODAYS_RE.search(&text[end..]).is_some();
    }
    if phrase == "analysts predict" {
        return SOURCE_RE.is_match(sentence_context(text, start, end));
    }
    if category == "negative_parallelism" && text[start..end].to_lowercase().starts_with("not only") {
        return LEGAL_RE.is_match(sentence_context(text, start, end));
    }
    if category == "significance_inflation" && PLAYS_RE.search(&text[start..end]).is_some() {
        return context_has(&MEDICAL_RE, text, start, end);
    }
    false
}

/// Returns the line number and the column (from 1, counted in code points) of a byte offset.
/// The masked text and the original text share line starts and code point counts, so the masked text serves.
fn line_col(text: &str, pos: usize) -> (usize, usize) {
    let line = text[..pos].bytes().filter(|&b| b == b'\n').count() + 1;
    let line_start = text[..pos].rfind('\n').map(|i| i + 1).unwrap_or(0);
    (line, text[line_start..pos].chars().count() + 1)
}

/// `scan_for_violations(text)` scans with `include_quoted=False`.
pub fn scan_for_violations(text: &str) -> Vec<Violation> {
    let mut violations: Vec<Violation> = Vec::new();
    let mut spans: Vec<(usize, usize)> = Vec::new();
    let scan_text = mask_ignored_spans(text);
    let lowered = scan_text.to_lowercase().replace('’', "'");
    for (index, (phrase, category, severity, suggestion)) in PHRASES.iter().enumerate() {
        if !lowered.contains(phrase) {
            continue;
        }
        for m in PHRASE_RES[index].find_iter(&scan_text) {
            if suppress(phrase, category, &scan_text, m.start(), m.end()) {
                continue;
            }
            let tail = &scan_text[m.end()..];
            if (*phrase == "robust" && ROBUST_TAIL.search(tail).is_some())
                || (*phrase == "comprehensive" && COMPREHENSIVE_TAIL.search(tail).is_some())
            {
                continue;
            }
            let (line_number, column) = line_col(&scan_text, m.start());
            violations.push(Violation {
                phrase: phrase.to_string(),
                category,
                severity,
                line_number,
                column,
                suggestion: *suggestion,
            });
            spans.push((m.start(), m.end()));
        }
    }
    for (index, (_, category, severity, suggestion)) in STRUCTURAL.iter().enumerate() {
        for m in STRUCTURAL_RES[index].find_iter(&scan_text) {
            let lowered_match = m.as_str().to_lowercase();
            if suppress(&lowered_match, category, &scan_text, m.start(), m.end()) {
                continue;
            }
            let (line_number, column) = line_col(&scan_text, m.start());
            violations.push(Violation {
                phrase: lowered_match,
                category,
                severity,
                line_number,
                column,
                suggestion: Some(suggestion),
            });
            spans.push((m.start(), m.end()));
        }
    }
    // Drop a violation whose span lies inside another span. The port gates no category by frequency.
    let n = violations.len();
    let mut order: Vec<usize> = (0..n).collect();
    order.sort_by_key(|&i| (spans[i].0, std::cmp::Reverse(spans[i].1)));
    let mut contained = vec![false; n];
    let mut max_end_before_group: isize = -1;
    let mut idx = 0;
    while idx < n {
        let group_start = spans[order[idx]].0;
        let mut group_end = idx;
        while group_end < n && spans[order[group_end]].0 == group_start {
            group_end += 1;
        }
        let mut running_max: isize = -1;
        for &vi in &order[idx..group_end] {
            let end = spans[vi].1 as isize;
            if max_end_before_group >= end || running_max > end {
                contained[vi] = true;
            }
            if end > running_max {
                running_max = end;
            }
        }
        if running_max > max_end_before_group {
            max_end_before_group = running_max;
        }
        idx = group_end;
    }
    let mut kept: Vec<Violation> = violations
        .into_iter()
        .enumerate()
        .filter(|(i, _)| !contained[*i])
        .map(|(_, v)| v)
        .collect();
    kept.sort_by_key(|v| (v.line_number, v.column));
    kept
}
