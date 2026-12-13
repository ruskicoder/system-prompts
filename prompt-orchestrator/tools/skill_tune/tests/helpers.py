"""Shared test setup: import path, the fixture repository and the fake `claude` on PATH.

No test starts a real `claude`: FakeClaude puts the fixture fake first on PATH and fails the
test before any run when `claude` still resolves to another program.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
FIXTURES = TESTS / "fixtures"
PO_ROOT = TESTS.parents[2]  # prompt-orchestrator/
sys.path.insert(0, str(PO_ROOT))
sys.dont_write_bytecode = True

SKILL_CREATOR_FILES = ("scripts/__init__.py", "scripts/run_eval.py", "scripts/utils.py", "agents/grader.md")


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout


def make_repo(parent: Path) -> Path:
    """A git repository on master shaped like ours; returns its prompt-orchestrator/ folder."""
    top = parent / "repo"
    shutil.copytree(FIXTURES / "repo", top)
    po = top / "prompt-orchestrator"
    for rel in SKILL_CREATOR_FILES:
        target = po / "skills" / "skill-creator" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PO_ROOT / "skills" / "skill-creator" / rel, target)
    git(top, "init", "-q", "-b", "master")
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "fixture")
    return po


def snapshot_tree(top: Path) -> dict[str, tuple[int, int]]:
    """(size, mtime) of every file in the working tree outside .git."""
    files = {}
    for path in top.rglob("*"):
        rel = path.relative_to(top)
        if rel.parts[0] == ".git" or not path.is_file():
            continue
        st = path.stat()
        files[rel.as_posix()] = (st.st_size, st.st_mtime_ns)
    return files


class FakeClaude(unittest.TestCase):
    """Base class: a temp folder, the fake on PATH, a log of fake invocations and no memory floor."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="skilltune-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "claude"
        shutil.copy2(FIXTURES / "fake_claude.py", fake)
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        self.log = self.tmp / "fake-claude.log"
        old = {k: os.environ.get(k) for k in ("PATH", "FAKE_CLAUDE_LOG", "FAKE_CLAUDE_SLEEP", "FAKE_CLAUDE_FAIL", "FAKE_CLAUDE_AUTH_FAIL")}

        def restore() -> None:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.addCleanup(restore)
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
        os.environ["FAKE_CLAUDE_LOG"] = str(self.log)
        os.environ.pop("FAKE_CLAUDE_SLEEP", None)
        os.environ.pop("FAKE_CLAUDE_FAIL", None)
        os.environ.pop("FAKE_CLAUDE_AUTH_FAIL", None)
        if shutil.which("claude") != str(fake):
            self.fail(f"claude resolves to {shutil.which('claude')}, not the fake")
        from tools.skill_tune import procs
        floor = procs.MIN_AVAILABLE_MB
        procs.MIN_AVAILABLE_MB = 0
        self.addCleanup(setattr, procs, "MIN_AVAILABLE_MB", floor)

    def fake_calls(self, event: str = "start", preflight: bool = False) -> list[dict]:
        """Fake invocations with the given event. The preflight call has no tools and is left out unless asked."""
        import json
        if not self.log.exists():
            return []
        calls = [json.loads(line) for line in self.log.read_text().splitlines() if f'"event": "{event}"' in line]
        return [c for c in calls if (c["tools"] == [""]) == preflight]
