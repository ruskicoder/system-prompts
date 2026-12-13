"""The run's git worktree: base commit, candidate files, generation, pre-checks and the patch (spec 5.3, 6.3, 6.4).

The shared checkout only gains the worktree folder under ignore/skill-tune/ and git's own
worktree record inside .git. Generation and pre-checks run inside the worktree.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from . import Refusal
from .candidate import editable_patterns

BASE_REF = "master"
GENERATE_TIMEOUT = 600


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if done.returncode != 0:
        raise Refusal("git-failed", f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def layout(po_root: Path) -> tuple[Path, str]:
    """(repository top level, path of prompt-orchestrator/ inside it, '' at the top)."""
    top = Path(git(po_root, "rev-parse", "--show-toplevel").strip()).resolve()
    rel = po_root.resolve().relative_to(top).as_posix()
    return top, "" if rel == "." else rel


def base_commit(po_root: Path) -> str:
    return git(po_root, "rev-parse", "--verify", BASE_REF + "^{commit}").strip()


def add(po_root: Path, path: Path, commit: str) -> Path:
    """Create the worktree at `commit` and return its prompt-orchestrator/ folder."""
    _, prefix = layout(po_root)
    git(po_root, "worktree", "add", "--detach", str(path), commit)
    return path / prefix if prefix else path


def remove(po_root: Path, path: Path) -> None:
    if path.exists():
        git(po_root, "worktree", "remove", "--force", str(path))


def write_candidate(wt_po: Path, kind: str, name: str, files: dict[str, bytes]) -> None:
    """Replace the editable files in the worktree with the candidate's files."""
    for pattern in editable_patterns(kind, name):
        for path in wt_po.glob(pattern):
            if path.is_file():
                path.unlink()
    for rel, data in files.items():
        target = wt_po / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def generate(wt_po: Path) -> None:
    """Run the integration generator inside the worktree; it rewrites .claude/skills/ there."""
    done = subprocess.run([sys.executable, "-B", "tools/generate_integrations.py"], cwd=wt_po,
                          capture_output=True, text=True, timeout=GENERATE_TIMEOUT)
    if done.returncode != 0:
        raise Refusal("generate-failed", done.stderr.strip()[-500:])


def prechecks(wt_po: Path, kind: str, name: str, changed: list[str]) -> list[str]:
    """Checks 2 and 3 of section 5.3, on the candidate files already written to the worktree."""
    problems = []
    main = f"skills/{name}.md"
    done = subprocess.run([sys.executable, "-B", "skills/validate_skills.py", main], cwd=wt_po,
                          capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        problems.append("validate_skills.py: " + (done.stdout + done.stderr).strip()[-500:])
    present = [p for p in changed if (wt_po / p).is_file()]
    if present:
        done = subprocess.run([sys.executable, "-B", "skills/ci-enforcement/check.py", "prose", *present],
                              cwd=wt_po, capture_output=True, text=True, timeout=300)
        if done.returncode != 0:
            problems.append("prose gate: " + (done.stdout + done.stderr).strip()[-500:])
    return problems


def promotion_patch(wt_po: Path, kind: str, name: str, files: dict[str, bytes], base: str) -> str:
    """git diff from the base commit to the candidate's files, paths from the repository top."""
    write_candidate(wt_po, kind, name, files)
    pathspecs = [f":(glob){p}" for p in editable_patterns(kind, name)]
    git(wt_po, "add", "-A", "--", *pathspecs)
    return git(wt_po, "diff", "--cached", "--no-color", "--binary", base, "--", *pathspecs)
