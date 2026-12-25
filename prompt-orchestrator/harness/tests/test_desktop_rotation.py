"""Defects found by the first desktop rotation, one group per report item."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest

from gov import WORK, Gov
from test_harness import ROOT, h

import ledger
import risk

START_TOOL = "mcp__ccd_session__start_session"
GUARD = ROOT / "skills" / "ci-enforcement" / "guard.py"


class StartTests(Gov):
    """1. The desktop app refuses `user_asked` on a turn no user message started."""

    def setUp(self):
        super().setUp()
        self.handover()
        self.percent(66)

    def start(self, **changes):
        given = {"initiation": "own_initiative", "context": "fresh", "title": "Successor",
                 "prompt": "harness takeover: orch", "background": "x" * 100, **changes}
        return self.gate(START_TOOL, {k: v for k, v in given.items() if v is not None}, tool_use_id="tu1")

    def test_01_a_card_is_completed_and_does_not_end_the_push(self):
        self.assertEqual("allow", self.decision(self.start()))
        self.assertNotIn("handed_over", self.ctx().rot)
        self.assertEqual("block", self.stop()["decision"])
        self.assertPasses(self.gate(START_TOOL, {"proposal_id": "task_1"}))

    def test_01_a_refused_start_keeps_the_push(self):
        self.start(initiation="user_asked")
        self.assertEqual({}, self.stop())
        with self.transcript.open("a") as out:
            out.write(json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tu1", "is_error": True}]}}) + "\n")
        self.assertEqual("block", self.stop()["decision"])

    def test_01_the_reason_names_the_start_the_detach_and_the_fallback(self):
        reason = self.stop()["reason"]
        for part in ("user_asked", "detach_session", "harness takeover: orch"):
            self.assertIn(part, reason)


class ContractTests(Gov):
    """2. A snapshot gives a session a lineage, and no contract duty with it."""

    def test_02_a_session_that_only_snapshot_has_no_contract_duty(self):
        self.assertEqual(0, self.ctl("rotate", "snapshot").returncode)
        self.assertIsNotNone(self.ctx().ldir)
        self.assertPasses(self.bash("python3 build.py"))
        self.assertPasses(self.write(self.repo / "src" / "a.py"))

    def test_02_the_successor_of_such_a_session_has_none_either(self):
        self.assertEqual(0, self.ctl("rotate", "snapshot").returncode)
        lineage = self.ctx().lineage["id"]
        self.fill(self.ctx().ldir)
        self.successor(lineage=lineage)
        self.assertEqual(0, self.ctl("rotate", "snapshot", sid="s2").returncode)
        self.assertNotIn("intent", json.dumps(self.bash("python3 build.py", sid="s2") or {}))

    def test_02_a_role_typed_later_brings_the_duty(self):
        self.ctl("rotate", "snapshot")
        self.assertIn("role", self.prompt("harness role: orch"))
        self.assertIn("intent contract", self.note(self.bash("python3 build.py")))

    def test_02_a_role_session_rotates_without_a_contract(self):
        folder = self.role()
        self.percent(66)
        self.assertPasses(self.bash(self.command("snapshot")))
        self.ctl("rotate", "snapshot")
        self.assertPasses(self.gate("Read", {"file_path": str(folder / "001-handover.md")}))
        self.assertPasses(self.write(folder / "001-handover.md"))
        self.assertPasses(self.bash(self.command("check")))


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

    CHARTER = ("# Charter: orch\n\n## Role\norch\n\n## Method\nPlan the change, build the change, run the checks.\n\n"
               "## Process\nReview comes before a merge.\n\n## Standing instructions\n"
               "- On 2026-12-25, the user asked for small commits.\n\n## Read first\n- none\n")
    SECTIONS = ("## Current plan\nFinish the parser fix, then run the unit tests.\n\n## What worked\n"
                "The unit run shows the failure.\n\n## What failed\nnone\n\n## In flight\nThe parser fix is half done.\n\n## Waiting on the user\nnone\n\n## Claims\n"
                "- The parser tests pass. Verified by `python3 -m unittest`, exit 0.\n"
                "- CI is green on the open branch. Carried from the pull request page.\n\n"
                "## Verify first\n1. Open the pull request page and read the CI status.\n")

    def guard(self, tool, tool_input):
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input,
                   "cwd": str(self.repo)}
        done = subprocess.run([sys.executable, "-B", str(GUARD)], input=json.dumps(payload), capture_output=True,
                              text=True, env={**self.env, "PROSE_GUARD_STATE": str(self.home / "guard")}, timeout=60)
        return done.returncode, done.stderr

    def written(self, path, content):
        code, message = self.guard("Write", {"file_path": str(path), "content": content})
        self.assertEqual(0, code, message)
        path.write_text(content)

    def test_04_the_guard_accepts_a_filled_charter_and_handover(self):
        folder = self.role()
        self.written(folder / "charter.md", self.CHARTER)
        self.assertEqual(0, self.ctl("rotate", "snapshot").returncode)
        path = folder / "001-handover.md"
        stub = path.read_text()
        self.written(path, stub[:stub.index("## Current plan")] + self.SECTIONS)
        done = self.ctl("rotate", "check")
        self.assertEqual(0, done.returncode, done.stdout)
        h.write_user_config({"prose": {"guard": "block"}})  # the default only warns
        old = stub[:stub.index("## Current plan")] + "## Claims\n- verified: tests pass | evidence: exit 0\n"
        code, message = self.guard("Write", {"file_path": str(folder / "002-handover.md"), "content": old})
        self.assertEqual(2, code, "the colon form is what the guard refused")
        self.assertIn("inline-list-colon", message)

    def test_04_claim_sentences_are_judged(self):
        import rotation
        problems, carried = rotation.claim_problems(
            "- The tests pass. Verified by the unit run.\n- CI is green. Carried from the page.\n- none\n"
            "- verified: old form | evidence: exit 0\n")
        self.assertEqual(([], 1), (problems, carried))
        for line, part in (("- The tests pass. Verified.", "without evidence"), ("- The tests pass.", "neither"),
                           ("- CI is green. Carried from", "without source")):
            with self.subTest(line=line):
                self.assertIn(part, " ".join(rotation.claim_problems(line)[0]))

    def test_04_park_and_decide_commands_pass_the_guard(self):
        for rest in ('park --question "Should the branch be merged today?"',
                     'decide "Kept the old name of the function" --undo "Rename the function back"',
                     'intent propose --restate "Fix the parser bug" --path src'):
            with self.subTest(rest=rest):
                code, message = self.guard("Bash", {"command": f"python3 /x/harnessctl.py {rest}"})
                self.assertEqual(0, code, message)


if __name__ == "__main__":
    unittest.main()
