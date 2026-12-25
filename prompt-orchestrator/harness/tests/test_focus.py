"""The focus keeper: what it records, what it adds to a prompt, and when it pushes at Stop."""
from __future__ import annotations

import unittest

from gov import STOPPED, Gov

import focus
import ledger

PLAN = "mcp__ccd_turn__update_plan"
ITEMS = [{"content": "read the parser", "status": "completed"}, {"content": "fix the lexer", "status": "in_progress"},
         {"content": "add the test", "status": "pending"}]


class FocusTests(Gov):
    def plan(self, items=ITEMS, **given):
        self.assertPasses(self.gate(PLAN, {"items": items, "scope": "first_task", **given}))

    def record(self, sid=None):
        return self.ctx(sid).scope.get("focus", {})

    def statuses(self):
        return [i["status"][0] for i in self.record().get("plan", [])]

    def test_the_reminder_names_the_task_the_step_and_the_rule(self):
        self.assertNotIn("harness focus", self.prompt("status?"))  # nothing open
        self.prompt("fix the lexer bug in the parser")
        self.plan()
        out = self.prompt("how far are you?")
        for part in ("fix the lexer bug", "In progress: fix the lexer", "Remaining: add the test", focus.RULE):
            self.assertIn(part, out)
        self.assertIn("harness focus", self.prompt("by the way, what does the lexer do?"))

    def test_the_block_stays_under_600_characters(self):
        self.plan([{"content": "x" * 300, "status": "in_progress"}] + [{"content": "y" * 300}] * 8)
        self.prompt("t" * 500)
        self.gate("mcp__ccd_session__start_session", {"title": "z" * 200, "initiation": "offer"})
        block = next(line for line in self.prompt("status?").split("\n") if "harness focus" in line)
        self.assertLess(len(block), 600)
        self.assertTrue(block.endswith(focus.RULE + "]"), block)

    def test_plan_updates_follow_the_tools(self):
        self.plan()
        self.gate(PLAN, {"done": [2], "start": 3})
        self.assertEqual(["c", "c", "i"], self.statuses())
        self.gate(PLAN, {"advance": True})
        self.assertEqual(["c", "c", "c"], self.statuses())
        self.assertNotIn("harness focus", self.prompt("status?"))
        self.gate("TodoWrite", {"todos": [{"content": "a", "status": "in_progress"}]})
        self.assertEqual(["i"], self.statuses())
        for subject in ("one", "two"):
            self.gate("TaskCreate", {"subject": subject, "description": "d"}, sid="s7")
        self.gate("TaskUpdate", {"taskId": "2", "status": "in_progress"}, sid="s7")
        self.gate("TaskUpdate", {"taskId": "1", "status": "deleted"}, sid="s7")
        self.assertEqual([("two", "in_progress")], [(i["title"], i["status"]) for i in self.record("s7")["plan"]])

    def test_stop_pushes_once_after_a_status_answer(self):
        self.plan()
        self.prompt("status?")
        first = self.stop("I fixed half of the lexer.")
        self.assertEqual("block", first["decision"])
        self.assertIn("fix the lexer", first["reason"])
        self.assertEqual({}, self.stop("Still going."))  # once per prompt
        self.prompt("any progress?")
        self.assertEqual("block", self.stop("Half done.")["decision"])

    def test_stop_stays_silent_when_a_condition_is_missing(self):
        self.plan()
        cases = [("fix the other bug too", "On it.", {}),
                 ("add a status column", "Added.", {}), ("status?", "Waiting.", {"background_tasks": [{"id": "1"}]}),
                 ("status?", "Waiting.", {"session_crons": [{"id": "1"}]}),
                 ("status?", "Half done.", {"active": True})]
        for prompt, reply, extra in cases:
            with self.subTest(prompt=prompt, reply=reply, extra=extra):
                self.prompt(prompt)
                self.assertEqual({}, self.stop(reply, **extra))
        self.gate(PLAN, {"done": [2]})
        self.prompt("status?")
        self.assertEqual({}, self.stop("Nothing in progress."))

    def test_a_question_gets_the_dialog_and_no_resume_push(self):
        self.plan()
        self.prompt("status?")
        reason = self.stop("Half done. Shall I go on?")["reason"]
        self.assertIn("do not ask for leave", reason)
        self.assertNotIn("harness focus", reason)

    def test_stop_and_a_new_task_clear_the_record(self):
        self.plan()
        self.assertIn("harness focus", self.prompt("don't stop, keep going"))
        self.assertNotIn("harness focus", self.prompt("stop"))
        self.assertNotIn("harness focus", self.prompt("status?"))
        self.plan()
        self.prompt("ok, cancel that")
        self.assertEqual([], self.statuses())
        self.plan()
        self.assertNotIn("harness focus", self.prompt("new task: write the release notes"))
        self.plan([{"content": "draft notes", "status": "in_progress"}], scope="new_task")
        self.assertIn("write the release notes", self.prompt("status?"))

    def test_a_confirmed_contract_alone_counts_until_stopped(self):
        self.role()
        self.contract("src")
        self.assertIn("Task: fix the parser", self.prompt("status?"))
        self.prompt("please stop")
        self.assertNotIn("harness focus", self.prompt("status?"))

    def test_background_and_started_sessions_are_outstanding(self):
        self.stop("done", background_tasks=[{"description": "run the evals"}])
        self.assertIn("Outstanding: run the evals", self.prompt("status?"))
        self.stop("done")
        self.gate("mcp__ccd_session__start_session", {"title": "review the parser", "initiation": "offer"})
        self.assertIn("session review the parser", self.prompt("status?"))

    def test_the_handover_carries_the_record_to_the_successor(self):
        folder = self.role()
        self.plan()
        self.fill(folder)
        text = (folder / "001-handover.md").read_text()
        self.assertIn("step in progress: fix the lexer", text)
        self.assertIn("remaining steps: add the test", text)
        out = self.successor()
        self.assertIn("fix the lexer", out)
        self.assertEqual("fix the lexer", focus.open_work(ledger.Ctx("s2").scope)["current"])

    def test_subagents_are_exempt_and_the_config_is_user_only(self):
        self.gate(PLAN, {"items": ITEMS}, agent_id="ag1")
        self.assertEqual({}, self.record())
        (self.repo / ".harness.toml").write_text("[focus]\nenabled = false\n")
        self.plan()
        self.assertIn("harness focus", self.prompt("status?"))
        from test_harness import h
        h.write_user_config({"focus": {"enabled": False}})
        self.assertNotIn("harness focus", self.prompt("status?"))
        self.assertEqual({}, self.stop("Half done."))

    def test_a_broken_record_fails_open(self):
        ctx = self.ctx()
        ctx.scope["focus"] = {"plan": [{"no": "keys"}]}
        ctx.save()
        self.assertPasses(self.gate(PLAN, {"advance": True}))
        self.assertEqual("ask", self.decision(self.bash(STOPPED)))
        self.prompt("status?")
        self.assertEqual({}, self.stop("done"))

    def test_the_plan_tool_is_not_a_decision(self):
        self.role()
        self.plan()
        self.assertEqual([], ledger.decisions(self.ctx()))


if __name__ == "__main__":
    unittest.main()
