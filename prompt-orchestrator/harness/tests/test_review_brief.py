"""Tests of the clean-room review brief and verify steps. Run: python3 -B -m unittest discover -s harness/tests -v"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

HARNESS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS / "scripts"))

import harness_lib as h  # noqa: E402
import harnessctl  # noqa: E402
import review_brief  # noqa: E402

GIT = shutil.which("git")


def git(repo: Path, *args: str) -> str:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org")
    done = subprocess.run([GIT, *args], cwd=repo, capture_output=True, text=True, check=True, env=env)
    return done.stdout.strip()


@unittest.skipUnless(GIT, "git is required")
class ReviewBriefTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.tmp / "app"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "doc.md").write_text("one\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")
        (self.repo / "doc.md").write_text("two\n")
        git(self.repo, "commit", "-q", "-am", "change")
        self.head = git(self.repo, "rev-parse", "HEAD")
        patcher = mock.patch.object(h, "user_config_path", lambda: self.tmp / "user-harness.toml")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.environ.pop, "HARNESS_ORCHESTRATOR_ID", None)

    def brief(self, *extra: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        argv = ["review", "brief", "--repo", str(self.repo), "--range", f"{self.base}..{self.head}", *extra]
        with redirect_stdout(out), redirect_stderr(err):
            code = harnessctl.main(argv)
        return code, out.getvalue(), err.getvalue()

    def verify(self, report: str, ref: str = "HEAD") -> tuple[int, str]:
        path = self.tmp / "report.md"
        path.write_text(report)
        out = io.StringIO()
        with redirect_stdout(out):
            code = harnessctl.main(["review", "verify", "--repo", str(self.repo), "--report", str(path), "--ref", ref])
        return code, out.getvalue()

    def test_brief_names_head_base_and_orchestrator(self):
        code, text, _ = self.brief("--orchestrator", "live-id-1")
        self.assertEqual(0, code)
        self.assertIn(f"Reviewed head: {self.head}", text)
        self.assertIn(f"Reviewed base: {self.base}", text)
        self.assertIn("Live orchestrator session id: live-id-1", text)
        self.assertIn("unset, the lead chooses with the user", text)
        self.assertNotIn("Numbers, negations", text)

    def test_brief_without_orchestrator_id_stops(self):
        os.environ.pop("HARNESS_ORCHESTRATOR_ID", None)
        code, _, err = self.brief()
        self.assertEqual(2, code)
        self.assertIn("--orchestrator", err)

    def test_environment_supplies_the_orchestrator_id(self):
        os.environ["HARNESS_ORCHESTRATOR_ID"] = "env-id-2"
        code, text, _ = self.brief()
        self.assertEqual(0, code)
        self.assertIn("env-id-2", text)

    def test_repo_config_sets_rules_ledger_runner_and_profile(self):
        (self.repo / ".harness.toml").write_text(
            '[review]\nrules = ["docs/rules.md"]\nledger = "ignore/reviews"\nrunner = "cloud"\n'
            'model = "sonnet"\nprofile = "rewrite"\n')
        (self.tmp / "user-harness.toml").write_text('[review]\nrunner = "local-session"\naccount = "khang"\n')
        code, text, _ = self.brief("--orchestrator", "x")
        self.assertEqual(0, code)
        self.assertIn("- docs/rules.md", text)
        self.assertIn("ignore/reviews/", text)
        self.assertIn("runner=cloud model=sonnet account=khang", text)
        self.assertIn("Numbers, negations", text)

    def test_profile_flag_overrides_config(self):
        (self.repo / ".harness.toml").write_text('[review]\nprofile = "rewrite"\n')
        _, text, _ = self.brief("--orchestrator", "x", "--profile", "generic")
        self.assertNotIn("Numbers, negations", text)

    def test_verify_passes_only_for_clean_on_the_current_head(self):
        report = f"Verdict: CLEAN\nReviewed head: {self.head}\nReviewed base: {self.base}\n"
        code, out = self.verify(report)
        self.assertEqual(0, code)
        self.assertIn("ok", out)

    def test_a_push_after_the_verdict_voids_it(self):
        report = f"Verdict: CLEAN\nReviewed head: {self.head}\nReviewed base: {self.base}\n"
        (self.repo / "doc.md").write_text("three\n")
        git(self.repo, "commit", "-q", "-am", "push after review")
        code, out = self.verify(report)
        self.assertEqual(1, code)
        self.assertIn("the head moved", out)

    def test_findings_and_unsure_block_the_merge(self):
        for verdict in ("FINDINGS", "UNSURE"):
            code, out = self.verify(f"Verdict: {verdict}\nReviewed head: {self.head}\n")
            self.assertEqual(1, code)
            self.assertIn(verdict, out)

    def test_a_report_without_the_required_lines_blocks(self):
        self.assertEqual(1, self.verify(f"Reviewed head: {self.head}\n")[0])
        self.assertEqual(1, self.verify("Verdict: CLEAN\n")[0])

    def test_a_short_head_prefix_does_not_match(self):
        self.assertFalse(review_brief.heads_match(self.head[:6], self.head))
        self.assertTrue(review_brief.heads_match(self.head[:12], self.head))


if __name__ == "__main__":
    unittest.main()
