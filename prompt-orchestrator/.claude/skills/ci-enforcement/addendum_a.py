#!/usr/bin/env python3
"""Line detectors for the sentence-level rules of prose-and-wording Addendum A. Standard library only.

check.py feeds each detector one masked prose line (code, quotes and comments already blanked). The
detectors are heuristics: they find the shapes the addendum names and never judge meaning. Rules A3,
A6 and A9 need a reader's judgment and have no detector.

    prose.inline-list-colon  A1  colon inside a sentence (a colon at the end of a line may start a list)
    prose.quantifier         A2  every, any, all, each, always, never
    prose.back-reference     A4  it, they, them, this or that pointing at an earlier noun
    prose.sequence-word      A5  "then" between subject and verb (advisory)
    prose.x-not-y            A7  ", not Y" contrast and two-beat antithesis
    prose.spaced-dash        A8  " - " used as a dash (a numeric range stays)
    prose.aphorism           memorable formula in place of an accurate statement
    prose.precision          figure, duration or hash with no evidence on the line (advisory candidate)

A line that states a universal rule carries the token `prose-allow` anywhere on it; only
prose.quantifier honours that waiver.
"""

from __future__ import annotations

import re

WAIVER = "prose-allow"
WAIVABLE = {"prose.quantifier"}

LIST_MARKER = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
URL = re.compile(r"https?://\S+|www\.\S+")
LINK_TARGET = re.compile(r"\]\([^)]{0,500}\)")
HTML_TAG = re.compile(r"</?[A-Za-z][^>]{0,300}>")

NUMBER_WORD = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|other)\b"
QUANTIFIER = re.compile(
    rf"(?<![\w-])(every(?!\s+{NUMBER_WORD})|any|all|each|always|never)(?![\w-])", re.IGNORECASE)
SENTENCE_START = r"(?:^|[.!?]\s+)"
PRONOUN_START = re.compile(SENTENCE_START + r"(?:It(?!\s+(?:is|was)\s+\w+\s+(?:that|to)\b)|They|These|Those)\b")
DEMONSTRATIVE_START = re.compile(
    SENTENCE_START + r"(This|That)\s+(?:is|was|means|will|can|could|should|must|may|might|has|have|does|did|"
    r"causes|lets|makes|allows|ensures|keeps|gives|takes|runs|reads|writes|returns|happens|fails|works)\b")
PRONOUN_MID = re.compile(r"(?<![\w'’-])(them|they|themselves)(?![\w'’-])")
IT_MID = re.compile(
    r"(?<![\w'’-])it(?![\w'’-])(?!\s+(?:is|was|takes|depends|matters|seems|appears|looks|does\s+not\s+matter)\b)")
COMMA_NOT = re.compile(r",\s+not\s+(?!only\b)\w", re.IGNORECASE)
TWO_BEAT = re.compile(
    r"\b(?:is|are|was|were|does|do|did)\s+not\s+(?:a|an|the|just|merely|simply)?\s*[^.;!?]{1,50}[,;]\s+"
    r"(?:but|it\s+is|it's|it\s+was|this\s+is|they\s+are)\b|"
    r"\b(?:isn't|aren't|wasn't|weren't|doesn't|don't|didn't)\s+(?:a|an|the|just|merely|simply)?\s*"
    r"[^.;!?]{1,50}[,;]\s+(?:but|it's|it\s+is|this\s+is|they're)\b", re.IGNORECASE)
CROSS_BEAT = re.compile(
    r"\b(?:it['’]s|it\s+is|this\s+is|that['’]s|that\s+is|these\s+are|they['’]re|they\s+are)\s+not\b[^.!?]{1,80}[.!?]\s+"
    r"(?:it['’]s|it\s+is|this\s+is|that['’]s|that\s+is|these\s+are|they['’]re|they\s+are|rather)\b", re.IGNORECASE)
NOT_JUST = re.compile(r"\bnot\s+(?:just|merely|simply)\b[^.!?;]{1,80}[,;]\s+(?:but|it|this|that)\b", re.IGNORECASE)
APHORISM = (
    re.compile(r"\b(?:a|an|the)\s+(\w{3,})\b[^.!?]{0,60}\bis\s+(?:a|an|the)\s+\1\b", re.IGNORECASE),
    re.compile(r"\bis\s+neither\s*(?:[.!?]|$)", re.IGNORECASE),
    re.compile(r"\bis\s+the\s+new\s+\w+", re.IGNORECASE),
    re.compile(r"\b(?:less\s+is\s+more|more\s+is\s+less)\b", re.IGNORECASE),
)
PRECISION = re.compile(
    r"(?<![\w.])\d[\d,]*(?:\.\d+)?\s?(?:%|percent\b|ms\b|seconds?\b|minutes?\b|hours?\b|days?\b|x\s+faster|times\b|lines?\b|"
    r"files?\b|tokens?\b|bytes\b|KB\b|MB\b|GB\b)|\b[0-9a-f]{7,40}\b(?<![0-9]{7})", re.IGNORECASE)
EVIDENCE = re.compile(r"`|https?://|\((?:unverified|untested|needs check|measured)\)|\b(?:measured|counted|ran|reported by)\b", re.IGNORECASE)
SPACED_DASH = re.compile(r"(\S) (?:-|--) (\S)")
CONVENTIONAL_PREFIX = re.compile(
    r"^(?:feat|fix|chore|docs|style|refactor|perf|test|build|ci|revert|merge|release)(?:\([^)]{0,40}\))?!?:[ \t]+")
INLINE_COLON = re.compile(r"(?<=[\w)\]\"'’*]):[ \t]+(?=\S)")
SEQUENCE = re.compile(r"(?<![,;:.!?]\s)(?<![,;:.!?])\b(?!and\b|if\b|but\b|or\b|so\b|when\b|just\b|back\b)(\w+)\s+then\s+[a-z]+s\b")


def clean(line: str) -> str:
    """Drop list markers, emphasis marks, link targets, URLs and HTML tags before matching."""
    text = LIST_MARKER.sub("", line)
    text = LINK_TARGET.sub("]", text)
    text = URL.sub(" ", text)
    text = HTML_TAG.sub(" ", text)
    return text.replace("**", "").replace("__", "").strip()


OPEN_ARTICLE = re.compile(r"(?:^[\s>*+\-\d.)]*|[.!?]\s+)(?:A|An)\s+(?!(?:and|or|to|is|as|in|of|if|few|lot|bit|couple|number|pair|set)\b)[a-z]")


LONG_LINE = 2000


def chunks(text: str, size: int = LONG_LINE) -> list[str]:
    """Split a long line at spaces so each regex pass works on a bounded slice."""
    out, start = [], 0
    while len(text) - start > size:
        cut = text.rfind(" ", start, start + size)
        cut = start + size if cut <= start else cut
        out.append(text[start:cut])
        start = cut
    out.append(text[start:])
    return out


def scan_line(line: str, raw: str = "") -> list[tuple[str, str]]:
    """Return (checker id, message) pairs for one masked line. `raw` is the unmasked line.

    A line over LONG_LINE characters is scanned in slices, so the time stays linear in the line length.
    """
    if len(line) > LONG_LINE:
        seen: dict[str, str] = {}
        for piece in chunks(line):
            for checker, message in scan_line(piece, piece if WAIVER not in raw else piece + WAIVER):
                seen.setdefault(checker, message)
        return list(seen.items())
    stripped = line.strip()
    if not stripped or stripped.startswith("|") or re.match(r"^#{1,6}\s", stripped):
        return []
    text = clean(line)
    hits: list[tuple[str, str]] = []
    for m in SPACED_DASH.finditer(text):
        if m.group(1)[-1].isdigit() and m.group(2)[0].isdigit():
            continue
        hits.append(("prose.spaced-dash", "spaced hyphen used as a dash: use a comma, a period or parentheses"))
        break
    if COMMA_NOT.search(text) or TWO_BEAT.search(text) or CROSS_BEAT.search(text) or NOT_JUST.search(text):
        hits.append(("prose.x-not-y", "X-not-Y contrast: state the positive fact only"))
    if INLINE_COLON.search(CONVENTIONAL_PREFIX.sub("", text)):
        hits.append(("prose.inline-list-colon",
                     "colon inside a sentence: write the sentence with and, or and other linking words; end a line with the colon only to start a bullet list"))
    if (PRONOUN_START.search(text) or DEMONSTRATIVE_START.search(text) or PRONOUN_MID.search(text)
            or IT_MID.search(text)):
        hits.append(("prose.back-reference", "back-reference pronoun: repeat the noun or merge the verbs"))
    m = QUANTIFIER.search(text)
    if m and WAIVER not in (raw or line):
        hits.append(("prose.quantifier",
                     f"sweeping quantifier {m.group(1)!r}: name the items, or mark a stated universal rule with {WAIVER}"))
    if OPEN_ARTICLE.search(text):
        hits.append(("prose.opening-article",
                     "sentence opens with A or An: use the, or drop the article, and name the known item"))
    if any(p.search(text) for p in APHORISM):
        hits.append(("prose.aphorism", "aphorism formula: state the accurate fact in plain words"))
    if PRECISION.search(text) and not EVIDENCE.search(raw or line):
        hits.append(("prose.precision",
                     "figure, duration or hash with no evidence on the line: cite the command or file, or mark (unverified)"))
    if SEQUENCE.search(text):
        hits.append(("prose.sequence-word", "sequence word inside the sentence: write 'Then,' at the start"))
    return hits


def skip_front_matter(lines: list[str]) -> int:
    """Index of the first line after a leading YAML block, or 0 when there is none."""
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return i + 1
    return 0


def scan(masked: str, raw: str) -> list[tuple[int, str, str]]:
    """Return (line number, checker id, message) for every hit in a masked document."""
    masked_lines, raw_lines = masked.splitlines(), raw.splitlines()
    start = skip_front_matter(raw_lines)
    out = []
    for i in range(start, len(masked_lines)):
        original = raw_lines[i] if i < len(raw_lines) else ""
        for checker, message in scan_line(masked_lines[i], original):
            out.append((i + 1, checker, message))
    return out
