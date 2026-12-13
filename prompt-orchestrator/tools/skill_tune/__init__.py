"""Gated tuning of one skill against the repository's own evals.

Run from prompt-orchestrator/ as `python3 -B -m tools.skill_tune <subcommand>`. The workflow
is workflows/skill-tuning.md. Standard library only. The tool writes under
ignore/skill-tune/, inside its git worktree and in temporary folders; it never commits,
pushes or merges.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True

RUNNER_VERSION = "1"


class Refusal(Exception):
    """A stop with a named result, such as holdout-too-small or evals-changed."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def sha256(data: bytes | str) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data) -> None:
    """Write through a temporary file and a rename, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)
