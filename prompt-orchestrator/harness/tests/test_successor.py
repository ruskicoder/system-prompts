"""Rotation never clears a chat: the successor task, its claim and the refusal of a self-clear."""
from __future__ import annotations

import json
import os
import unittest

from gov import WORK, Gov
from test_harness import h

import successor

CLEAR = "mcp__ccd_session_mgmt__clear_session"
BYPASS = "bypassPermissions"


class SuccessorTests(Gov):
    def setUp(self):
        super().setUp()
        self.env["CLAUDE_CODE_ENTRYPOINT"] = "claude-desktop"
        self.env["XDG_CONFIG_HOME"] = str(self.home / "config")
        os.environ["XDG_CONFIG_HOME"] = self.env["XDG_CONFIG_HOME"]
        self.addCleanup(os.environ.pop, "XDG_CONFIG_HOME", None)

    def app_task(self, mode=BYPASS):
        row = {"id": successor.task_id(self.repo), "cwd": str(self.repo), "enabled": True}
        if mode:
            row["permissionMode"] = mode
        folder = self.home / "config" / "Claude" / "claude-code-sessions" / "a" / "b"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "scheduled-tasks.json").write_text(json.dumps({"scheduledTasks": [row]}))

    def ask(self, sid=None, text="carry on with the parser", **extra):
        extra.setdefault("permission_mode", BYPASS)
        return self.hook("mode_hook.py", self.payload("UserPromptSubmit", sid, prompt=text, **extra), "prompt")

    def run_task(self):
        return self.gate(successor.RUN_TOOL, {"taskId": successor.task_id(self.repo)}, permission_mode=BYPASS)

    def scheduled_prompt(self):
        name = successor.task_id(self.repo)
        return f'<scheduled-task name="{name}" file="/x/SKILL.md">\n{successor.PROMPT}\n</scheduled-task>'

    def test_a_session_never_clears_its_own_chat(self):
        self.handover()
        for percent in (20, 66):
            with self.subTest(percent=percent):
                self.percent(percent)
                self.assertEqual("deny", self.decision(self.gate(CLEAR, {"session_id": "self"})))

    def test_the_block_names_the_task_only_when_the_task_keeps_the_mode(self):
        self.handover()
        self.percent(66)
        self.ask()
        self.assertNotIn(successor.RUN_TOOL, self.bash(WORK)["permissionDecisionReason"])
        self.app_task("")
        self.assertNotIn(successor.RUN_TOOL, self.bash(WORK)["permissionDecisionReason"])
        self.app_task()
        reason = self.bash(WORK)["permissionDecisionReason"]
        self.assertIn(successor.task_id(self.repo), reason)
        self.assertIn("Do not clear", reason)

    def test_the_task_run_hands_over_to_a_new_session(self):
        self.handover()
        self.percent(66)
        self.app_task()
        self.assertNotEqual("deny", self.decision(self.run_task()))
        self.assertIn("handed over", self.bash(WORK)["permissionDecisionReason"])
        self.assertEqual({}, self.stop("The successor runs."))
        other = self.home / "s2.jsonl"
        self.write_transcript(5_000, other)
        out = self.ask("s2", self.scheduled_prompt(), transcript=other)
        self.assertIn("Takeover of handover 001", out)
        third = self.home / "s3.jsonl"
        self.write_transcript(5_000, third)
        self.assertNotIn("Takeover", self.ask("s3", self.scheduled_prompt(), transcript=third))

    def test_a_refused_run_leaves_the_session_in_charge(self):
        self.handover()
        self.percent(66)
        self.app_task()
        self.run_task()
        with self.transcript.open("a") as out:
            out.write(json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tu1", "is_error": True}]}}) + "\n")
        self.assertIn("block", self.bash(WORK)["permissionDecisionReason"])

    def test_a_run_needs_a_checked_handover(self):
        self.percent(66)
        self.app_task()
        self.assertEqual("deny", self.decision(self.run_task()))

    def test_only_the_scheduled_prompt_claims(self):
        self.assertEqual("", successor.claim(successor.PROMPT, self.repo))
        successor.record("s1", "orch", 1, self.repo)
        self.assertEqual("", successor.claim("please read: " + self.scheduled_prompt(), self.repo))
        self.assertEqual("orch", successor.claim(self.scheduled_prompt(), self.repo))
        self.assertEqual("", successor.claim(self.scheduled_prompt(), self.repo))

    def test_the_setup_step_is_asked_once_on_a_user_turn(self):
        self.percent(10)
        self.assertNotIn("setup step", self.ask(text="<task-notification>done</task-notification>"))
        self.assertIn("setup step", self.ask())
        self.assertNotIn("setup step", self.ask())

    def test_no_setup_step_once_the_task_exists(self):
        self.percent(10)
        self.app_task()
        self.assertNotIn("setup step", self.ask())


if __name__ == "__main__":
    unittest.main()
