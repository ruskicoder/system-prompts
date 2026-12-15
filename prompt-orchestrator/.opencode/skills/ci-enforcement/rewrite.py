#!/usr/bin/env python3
"""Display rewrite for chat replies: fix wording findings with a small model, then validate the result.

The MessageDisplay hook in guard.py calls rewrite() for a reply with findings. The model gets the text and
the findings. The result replaces the shown text only when the checks below pass, so a bad rewrite never
reaches the screen and the original shows instead. The transcript and the main model keep the original.

Checks on a rewrite:
  1. Every protected token (code span, URL, number, path) of the original appears in the rewrite, and none is new.
  2. The count of code fences and table rows is unchanged, and the length stays within 0.6 to 1.4 of the original.
  3. The content words that change stay under a bound, so a rewrite cannot add or drop facts.
  4. The rewrite has no gate finding left.

Standard library only. The model runs through the local `claude` CLI with the signed-in login:
PROSE_REWRITE_CLAUDE overrides the binary, PROSE_REWRITE_MODEL the model. CLAUDE_PROSE_REWRITE=1 is set in
the nested call so the guard skips its own hooks there.
"""

from __future__ import annotations

import collections
import concurrent.futures
import os
import re
import shutil
import subprocess
from typing import Callable

MODEL = "claude-haiku-5-5"
PROTECTED = re.compile(r"`[^`\n]+`|https?://\S+|(?<![\w.])\d[\d,.:%/-]*\w*|[\w.~-]*/[\w./~-]+")
WORD = re.compile(r"[a-z]{4,}")
STOP = set("""that this with from have been were will would could should there their they them then than what when which
while where into onto over also only just more most some such very each both either neither about after before because
between during under until your yours ours here these those does done doing make made makes many much like need needs
used uses using still same other another being""".split())
LENGTH_RANGE = (0.6, 1.4)
WORD_DRIFT = 0.25

PROMPT = """Rewrite the text between the markers so it fixes the wording findings listed below.

Rules:
- Keep every fact, number, name, path, URL, command and code span exactly as written.
- Keep the markdown structure and the order: headings, bullets, tables and code fences stay.
- Change only the sentences that carry a finding. Add no information, no new nouns and no commentary.
- Fix a pronoun by repeating the noun it points to. Fix a quantifier by deleting the word or using the plural noun alone.
  Fix a contrast pair by stating the positive fact and deleting the negated half.
- Avoid these shapes: the em dash; a spaced hyphen as a dash; "X, not Y" contrast; a colon before an inline
  list (put the items first as a condition, then the main clause); it, they, them, this or that pointing back
  at an earlier noun (repeat the noun); every, any, all, each, always or never as filler (name the items);
  openers such as "Let's"; aphorisms; a sentence that opens with A or An (use "the" or drop the article). Put time, place and condition at the start of the sentence.
- Output only the rewritten text, with no markers.

Findings:
{findings}

<<<TEXT
{text}
TEXT>>>"""


def protected_tokens(text: str) -> collections.Counter:
    return collections.Counter(m.group(0) for m in PROTECTED.finditer(text))


def content_words(text: str) -> set[str]:
    """Distinct content words, so a repeated noun (the fix for a back-reference pronoun) adds nothing."""
    return {w for w in WORD.findall(PROTECTED.sub(" ", text.lower())) if w not in STOP}


def preserved(original: str, rewritten: str) -> tuple[bool, str]:
    before, after = set(protected_tokens(original)), set(protected_tokens(rewritten))
    if before - after:
        return False, f"protected token lost: {sorted(before - after)[:3]}"
    if after - before:
        return False, f"protected token added: {sorted(after - before)[:3]}"
    if original.count("```") != rewritten.count("```"):
        return False, "code fence count changed"
    rows = lambda t: sum(1 for line in t.splitlines() if line.lstrip().startswith("|"))  # noqa: E731
    if rows(original) != rows(rewritten):
        return False, "table row count changed"
    ratio = len(rewritten) / max(len(original), 1)
    if not LENGTH_RANGE[0] <= ratio <= LENGTH_RANGE[1]:
        return False, f"length ratio {ratio:.2f} outside {LENGTH_RANGE}"
    old, new = content_words(original), content_words(rewritten)
    bound = max(3, int(WORD_DRIFT * len(old)))
    added, dropped = len(new - old), len(old - new)
    if added > bound or dropped > bound:
        return False, f"content words changed too much (added {added}, dropped {dropped}, bound {bound})"
    return True, ""


def call_model(prompt: str, timeout: int) -> str | None:
    binary = os.environ.get("PROSE_REWRITE_CLAUDE") or shutil.which("claude")
    if not binary:
        return None
    argv = [binary, "-p", "--model", os.environ.get("PROSE_REWRITE_MODEL", MODEL), "--setting-sources", "",
            "--tools", "", "--no-session-persistence", "--disable-slash-commands", "--strict-mcp-config", "--effort", "low",
            "--output-format", "text"]
    try:
        out = subprocess.run(argv, input=prompt, capture_output=True, text=True, timeout=timeout,
                             env={**os.environ, "CLAUDE_PROSE_REWRITE": "1"})
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else None


def rewrite(text: str, findings_of: Callable[[str], list[tuple[int, str, str]]], attempts: int = 3,
            timeout: int = 40) -> tuple[str | None, str]:
    """Return (rewritten text or None, outcome). `findings_of` returns (line, rule, message) triples."""
    findings = findings_of(text)
    if not findings:
        return None, "clean"
    outcome, base = "no model output", text
    for _ in range(attempts):
        src = base.split("\n")
        listing = "\n".join(f"- line {n} [{rule}] {message}\n  text: {src[n - 1].strip()[:200] if 0 < n <= len(src) else ''}"
                            for n, rule, message in findings[:20])
        candidate = call_model(PROMPT.format(findings=listing, text=base), timeout)
        if candidate is None:
            return None, outcome
        ok, why = preserved(text, candidate)
        if not ok:
            outcome = f"rejected: {why}"
            continue
        left = findings_of(candidate)
        if not left:
            return candidate, "rewritten"
        outcome, findings, base = f"rejected: {len(left)} finding(s) left", left, candidate
    return None, outcome


def split_blocks(text: str) -> list[tuple[int, int]]:
    """Line spans (start, end exclusive) of blank-line separated blocks; a code fence stays in one block."""
    lines = text.split("\n")
    spans, start, fenced = [], None, False
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            if start is None:
                start = i
            continue
        if not fenced and not line.strip():
            if start is not None:
                spans.append((start, i))
                start = None
        elif start is None:
            start = i
    if start is not None:
        spans.append((start, len(lines)))
    return spans


def rewrite_blocks(text: str, findings_of: Callable[[str], list[tuple[int, str, str]]], workers: int = 4,
                   attempts: int = 3, timeout: int = 40) -> tuple[str | None, str]:
    """Rewrite only the blocks that carry findings, in parallel; a block that fails validation stays as written."""
    lines = text.split("\n")
    spans = split_blocks(text)
    jobs = {}
    for span in spans:
        block = "\n".join(lines[span[0]:span[1]])
        if findings_of(block):
            jobs[span] = block
    if not jobs:
        return None, "clean"
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        done = {span: pool.submit(rewrite, block, findings_of, attempts, timeout) for span, block in jobs.items()}
        results = {span: future.result() for span, future in done.items()}
    out, fixed = list(lines), 0
    for (start, end), (new, _) in sorted(results.items(), reverse=True):
        if new is not None:
            out[start:end] = new.split("\n")
            fixed += 1
    if not fixed:
        return None, "; ".join(sorted({why for _, why in results.values()}))
    return "\n".join(out), "rewritten" if fixed == len(jobs) else f"partial {fixed} of {len(jobs)}"
