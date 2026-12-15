#!/usr/bin/env python3
"""Merge gate: refuse a merge when the pull request text or the added diff text fails the prose checks.

The orchestrator's merge routine runs this before `gh pr merge` or `fj pr merge`. The gate takes files, so
any forge works: the caller fetches the title, body and unified diff with its own tool.

    merge_gate.py --title-file t.txt --body-file b.txt --diff-file pr.diff [--repo .]

Exit 0 when the gate passes, 1 on a finding, 2 on a usage error. Findings use the edit-gate rules of check.py:
the hard rules, the Addendum A shapes, aphorisms and exemption markers. Only lines the diff adds are scanned,
so older text in touched files stays out of the verdict. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check  # noqa: E402

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def parse_diff(diff: str) -> dict[str, list[tuple[int, str]]]:
    """Map each new-side path to its added (line number, text) pairs; deleted files are skipped."""
    files: dict[str, list[tuple[int, str]]] = {}
    current, number = None, 0
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[4:].strip()
            current = None if path == "/dev/null" else path.removeprefix("b/")
            files.setdefault(current, []) if current else None
        elif line.startswith("--- "):
            continue
        elif (m := HUNK.match(line)):
            number = int(m.group(1)) - 1
        elif current is not None and line.startswith("+"):
            number += 1
            files[current].append((number, line[1:]))
        elif current is not None and not line.startswith(("-", "\\")):
            number += 1
    return files


def diff_findings(diff: str) -> list[tuple[str, check.Finding]]:
    found = []
    for name, added in parse_diff(diff).items():
        if not check.scannable(name) or not added:
            continue
        # Rebuild the new text as the lines the diff adds, kept at their line numbers, so the scanners
        # see prose exactly as written and findings point at the real line.
        size = max(n for n, _ in added)
        lines = [""] * size
        for n, text in added:
            lines[n - 1] = text
        text = "\n".join(lines) + "\n"
        found += [(name, f) for f in check.added_findings(name, "", text) if f.checker in check.EDIT_GATES]
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--title-file")
    parser.add_argument("--body-file")
    parser.add_argument("--diff-file")
    args = parser.parse_args(argv)
    if not (args.title_file or args.body_file or args.diff_file):
        parser.error("give at least one of --title-file, --body-file or --diff-file")
    problems: list[str] = []
    for label, name in (("title", args.title_file), ("body", args.body_file)):
        if name:
            text = Path(name).read_text(encoding="utf-8", errors="replace")
            problems += [f"pull request {label} line {f.line} [{f.checker}] {f.message}"
                         for f in check.prose_findings(f"pull-request-{label}", text) if f.checker in check.EDIT_GATES]
    if args.diff_file:
        problems += [f"{name}:{f.line} [{f.checker}] {f.message}"
                     for name, f in diff_findings(Path(args.diff_file).read_text(encoding="utf-8", errors="replace"))]
    if problems:
        print("merge gate: refused.\n" + "\n".join(f"  {p}" for p in problems[:40])
              + (f"\n  ... and {len(problems) - 40} more" if len(problems) > 40 else "")
              + "\nFix the text on the branch or in the PR, then run the gate again.", file=sys.stderr)
        return 1
    print("merge gate: passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
