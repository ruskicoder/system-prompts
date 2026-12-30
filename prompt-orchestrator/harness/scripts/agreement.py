"""Agreement phrases the user banned ("you're right" and close variants), and how to cut them from a reply.

The list is closed on purpose: a paraphrase passes. Text inside quotation marks or code stays as written.
`harness/scripts/agreement.py` is the same file for the harness hooks; a test keeps the two equal.
"""
from __future__ import annotations

import re

ADVERB = r"(?:absolutely|completely|totally|entirely|quite|exactly|partly|probably|also|both|so)\s+"
PHRASE = (rf"(?:you(?:['\u2019]re|\s+are|\s+were)\s+(?:{ADVERB})?(?:right|correct)|you\s+reckon\s+right|right\s+you\s+are)"
          r"(?!\s+(?:now|here|there|away|after|before|beside|next|at\s+the|on\s+(?:time|track|schedule))\b)(?![\w-])")
FIND = re.compile(rf"\b{PHRASE}", re.I)
MASK = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|\u201c[^\u201d\n]*\u201d|^[ \t]*>.*?$", re.S | re.M)
ABOUT = r"(?:\s+(?:about|on|in|to|with)\b[^.!?,:;\n*]*)?"
CUTS = [
    re.compile(rf"\b{PHRASE}\s+that\s+", re.I),                                        # "... that B is risky"
    re.compile(rf"\b{PHRASE}{ABOUT}(?:,\s*(?:(?:and|but|so)\s+)?|\s*[:;]\s*|\s+(?:and|but|so)\s+|\s+-\s+)", re.I),
    re.compile(rf"(?:,?\s+(?:and|but|because|as)\s+|,\s*)?\b{PHRASE}{ABOUT}(?=[.!?*\n]|$)", re.I),
    FIND,
]


def _masked(text: str) -> str:
    """The text with quoted and code parts blanked, at the same length."""
    return MASK.sub(lambda m: re.sub(r"[^\n]", "\0", m[0]), text)


def found(text: str) -> str:
    """The first banned phrase, or nothing."""
    hit = FIND.search(_masked(text or ""))
    return hit[0] if hit else ""


def cut(text: str) -> str:
    """The text without the phrases. The next word starts the sentence when the phrase did."""
    while True:
        view = _masked(text)
        hit = next((m for m in (rule.search(view) for rule in CUTS) if m), None)
        if not hit:
            return text
        head, tail = text[:hit.start()], text[hit.end():]
        if not head.strip() or re.search(r"(?:[.!?:]\s+|\n\s*|\*\*|[-*]\s+|\d\.\s+)$", head):
            tail = re.sub(r"^[.!?]+(?:[ \t]+|(?=\*|\n|$))", "", tail)
            tail = re.sub(r"^(\W*)([a-z])", lambda m: m[1] + m[2].upper(), tail, count=1) if tail[:1] != "\n" else tail
        text = re.sub(r"\*\*[ \t]*\*\*[ \t]*", "", head + tail)
