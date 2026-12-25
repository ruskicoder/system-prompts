"""Shell variable resolution and the prose guard over the harness commands."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest

from gov import WORK, Gov
from test_harness import ROOT

import risk

GUARD = ROOT / "skills" / "ci-enforcement" / "guard.py"


class VariableTests(Gov):
    """3. A variable path is resolved from the same command, else judged without a drift claim."""

    def setUp(self):
        super().setUp()
        self.role()
        self.contract("src")

    def test_03_assigned_variables_are_resolved(self):
        for command in ('H=/tmp/po-h; echo x > "$H/notes.md"', "H=/tmp/po-h && mkdir -p ${H}/a && touch $H/a/b",
                        "export OUT=src; echo x > $OUT/new.py", 'D=$(mktemp -d); echo x > "$D/f"; rm -rf "$D"'):
            with self.subTest(command=command):
                found = self.bash(command)
                self.assertNotEqual("deny", self.decision(found), found)
                self.assertNotEqual("ask", self.decision(found), found)
        self.assertIn("outside the proposed scope", self.note(self.bash("T=docs; echo x > $T/d.md")))

    def test_03_an_unknown_variable_is_no_drift_and_stays_careful(self):
        for command in ('echo x > "$H/notes.md"', "cp src/a.py $DEST/a.py", "cd $SOMEWHERE && touch f"):
            with self.subTest(command=command):
                self.assertPasses(self.bash(command))
                self.assertEqual(2, risk.evaluate("Bash", {"command": command}, self.repo, home=self.repo).tier)
        self.assertPasses(self.bash("rm -rf $UNKNOWN/build"))
        self.assertEqual("ask", self.decision(self.bash("rm -rf $UNKNOWN/")))
        self.assertEqual("ask", self.decision(self.bash("S=$HOME/.claude; echo x > $S/settings.json")))


class ProseTests(Gov):
    """4. Text the harness asks a model to write passes this repository's prose guard."""

    def guard(self, tool, tool_input):
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input,
                   "cwd": str(self.repo)}
        done = subprocess.run([sys.executable, "-B", str(GUARD)], input=json.dumps(payload), capture_output=True,
                              text=True, env={**self.env, "PROSE_GUARD_STATE": str(self.home / "guard")}, timeout=60)
        return done.returncode, done.stderr


    def test_04_park_and_decide_commands_pass_the_guard(self):
        for rest in ('park --question "Should the branch be merged today?"',
                     'decide "Kept the old name of the function" --undo "Rename the function back"',
                     'intent propose --restate "Fix the parser bug" --path src'):
            with self.subTest(rest=rest):
                code, message = self.guard("Bash", {"command": f"python3 /x/harnessctl.py {rest}"})
                self.assertEqual(0, code, message)


if __name__ == "__main__":
    unittest.main()
