#!/usr/bin/env python3
"""Writes src/banned_data.rs from banned_phrase_scan.py, or checks that the file is current.

The Rust port keeps the phrase list and the structural patterns as data. The script reads the two
lists from the Python source of truth, so a changed list shows up as a diff in the Rust data file.
The parity test runs the script with --check.

    python3 -B gen_banned_data.py          write src/banned_data.rs
    python3 -B gen_banned_data.py --check  exit 1 when src/banned_data.rs differs
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "human" / "scripts"))

import banned_phrase_scan as scan  # noqa: E402

TARGET = HERE / "src" / "banned_data.rs"


def optional(text):
    return "None" if text is None else f"Some({json.dumps(text, ensure_ascii=False)})"


def raw(text: str) -> str:
    fence = "#"
    while '"' + fence in text:
        fence += "#"
    return f'r{fence}"{text}"{fence}'


def render() -> str:
    lines = [
        "//! The module holds BANNED_PHRASES and STRUCTURAL_PATTERNS of banned_phrase_scan.py in the order of the source.",
        "//! The script gen_banned_data.py generates the module. The parity test fails when the file differs from the Python lists.",
        "",
        "#![cfg_attr(rustfmt, rustfmt::skip)]",
        "",
        "pub const PHRASES: &[(&str, &str, &str, Option<&str>)] = &[",
    ]
    for phrase, info in scan.BANNED_PHRASES.items():
        lines.append(
            f"    ({json.dumps(phrase, ensure_ascii=False)}, {json.dumps(info['category'])}, "
            f"{json.dumps(info['severity'])}, {optional(info['suggestion'])}),")
    lines += ["];", "", "pub const STRUCTURAL: &[(&str, &str, &str, &str)] = &["]
    for item in scan.STRUCTURAL_PATTERNS:
        if int(item.get("min_matches", "1")) != 1:
            raise SystemExit("error: min_matches above 1 has no Rust support yet")
        lines.append(
            f"    ({raw(item['pattern'])}, {json.dumps(item['category'])}, "
            f"{json.dumps(item['severity'])}, {json.dumps(item['suggestion'])}),")
    lines.append("];")
    return "\n".join(lines) + "\n"


def main() -> int:
    text = render()
    if "--check" in sys.argv:
        if TARGET.read_text(encoding="utf-8") != text:
            print(f"error: {TARGET} is stale; run gen_banned_data.py", file=sys.stderr)
            return 1
        return 0
    TARGET.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
