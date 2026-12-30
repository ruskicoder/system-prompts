"""Sprint mode: a deadline in the project file, a clock, no dialogs and no idle working session."""
import datetime as dt
import json
import subprocess
import sys
import time
import unittest

from gov import SCRIPTS, Gov, h

import book
import orders
import sprint

PLAN = {"items": [{"content": "run the panel checks", "status": "in_progress"},
                  {"content": "write the pages", "status": "pending"}], "scope": "first_task"}
DONE = {"items": [{"content": "run the panel checks", "status": "completed"}], "scope": "continuation"}
UPDATE = "mcp__ccd_turn__update_plan"
WRAP = "mcp__ccd_turn__wrap_up"
REPORT = 'Another Claude session sent a message:\n<cross-session-message from="local_1">done</cross-session-message>'
QUESTION = {"questions": [{"question": "Do I install today?", "options": [{"label": "Yes"}, {"label": "No"}]}]}


def at(days):
    return (dt.datetime.now() + dt.timedelta(days=days)).strftime("%Y-%m-%d %H:%M")


class Sprint(Gov):
    def setUp(self):
        super().setUp()
        self.project()

    def project(self, until=None, extra=""):
        (self.repo / ".harness.toml").write_text(f'[sprint]\nuntil = "{until or at(1)}"\n{extra}')

    def old_transcript(self, title=""):
        rows = [{"type": "custom-title", "customTitle": title}] if title else []
        self.write_transcript(20_000, started=time.time() - 120, extra=rows)

    def wake(self, sleep=lambda _: None):
        return sprint.wake(self.payload("Stop"), sleep=sleep)

    def working(self, plan=PLAN, title=""):
        self.old_transcript(title)
        self.gate(UPDATE, plan)

    def test_no_project_file_means_no_sprint(self):
        (self.repo / ".harness.toml").unlink()
        self.working()
        self.assertNotIn("sprint", self.stop().get("reason", ""))
        self.assertEqual("", self.wake())

    def test_a_deadline_in_the_past_ends_the_sprint(self):
        self.project(at(-1))
        self.working()
        self.assertNotIn("sprint", self.stop().get("reason", ""))
        self.assertEqual("", self.wake())

    def test_a_date_without_a_time_means_the_end_of_the_day(self):
        self.assertEqual(dt.datetime(2026, 12, 29, 23, 59).timestamp(), sprint.deadline("2026-12-29"))
        self.assertIsNone(sprint.deadline("29/12"))

    def test_the_order_and_the_clock_come_once(self):
        out = self.prompt("go on")
        self.assertIn("deadline", out)
        self.assertIn("min left", out)
        self.assertIn("sprint-questions.md", out)
        self.assertNotIn("harness sprint", self.prompt("go on"))
        self.hook("mode_hook.py", self.payload("SessionStart", source="compact"), "start")
        self.assertIn("sprint-questions.md", self.prompt("go on"))
        self.project(at(2))
        self.assertIn("sprint-questions.md", self.prompt("go on"))

    def test_the_clock_changes_at_full_hours_and_near_the_end(self):
        marks = [sprint.clock_mark({"until": 100_000.0}, 100_000.0 - 60 * m) for m in (179, 121, 119, 59, 31, 29, 11, 9)]
        self.assertEqual([marks[0], marks[2], marks[3], marks[5], marks[7]], list(dict.fromkeys(marks)))

    def test_tool_work_gets_the_clock_once_per_mark(self):
        self.old_transcript()
        self.assertIn("harness sprint: now", self.note(self.bash("ls")))
        self.assertNotIn("harness sprint", self.note(self.bash("ls")))

    def test_a_question_dialog_is_refused_and_listed(self):
        found = self.gate("AskUserQuestion", QUESTION)
        self.assertEqual("deny", self.decision(found))
        self.assertIn("sprint-questions.md", found["permissionDecisionReason"])

    def test_ask_me_in_the_message_allows_the_dialog(self):
        self.prompt("fix the harness, ask me how I want it")
        self.assertIsNone(self.decision(self.gate("AskUserQuestion", QUESTION)))

    def test_the_stop_hook_forces_no_dialog(self):
        self.old_transcript()
        self.assertNotIn("harness ask", self.stop("Half done. Shall I go on?").get("reason", ""))

    def demand(self, status="open"):
        h.write_json(orders.path_of(str(self.repo), self.transcript), {"since": 1, "next": 2, "orders": [
            {"id": 1, "at": time.time(), "sid": self.sid, "text": "install release 3", "status": status}]})

    def orchestrator(self):
        self.working()
        self.gate("mcp__ccd_session__start_session", {"title": "Team lead D2"})

    def test_the_users_open_demand_refuses_the_orchestrator_once(self):
        self.orchestrator()
        self.demand()
        reason = self.stop().get("reason", "")
        self.assertIn("O-1 install release 3", reason)
        self.assertIn("A team idea is a proposal", reason)
        self.assertNotIn("harness sprint", self.stop(active=True).get("reason", ""))

    def test_steps_a_session_wrote_itself_refuse_nothing(self):
        self.orchestrator()
        self.assertNotIn("harness sprint", self.stop().get("reason", ""))
        self.demand(status="done")
        self.assertNotIn("harness sprint", self.stop().get("reason", ""))

    def test_a_team_lead_is_not_refused_for_the_users_demands(self):
        self.working()
        self.demand()
        self.assertNotIn("harness sprint", self.stop().get("reason", ""))

    def test_a_near_deadline_refuses_the_orchestrator(self):
        self.orchestrator()
        self.addCleanup(setattr, book, "schedule", book.schedule)
        book.schedule = lambda found: [{"due": time.time() + 3600, "text": "Install window"}]
        # the hook code runs in this process, so the replaced function is the one it calls
        self.assertIn("Install window", sprint.stop_reason(self.ctx(), self.payload("Stop")))

    def test_a_session_message_keeps_the_pause_the_user_set(self):
        self.working()
        self.prompt("stop")
        self.assertNotIn("harness sprint", self.prompt(REPORT))
        self.assertEqual("", self.wake())

    def test_session_messages_do_not_repeat_the_full_order(self):
        self.assertIn("A team idea is a proposal", self.prompt(REPORT))
        self.assertNotIn("harness sprint", self.prompt(REPORT))
        self.assertNotIn("harness sprint", self.prompt("go on"))

    def test_no_audit_table_in_a_sprint(self):
        self.working()
        ctx = self.ctx()
        import ledger
        ledger.add_decision(ctx, "git push", 3)
        ctx.save()
        self.assertNotIn("harness audit", self.stop().get("reason", ""))

    def test_an_idle_working_session_is_woken_with_the_time_left(self):
        self.working()
        message = self.wake()
        self.assertIn("harness sprint wake", message)
        self.assertIn("min left", message)
        self.assertIn("traces to the user", message)
        self.assertIn("sprint stand-down --session s1", message)

    def test_a_finished_task_list_is_still_woken(self):
        self.working(DONE)
        self.assertNotIn("harness sprint", self.stop().get("reason", ""))
        self.assertIn("harness sprint wake", self.wake())

    def test_a_spare_that_used_no_tool_is_left_alone(self):
        self.old_transcript()
        self.assertEqual("", self.wake())

    def test_a_session_that_worked_meanwhile_is_not_woken(self):
        self.working()
        self.assertEqual("", self.wake(sleep=lambda _: self.write_transcript(20_000, started=time.time() + 60)))

    def test_only_the_newest_stop_wakes(self):
        self.working()
        self.assertEqual("", self.wake(sleep=lambda _: self.wake(sleep=lambda _: None)))

    def test_wakes_without_tool_work_stop_after_the_limit(self):
        self.project(extra="max_empty_wakes = 2\n")
        self.working()
        self.assertTrue(self.wake())
        self.assertTrue(self.wake())
        self.assertEqual("", self.wake())
        self.gate(UPDATE, PLAN)
        self.assertTrue(self.wake())

    def test_the_titles_filter_picks_the_roles(self):
        self.project(extra='titles = "orchestrator [0-9]+|Team lead"\n')
        self.working(DONE, title="ES orchestrator watchdog")
        self.assertEqual("", self.wake())
        self.old_transcript("Enterprise-sleeper orchestrator 27")
        self.assertTrue(self.wake())

    def test_stand_down_ends_the_wakes_and_resume_restores_them(self):
        self.working()
        self.assertEqual(0, self.ctl("sprint", "stand-down").returncode)
        self.assertEqual("", self.wake())
        self.assertEqual(0, self.ctl("sprint", "resume").returncode)
        self.assertTrue(self.wake())

    def test_stop_from_the_user_pauses_the_wakes(self):
        self.working()
        self.prompt("stop")
        self.assertEqual("", self.wake())
        self.prompt("go on")
        self.working()
        self.assertTrue(self.wake())

    def test_the_wake_hook_exits_2_only_with_a_message(self):
        proc = subprocess.run([sys.executable, "-B", str(SCRIPTS / "sprint.py"), "wake"],
                              input=json.dumps(self.payload("Stop")), capture_output=True, text=True,
                              env=self.env, timeout=60)
        self.assertEqual(0, proc.returncode, proc.stderr)

    def test_the_command_writes_and_removes_the_table(self):
        path = self.repo / ".harness.toml"
        path.write_text('verify = "make prose"\n')
        self.assertIn("min left", self.ctl("sprint", "on", "--until", at(1), "--titles", "Team lead").stdout)
        self.assertIn('verify = "make prose"', path.read_text())
        self.assertEqual("Team lead", sprint.settings(self.repo)["titles"])
        self.assertIn("sprint: off", self.ctl("sprint", "off").stdout)
        self.assertEqual('verify = "make prose"\n', path.read_text())

    def test_the_kill_switch_turns_the_sprint_off(self):
        self.working()
        import os
        os.environ[h.KILL_SWITCH] = "off"
        self.addCleanup(os.environ.pop, h.KILL_SWITCH, None)
        self.assertIsNone(sprint.settings(self.repo))


if __name__ == "__main__":
    unittest.main()
