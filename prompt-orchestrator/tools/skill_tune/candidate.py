"""Editable files, protected paths, candidate ids and the size budget (spec 3.4, 3.9, 5.1 to 5.3).

Paths are relative to prompt-orchestrator/ and use forward slashes.
"""
from __future__ import annotations

import difflib
import fnmatch
import math
import re
from pathlib import Path, PurePosixPath

from . import sha256

# Spec 5.1 as data. An agent-prompt kind is a later row here plus its eval wiring.
EDITABLE = {
    "skill": {
        "files": ("skills/{name}.md", "skills/{name}/references/*.md"),
        "front_matter_file": "skills/{name}.md",
        "front_matter_editable": ("description",),
        "evals": "evals/{name}",
    },
}

# Spec 5.2. A path matching one of these, or a file whose front matter says origin: third-party,
# is never part of a candidate.
PROTECTED = (
    "evals/**",
    "skills/skill-creator/**", "skills/skill-creator.md",
    "skills/validate_skills.py", "tools/validate_packs.py",
    "skills/ci-enforcement/**", ".github/**",
    "harness/scripts/**", "harness/profiles/**", "harness/HARNESS.md", "harness/critical.toml",
    "install/**", "tools/**",
    "AGENT.md", "AGENTS.md", "CLAUDE.md", "INTEGRATIONS.md",
    ".claude/**", ".agents/**", ".opencode/**", ".cursor/**", ".codex/**", ".gemini/**",
    ".windsurf/**", ".kiro/**", ".claude-plugin/**", "integrations/**",
    "skills/communication-tone.md", "skills/prose-and-wording.md",
    "skills/no-ai-trailer.md", "skills/build-discipline.md",
    "packs/**",
)

BODY_GROWTH = 0.10
DESCRIPTION_MAX = 1024
DESCRIPTION_GROWTH = 0.15

FRONT_MATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.S)


def path_matches(path: str, pattern: str) -> bool:
    """Glob match per path segment; `**` matches any number of segments."""
    def walk(parts: list[str], pats: list[str]) -> bool:
        if not pats:
            return not parts
        if pats[0] == "**":
            return any(walk(parts[i:], pats[1:]) for i in range(len(parts) + 1))
        return bool(parts) and fnmatch.fnmatchcase(parts[0], pats[0]) and walk(parts[1:], pats[1:])
    return walk(path.split("/"), pattern.split("/"))


def safe_relative(path: str) -> bool:
    pure = PurePosixPath(path)
    return bool(path) and not pure.is_absolute() and ".." not in pure.parts and "\\" not in path


def editable_patterns(kind: str, name: str) -> list[str]:
    return [p.format(name=name) for p in EDITABLE[kind]["files"]]


def is_editable(kind: str, name: str, path: str) -> bool:
    return safe_relative(path) and any(path_matches(path, p) for p in editable_patterns(kind, name))


def front_matter(text: str) -> tuple[list[str], str] | None:
    """(front matter lines, body) or None when the text has no front matter block."""
    match = FRONT_MATTER_RE.match(text)
    if not match:
        return None
    return match.group(1).splitlines(), text[match.end():]


def is_third_party(data: bytes) -> bool:
    parsed = front_matter(data.decode("utf-8", errors="replace"))
    return bool(parsed) and any(re.fullmatch(r"origin:\s*['\"]?third-party['\"]?\s*", line.strip())
                                for line in parsed[0])


def is_protected(path: str, data: bytes | None = None) -> bool:
    if not safe_relative(path) or any(path_matches(path, p) for p in PROTECTED):
        return True
    return data is not None and path.endswith(".md") and is_third_party(data)


def split_key_entries(lines: list[str], keys: tuple[str, ...]) -> tuple[list[str], dict[str, list[str]]]:
    """Separate the entries of `keys` (with their indented continuation lines) from the rest."""
    fixed: list[str] = []
    entries: dict[str, list[str]] = {}
    current = None
    for line in lines:
        if current and (line.startswith((" ", "\t")) or not line.strip()):
            entries[current].append(line)
            continue
        current = None
        key = line.split(":", 1)[0].strip()
        if ":" in line and not line.startswith((" ", "\t")) and key in keys:
            current = key
            entries[key] = [line]
        else:
            fixed.append(line)
    return fixed, entries


def description(text: str) -> str:
    """The front-matter description with whitespace collapsed and outer quotes removed."""
    parsed = front_matter(text)
    if not parsed:
        return ""
    _, entries = split_key_entries(parsed[0], ("description",))
    lines = entries.get("description", [])
    if not lines:
        return ""
    first = lines[0].split(":", 1)[1].strip()
    parts = ([] if first in (">", "|", ">-", "|-", ">+", "|+") else [first]) + [l.strip() for l in lines[1:]]
    value = " ".join(p for p in parts if p)
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return " ".join(value.split())


def read_files(po_root: Path, kind: str, name: str) -> dict[str, bytes]:
    files = {}
    for pattern in editable_patterns(kind, name):
        for path in sorted(po_root.glob(pattern)):
            if path.is_file():
                files[path.relative_to(po_root).as_posix()] = path.read_bytes()
    return files


def candidate_id(files: dict[str, bytes]) -> str:
    """First 16 hex of sha256 over the sorted (path, bytes) pairs, length-prefixed so pairs cannot blur."""
    blob = b"".join(f"{path}\0{len(files[path])}\0".encode("utf-8") + files[path] for path in sorted(files))
    return sha256(blob)[:16]


def body_bytes(kind: str, name: str, files: dict[str, bytes]) -> int:
    """Bytes of the main file below its front matter plus the bytes of every other editable file."""
    main = EDITABLE[kind]["front_matter_file"].format(name=name)
    total = 0
    for path, data in files.items():
        if path == main:
            parsed = front_matter(data.decode("utf-8", errors="replace"))
            total += len((parsed[1] if parsed else data.decode("utf-8", errors="replace")).encode("utf-8"))
        else:
            total += len(data)
    return total


def description_chars(kind: str, name: str, files: dict[str, bytes]) -> int:
    main = files.get(EDITABLE[kind]["front_matter_file"].format(name=name), b"")
    return len(description(main.decode("utf-8", errors="replace")))


def diff_stats(parent: dict[str, bytes], child: dict[str, bytes]) -> dict[str, dict[str, int]]:
    stats = {}
    for path in sorted(set(parent) | set(child)):
        if parent.get(path) == child.get(path):
            continue
        old = parent.get(path, b"").decode("utf-8", errors="replace").splitlines()
        new = child.get(path, b"").decode("utf-8", errors="replace").splitlines()
        added = removed = 0
        for line in difflib.unified_diff(old, new, lineterm="", n=0):
            if line.startswith("+") and not line.startswith("+++"):
                added += 1
            elif line.startswith("-") and not line.startswith("---"):
                removed += 1
        stats[path] = {"added": added, "removed": removed}
    return stats


def path_problems(kind: str, name: str, parent: dict[str, bytes], files: dict[str, bytes]) -> list[str]:
    """Section 5.3 check 1: the change stays inside the editable files and the editable front-matter keys."""
    problems = []
    for path in sorted(set(parent) | set(files)):
        if parent.get(path) == files.get(path):
            continue
        if not is_editable(kind, name, path):
            problems.append(f"outside-editable: {path}")
        if is_protected(path, files.get(path)) or is_protected(path, parent.get(path)):
            problems.append(f"protected: {path}")
    main = EDITABLE[kind]["front_matter_file"].format(name=name)
    if main not in files:
        problems.append(f"missing: {main}")
        return problems
    keys = EDITABLE[kind]["front_matter_editable"]
    new = front_matter(files[main].decode("utf-8", errors="replace"))
    old = front_matter(parent.get(main, b"").decode("utf-8", errors="replace"))
    if not new:
        problems.append(f"front-matter missing: {main}")
    elif old and split_key_entries(new[0], keys)[0] != split_key_entries(old[0], keys)[0]:
        problems.append(f"front-matter: a key other than {', '.join(keys)} changed in {main}")
    elif old and set(split_key_entries(new[0], keys)[1]) != set(split_key_entries(old[0], keys)[1]):
        problems.append(f"front-matter: {', '.join(keys)} added or removed in {main}")
    return problems


def size_problems(kind: str, name: str, champion: dict[str, bytes], files: dict[str, bytes]) -> list[str]:
    """Section 3.9: body growth and description length caps, measured against the champion."""
    problems = []
    body_cap = math.floor(body_bytes(kind, name, champion) * (1 + BODY_GROWTH))
    if body_bytes(kind, name, files) > body_cap:
        problems.append(f"size: body {body_bytes(kind, name, files)} bytes over the cap {body_cap}")
    desc = description_chars(kind, name, files)
    desc_cap = min(DESCRIPTION_MAX, math.floor(description_chars(kind, name, champion) * (1 + DESCRIPTION_GROWTH)))
    if desc > desc_cap:
        problems.append(f"size: description {desc} characters over the cap {desc_cap}")
    return problems
