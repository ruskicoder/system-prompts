#!/usr/bin/env python3
"""Extract user-facing strings from locale files and UI templates so the prose checks can read them.

check.py scans prose files directly and code files on comment lines only. Word lists that ship in the
interface live elsewhere: locale JSON and YAML, and string literals or text nodes in templates. This module
returns (line number, text) pairs for those strings. Standard library only.

A path qualifies when it is
  - a .json, .yml, .yaml or .properties file under a locale, i18n, l10n, lang, messages, strings,
    translations or copy folder or file name, or
  - a .tsx, .jsx, .vue, .svelte, .html or .htm template, or a .js or .ts file under such a folder, or
  - a .toml or .rs file under such a folder. TOML values are read through tomllib. Rust reads the single-line
    string literals of the file. A repository can add folders with `ui_paths = ["src/copy/"]` in .harness.toml.
"""

from __future__ import annotations

import json
import re
import tomllib
from functools import lru_cache
from pathlib import Path

UI_PATH = re.compile(r"(^|/)(locales?|i18n|l10n|lang|languages|messages|strings|translations|copy)(/|\.|$)", re.IGNORECASE)
LOCALE_SUFFIXES = {".json", ".yml", ".yaml", ".properties", ".toml"}
TEMPLATE_SUFFIXES = {".tsx", ".jsx", ".vue", ".svelte", ".html", ".htm"}
SCRIPT_SUFFIXES = {".js", ".ts", ".mjs", ".cjs", ".rs"}
MIN_WORDS = 3

TEXT_NODE = re.compile(r">\s*([^<>{}\n]{12,}?)\s*<")
ATTRIBUTE = re.compile(r"""\b(?:aria-label|title|placeholder|alt|label|description|helperText|tooltip)\s*=\s*["']([^"']{8,})["']""")
LITERAL = re.compile(r"""(["'`])((?:(?!\1)[^\\\n]|\\.){12,}?)\1""")
RUST_LITERAL = re.compile(r'''r(#*)"(.*?)"\1|"((?:[^"\\\n]|\\.)*)"''')
PLACEHOLDER = re.compile(r"\{[^{}]*\}|\\[nrt]")
YAML_VALUE = re.compile(r"""^\s*(?:-\s+)?[\w.\-"']+\s*[:=]\s*(?:["'](.*)["']|([^#\n]+?))\s*$""")


@lru_cache(maxsize=8)
def configured_paths(cwd: str) -> tuple[str, ...]:
    """Folders named by `ui_paths` in the nearest .harness.toml at or above the working directory."""
    for folder in (Path(cwd), *Path(cwd).parents):
        config = folder / ".harness.toml"
        if config.is_file():
            try:
                paths = tomllib.loads(config.read_text(encoding="utf-8")).get("ui_paths", [])
            except (OSError, ValueError):
                return ()
            return tuple(str(p).replace("\\", "/") for p in paths if isinstance(p, str))
    return ()


def applies(path: str) -> bool:
    suffix = Path(path).suffix.lower()
    if suffix in TEMPLATE_SUFFIXES:
        return True
    posix = path.replace("\\", "/")
    if suffix not in (LOCALE_SUFFIXES | SCRIPT_SUFFIXES):
        return False
    return bool(UI_PATH.search(posix)) or any(posix.startswith(p) or f"/{p}" in posix for p in configured_paths(str(Path.cwd())))


def looks_like_copy(text: str) -> bool:
    """Keep sentences and phrases; drop class lists, selectors, paths and identifiers."""
    words = text.split()
    if len(words) < MIN_WORDS:
        return False
    if re.search(r"[{}<>$]|://|\\|^\s*[./#@]", text):
        return False
    return bool(re.search(r"[A-Z]", text)) or bool(re.search(r"[.,!?;]", text))


def locate(lines: list[str], needle: str, start: int) -> int:
    probe = needle[:24]
    for i in range(start, len(lines)):
        if probe in lines[i]:
            return i + 1
    return start + 1


def walk(node, out: list[str]) -> None:
    if isinstance(node, str):
        out.append(node)
    elif isinstance(node, dict):
        for value in node.values():
            walk(value, out)
    elif isinstance(node, list):
        for value in node:
            walk(value, out)


def extract(path: str, text: str) -> list[tuple[int, str]]:
    suffix = Path(path).suffix.lower()
    lines = text.splitlines()
    found: list[tuple[int, str]] = []
    if suffix == ".toml":
        try:
            strings = []
            walk(tomllib.loads(text), strings)
        except ValueError:
            return []
        cursor = 0
        for value in strings:
            if looks_like_copy(value):
                number = locate(lines, value, cursor)
                cursor = number - 1
                found.append((number, value))
        return found
    if suffix == ".json":
        try:
            strings: list[str] = []
            walk(json.loads(text), strings)
        except ValueError:
            return []
        cursor = 0
        for s in strings:
            if looks_like_copy(s):
                number = locate(lines, s, cursor)
                cursor = number - 1
                found.append((number, s))
        return found
    for number, line in enumerate(lines, start=1):
        if suffix in {".yml", ".yaml", ".properties"}:
            m = YAML_VALUE.match(line)
            value = (m.group(1) or m.group(2) or "").strip() if m else ""
            if value and looks_like_copy(value):
                found.append((number, value))
            continue
        if suffix == ".rs":
            if line.lstrip().startswith("//"):
                continue
            for m in RUST_LITERAL.finditer(line):
                value = PLACEHOLDER.sub("X", m.group(2) if m.group(2) is not None else m.group(3) or "").strip()
                if looks_like_copy(value):
                    found.append((number, value))
            continue
        candidates = [m.group(1) for m in TEXT_NODE.finditer(line)] + [m.group(1) for m in ATTRIBUTE.finditer(line)]
        candidates += [m.group(2) for m in LITERAL.finditer(line)]
        for value in candidates:
            if looks_like_copy(value):
                found.append((number, value.strip()))
    return found
