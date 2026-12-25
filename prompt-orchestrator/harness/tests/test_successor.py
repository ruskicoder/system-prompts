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

    def test_the_order_names_the_task_only_when_the_task_keeps_the_mode(self):
        self.handover()
        self.percent(66)
        self.assertNotIn(successor.RUN_TOOL, self.ask())
        self.app_task("")
        self.assertNotIn(successor.RUN_TOOL, self.ask())
        self.app_task()
        reason = self.ask()
        self.assertIn(successor.task_id(self.repo), reason)
        self.assertIn("do not clear", reason)

    def test_the_task_run_hands_over_to_a_new_session(self):
        self.handover()
        self.percent(66)
        self.app_task()
        self.assertNotEqual("deny", self.decision(self.run_task()))
        self.assertNotIn("rotate snapshot", self.note(self.bash(WORK)))
        self.assertEqual({}, self.stop("The successor runs."))
        other = self.home / "s2.jsonl"
        self.write_transcript(5_000, other)
        out = self.ask("s2", self.scheduled_prompt(), transcript=other)
        self.assertIn("You take over from handover 001", out)
        third = self.home / "s3.jsonl"
        self.write_transcript(5_000, third)
        self.assertNotIn("take over", self.ask("s3", self.scheduled_prompt(), transcript=third))

    def test_a_refused_run_keeps_the_push(self):
        self.handover()
        self.percent(66)
        self.app_task()
        self.run_task()
        with self.transcript.open("a") as out:
            out.write(json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tu1", "is_error": True}]}}) + "\n")
        self.assertEqual("block", self.stop()["decision"])

    def test_a_run_writes_the_handover_itself(self):
        self.percent(66)
        self.app_task()
        self.assertNotEqual("deny", self.decision(self.run_task()))
        self.assertTrue((self.ctx().ldir / "001-handover.md").is_file())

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


class MemoryTests(Gov):
    """The harness keeps its records when the app gives a chat a new session id."""

    def setUp(self):
        super().setUp()
        self.env["CLAUDE_CODE_ENTRYPOINT"] = "claude-desktop"
        self.env["XDG_CONFIG_HOME"] = str(self.home / "config")
        self.folder = self.home / "config" / "Claude" / "claude-code-sessions" / "a" / "b"
        self.folder.mkdir(parents=True)

    def chat(self, name, sid, prior=(), title="Orchestrator 15", archived=False):
        record = {"sessionId": f"local_{name}", "cliSessionId": sid, "priorCliSessionIds": list(prior),
                  "title": title, "isArchived": archived}
        (self.folder / f"local_{name}.json").write_text(json.dumps(record))

    def holder(self):
        return h.read_json(h.state_dir() / "lineage" / "orch" / "state.json")["holder"]

    def test_the_lineage_follows_the_chat_to_a_new_id(self):
        self.chat("one", "s1")
        self.handover()
        self.chat("one", "s9", prior=["s1"])
        out = self.bash("ls", "s9")
        self.assertPasses(out)
        self.assertEqual("s9", self.holder())

    def test_a_start_names_the_successor_after_the_orchestrator(self):
        self.chat("one", "s1")
        self.handover()
        self.percent(30)
        found = self.gate("mcp__ccd_session__start_session",
                          {"initiation": "user_asked", "context": "fresh", "title": "Enterprise orchestrator 16",
                           "prompt": "carry on", "background": "x" * 100})
        self.assertIsNone(found, "another name stem is no successor")
        found = self.gate("mcp__ccd_session__start_session",
                          {"initiation": "user_asked", "context": "fresh", "title": "Orchestrator 16",
                           "prompt": "carry on", "background": "x" * 100})
        self.assertEqual("Orchestrator 16", found["updatedInput"]["title"])
        self.assertIn("Orchestrator 16", self.successor())

    def test_titles_count_up(self):
        for mine, expected in (("Orchestrator 15", "Orchestrator 16"),
                               ("Orchestrator 8: enterprise-sleeper", "Orchestrator 9: enterprise-sleeper"),
                               ("Prompt-orchestrator lead (rotated 2026-12-15)", ""), ("Homelab", "Homelab 2")):
            with self.subTest(mine=mine):
                self.assertEqual(expected, successor.next_title(mine))
