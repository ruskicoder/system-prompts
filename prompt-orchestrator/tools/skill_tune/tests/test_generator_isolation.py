"""The real tools/generate_integrations.py, run in a temporary worktree, leaves the shared checkout alone (AC 18)."""
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import PO_ROOT
from tools.skill_tune import worktree as wt


def status(top: Path) -> str:
    return subprocess.run(["git", "status", "--porcelain", "--ignored"], cwd=top, check=True,
                          capture_output=True, text=True).stdout


@unittest.skipUnless(importlib.util.find_spec("yaml"), "the generator needs PyYAML")
@unittest.skipUnless(shutil.which("git") and (PO_ROOT.parent / ".git").exists(), "needs the git checkout")
class GeneratorIsolationTest(unittest.TestCase):
    def test_generator_writes_only_inside_the_worktree(self):
        top, prefix = wt.layout(PO_ROOT)
        before = status(top)
        holder = Path(tempfile.mkdtemp(prefix="skilltune-wt-"))
        path = holder / "worktree"
        try:
            wt_po = wt.add(PO_ROOT, path, wt.git(PO_ROOT, "rev-parse", "HEAD").strip())
            self.assertEqual(path / prefix, wt_po)
            skill = wt_po / ".claude" / "skills" / "clean-code" / "SKILL.md"
            skill.unlink()
            wt.generate(wt_po)
            self.assertTrue(skill.exists())
            self.assertEqual(["worktree"], [p.name for p in holder.iterdir()])
        finally:
            wt.remove(PO_ROOT, path)
            shutil.rmtree(holder, ignore_errors=True)
        self.assertEqual(before, status(top))
        self.assertNotIn(str(path), wt.git(PO_ROOT, "worktree", "list"))


if __name__ == "__main__":
    sys.exit(unittest.main())
