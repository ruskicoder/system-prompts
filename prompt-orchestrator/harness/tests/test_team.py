"""The team check at an orchestrator's turn end, rules out of the open list, and the orchestrator model."""
import datetime as dt
import json
import time
import unittest

from gov import Gov, h

import orders

PLAN = {"items": [{"content": "run the panel checks", "status": "in_progress"}], "scope": "first_task"}
START = "mcp__ccd_session__start_session"


def iso(at):
    return dt.datetime.fromtimestamp(at, dt.timezone.utc).isoformat()


def said(at, stop="end_turn", content=()):
    return {"type": "assistant", "timestamp": iso(at), "message": {"stop_reason": stop, "content": list(content)}}


def background(at, call="toolu_1"):
    return said(at, "tool_use", [{"type": "tool_use", "id": call, "name": "Bash",
                                  "input": {"command": "make", "run_in_background": True}}])


class Team(Gov):
    def setUp(self):
        super().setUp()
        until = (dt.datetime.now() + dt.timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
        (self.repo / ".harness.toml").write_text(f'[sprint]\nuntil = "{until}"\n')
        self.write_transcript(20_000, started=time.time() - 120)
        self.gate("mcp__ccd_turn__update_plan", PLAN)
        self.gate(START, {"title": "Team lead B1: panel"})
        h.write_json(orders.path_of(str(self.repo), self.transcript), {"since": 1, "next": 2, "aged": True, "orders": [
            {"id": 1, "at": time.time(), "sid": self.sid, "text": "install release 3", "status": "open"}]})

    def lead(self, sid, title, rows, created=1, archived=False):
        folder = self.home / ".claude" / "projects" / self.home.name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{sid}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        app = self.home / ".config" / "Claude" / "claude-code-sessions" / "a" / "b"
        app.mkdir(parents=True, exist_ok=True)
        (app / f"local_{sid}.json").write_text(json.dumps(
            {"cliSessionId": sid, "title": title, "createdAt": created, "isArchived": archived}))

    def refusal(self):
        reason = self.stop().get("reason", "")
        return reason if "harness sprint" in reason else ""

    def test_an_idle_lead_refuses_the_stop_and_is_named(self):
        self.lead("lead1", "Team lead B1: panel", [said(time.time() - 1800)])
        reason = self.refusal()
        self.assertIn("Team lead B1: panel, idle 30 min, session lead1", reason)
        self.assertNotIn("say so in one line", reason)

    def test_a_working_lead_refuses_nothing(self):
        self.lead("lead1", "Team lead B1: panel", [said(time.time() - 60, "tool_use")])
        self.assertEqual("", self.refusal())

    def test_a_lead_that_just_ended_a_turn_is_not_yet_idle(self):
        self.lead("lead1", "Team lead B1: panel", [said(time.time() - 60)])
        self.assertEqual("", self.refusal())

    def test_a_background_command_counts_as_work_until_the_finish_note(self):
        start = time.time() - 1800
        self.lead("lead1", "Team lead B1: panel", [background(start), said(start + 5)])
        self.assertEqual("", self.refusal())
        note = {"type": "attachment", "timestamp": iso(start + 9), "attachment": {
            "type": "queued_command", "prompt": "<task-notification><tool-use-id>toolu_1</tool-use-id>"}}
        self.lead("lead1", "Team lead B1: panel", [background(start), said(start + 5), note])
        self.assertIn("Idle team leads", self.refusal())

    def test_no_lead_refuses(self):
        self.assertIn("No team lead is running", self.refusal())

    def test_the_newer_lead_of_a_title_replaces_the_older(self):
        self.lead("old", "Team lead D4: tester", [said(time.time() - 1800)], created=1)
        self.lead("new", "Team lead D5: tester", [said(time.time() - 30, "tool_use")], created=2)
        self.assertEqual("", self.refusal())

    def test_a_released_or_archived_lead_no_longer_counts(self):
        self.lead("lead1", "Team lead B1: panel", [said(time.time() - 1800)])
        self.lead("lead2", "Team lead C1: pages", [said(time.time() - 30, "tool_use")])
        self.lead("lead3", "Team lead A1: sign-in", [said(time.time() - 1800)], archived=True)
        self.assertEqual(0, self.ctl("sprint", "stand-down", sid="lead1").returncode)
        self.assertEqual("", self.refusal())

    def test_a_new_message_ends_a_stand_down(self):
        self.lead("lead1", "Team lead B1: panel", [said(time.time() - 1800)])
        self.assertEqual(0, self.ctl("sprint", "stand-down", sid="lead1").returncode)
        self.assertIn("No team lead is running", self.refusal())
        self.prompt('<cross-session-message from="local_1">next task</cross-session-message>', sid="lead1")
        self.assertNotIn("stood_down", self.ctx("lead1").session.get("sprint", {}))

    def orchestrator(self):
        self.write_transcript(20_000, started=time.time() - 120,
                              extra=[{"type": "custom-title", "customTitle": "Orchestrator 4"}])

    def test_a_late_report_keeps_the_stand_down_of_an_orchestrator(self):
        self.orchestrator()
        self.lead("lead1", "Team lead B1: panel", [said(time.time() - 1800)])
        self.assertIn("Idle team leads", self.refusal())
        self.assertEqual(0, self.ctl("sprint", "stand-down").returncode)
        self.prompt('<cross-session-message from="local_1">late report</cross-session-message>')
        self.assertEqual("", self.refusal())
        self.prompt("take the work back")
        self.assertIn("Idle team leads", self.refusal())

    def test_a_stand_down_names_the_sessions_still_linked(self):
        self.orchestrator()
        app = self.home / ".config" / "Claude" / "claude-code-sessions" / "a" / "b"
        for sid, title, starter in ((self.sid, "Orchestrator 4", None), ("b1", "Team lead B1: panel", self.sid),
                                    ("c1", "Team lead C1: pages", self.sid), ("d1", "Team lead D1: tester", "x")):
            if sid != self.sid:
                self.lead(sid, title, [said(time.time())])
            app.mkdir(parents=True, exist_ok=True)
            (app / f"local_{sid}.json").write_text(json.dumps(
                {"cliSessionId": sid, "sessionId": f"local_{sid}", "title": title, "createdAt": 1,
                 "spawnedFrom": {"sessionId": f"local_{starter}"} if starter else None}))
        self.gate("mcp__ccd_session_mgmt__detach_session", {"session_id": "local_c1"})
        shown = self.ctl("sprint", "stand-down").stdout
        self.assertIn("Team lead B1: panel (local_b1)", shown)
        self.assertNotIn("local_c1", shown)
        self.assertNotIn("local_d1", shown)
        self.gate("mcp__ccd_session_mgmt__detach_session", {"session_id": "local_b1"})
        self.assertNotIn("still wake", self.ctl("sprint", "stand-down").stdout)

    def test_a_waiting_standby_hides_no_working_lead(self):
        now = time.time()
        self.lead("lead1", "Team lead B1: panel", [said(now - 30, "tool_use")])
        self.lead("spare", "Team lead B2: panel (standby)", [said(now - 1800)], created=int((now - 1900) * 1000))
        app = self.home / ".config" / "Claude" / "claude-code-sessions" / "a" / "b" / "local_spare.json"
        record = json.loads(app.read_text())
        app.write_text(json.dumps({**record, "lastActivityAt": int((now - 1800) * 1000)}))
        self.assertEqual("", self.refusal())

    def test_a_typed_message_lists_the_leads_near_rotation(self):
        import rotation
        full = said(time.time())
        full["message"].update(model="claude-opus-5-6", usage={"input_tokens": 600_000})
        self.lead("lead1", "Team lead B1: panel", [full])
        self.write_transcript(20_000, extra=[{"type": "custom-title", "customTitle": "Orchestrator 4"}])
        data = {"cwd": str(self.repo), "transcript_path": str(self.transcript), "session_id": "s1"}
        self.assertIn("Team lead B1: panel (60%)", rotation.lead_standbys(data, h.table("rotation", str(self.repo))))


class Rules(Gov):
    def setUp(self):
        super().setUp()
        self.now = time.time()
        report = {"type": "user", "timestamp": iso(self.now - 100), "isMeta": True, "message": {"content": "..."},
                  "origin": {"kind": "peer", "name": "Team lead D2", "body": "ready"}}
        typed = {"type": "user", "timestamp": iso(self.now - 90), "origin": {"kind": "human"},
                 "message": {"content": "do not ever make up tasks"}}
        self.transcript.write_text(json.dumps(report) + "\n" + json.dumps(typed) + "\n")

    def data(self):
        return {"session_id": "s1", "cwd": str(self.repo), "transcript_path": str(self.transcript)}

    def listed(self):
        return orders.read(str(self.repo), self.transcript)["orders"]

    def test_a_rule_leaves_the_open_list_and_enters_the_ledger(self):
        self.assertIn("rule R-1", orders.mark(self.data(), "rule", "do not ever make up tasks"))
        self.assertEqual(["rule"], [o["status"] for o in self.listed()])
        self.assertIn("do not ever make up tasks", (self.repo / "ignore" / "ledger" / "LEDGER.md").read_text())

    def test_a_listed_demand_becomes_a_rule(self):
        orders.mark(self.data(), "demand", "do not ever make up tasks")
        self.assertIn("rule R-1", orders.as_rule(self.data(), 1))
        self.assertEqual(["rule"], [o["status"] for o in self.listed()])

    def test_old_unmarked_messages_leave_the_list_once(self):
        orders.sync(self.data())
        path = orders.path_of(str(self.repo), self.transcript)
        book = orders.read(str(self.repo), self.transcript)
        self.assertEqual(["unmarked"], [o["status"] for o in book["orders"]])
        book["aged"] = False
        h.write_json(path, book)
        orders.sync(self.data(), now=self.now + 2 * 86400)
        self.assertEqual(["old"], [o["status"] for o in self.listed()])


class Model(Gov):
    def setUp(self):
        super().setUp()
        self.set_profile("claude", "claude-max")

    def start(self, title, model="claude-sonnet-5-6", **more):
        self.write_transcript(20_000, model=model)
        return self.gate(START, {"title": title, **more}) or {}

    def test_an_orchestrator_start_gets_the_model_and_the_switch_order(self):
        found = self.start("Orchestrator 16")
        self.assertEqual("claude-opus-5-6", found["updatedInput"]["model"])
        self.assertIn("set_session_model", found["additionalContext"])
        self.assertNotEqual("deny", found.get("permissionDecision"))

    def test_a_starter_on_the_model_needs_no_switch(self):
        found = self.start("Orchestrator 16", model="claude-opus-5-6")
        self.assertEqual("claude-opus-5-6", found["updatedInput"]["model"])
        self.assertNotIn("set_session_model", found.get("additionalContext", ""))

    def test_a_team_lead_keeps_its_model(self):
        self.assertNotIn("updatedInput", self.start("Team lead B2: panel"))

    def test_an_empty_setting_turns_the_choice_off(self):
        h.write_user_config({"profiles": {"claude": "claude-max"}, "rotation": {"orchestrator_model": ""}})
        self.assertNotIn("updatedInput", self.start("Orchestrator 16"))


if __name__ == "__main__":
    unittest.main()
