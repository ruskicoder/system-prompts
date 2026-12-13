"""The auth preflight and the scoped Meta allow rules, against the fake claude."""
import json
import os
import unittest

from helpers import FakeClaude
from tools.skill_tune.procs import ProcessTable, RunnerError
from tools.skill_tune.runners import META_ALLOWED, META_TOOLS, meta_command, preflight


class PreflightTest(FakeClaude):
    def setUp(self):
        super().setUp()
        self.table = ProcessTable(self.tmp / "procs.json")

    def test_a_working_login_passes(self):
        preflight(self.table, "sonnet", self.tmp / "pre")
        calls = self.fake_calls(preflight=True)
        self.assertEqual(1, len(calls))
        self.assertIn("--setting-sources", calls[0]["args"])
        self.assertEqual({}, json.loads((self.tmp / "procs.json").read_text()))

    def test_an_expired_login_raises_with_the_reason(self):
        os.environ["FAKE_CLAUDE_AUTH_FAIL"] = "1"
        with self.assertRaises(RunnerError) as caught:
            preflight(self.table, "sonnet", self.tmp / "pre")
        self.assertIn("OAuth session expired", str(caught.exception))

    def test_every_allow_rule_stays_inside_the_scratch_folder(self):
        self.assertEqual(len(META_TOOLS), len(META_ALLOWED))
        for rule in META_ALLOWED:
            tool, _, scope = rule.partition("(")
            self.assertIn(tool, META_TOOLS)
            self.assertTrue(scope.startswith("./"), rule)  # relative to the scratch folder
            self.assertNotIn("..", rule)
        self.assertEqual(["Edit(./edit/**)", "Write(./edit/**)"],
                         [r for r in META_ALLOWED if r.startswith(("Edit", "Write"))])
        cmd = meta_command("PROMPT", "sonnet")
        allowed = cmd[cmd.index("--allowedTools") + 1:]
        self.assertEqual(list(META_ALLOWED), allowed)
        for bare in META_TOOLS:
            self.assertNotIn(bare, allowed)  # no bare tool name that would allow every path


if __name__ == "__main__":
    unittest.main()
