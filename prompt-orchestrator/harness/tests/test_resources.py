"""Stopping finished sessions and listing what a session leaves behind. The process table is made up, and no
test signals a real process."""
import json
import os
import time
import unittest

from gov import Gov, h

import resources

CFG = {"enabled": True, "idle_minutes": 10, "idle_hours": 2, "system_gb": 4}


def proc(ppid, args, mb=10, session=""):
    return {"ppid": ppid, "args": args, "mb": mb, "uid": os.getuid(), "session": session}


class Memory(Gov):
    def setUp(self):
        super().setUp()
        self.now = time.time()
        self.procs = {100: proc(1, ["/usr/lib/claude-desktop/claude-desktop"], 1000)}
        self.records, self.killed = [], []

    def session(self, pid, sid, title, idle_minutes, created=1, running=(), rows=()):
        cli = "/home/u/.config/Claude/claude-code/2.1/x/claude"
        self.procs[pid] = proc(100, [cli, "--args"], 200)
        self.procs[pid + 1] = proc(pid, ["node", "server.mjs"], 100, sid)
        for offset, args in enumerate(running, 2):
            self.procs[pid + offset] = proc(pid, args, 1, sid)
        self.records.append({"cliSessionId": sid, "title": title, "originCwd": str(self.repo), "createdAt": created,
                             "lastActivityAt": (self.now - idle_minutes * 60) * 1000})
        folder = self.home / ".claude" / "projects" / self.home.name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{sid}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))

    def why(self, **more):
        rows = resources.survey(CFG, now=self.now, procs=self.procs, records=self.records, **more)
        return {row["sid"]: row["why"] for row in rows}

    def test_a_session_a_newer_one_took_over_from_is_finished(self):
        self.session(200, "old", "Lead D4: tester", 30, created=1)
        self.session(300, "new", "Lead D5: tester", 1, created=2)
        self.assertEqual({"old": "replaced", "new": ""}, self.why())

    def test_a_waiting_standby_replaces_nothing(self):
        self.session(200, "work", "Orchestrator 35", 30, created=1)
        self.session(300, "spare", "Orchestrator 36 (standby)", 60, created=2)
        self.assertEqual({"work": "", "spare": ""}, self.why())

    def test_long_idle_stops_and_short_idle_runs(self):
        self.session(200, "long", "Builder: handbook", 180)
        self.session(300, "short", "Research notes", 30)
        self.assertEqual({"long": "idle 3 h", "short": ""}, self.why())

    def test_a_running_command_keeps_a_session_up(self):
        self.session(200, "busy", "Builder: gate", 180,
                     running=[["/bin/bash", "-c", "source /home/u/.claude/shell-snapshots/s.sh && make"]])
        self.assertEqual({"busy": ""}, self.why())

    def test_an_open_call_keeps_a_session_up(self):
        ask = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {}}]}}
        self.session(200, "asks", "Builder: gate", 180, rows=[ask])
        self.assertEqual({"asks": ""}, self.why())

    def test_a_call_an_earlier_turn_lost_keeps_nothing_up(self):
        lost = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "SendMessage", "input": {}}]}}
        later = {"type": "user", "message": {"content": "go on"}}
        self.session(200, "old", "Builder: gate", 180, rows=[lost, later])
        self.assertEqual({"old": "idle 3 h"}, self.why())

    def test_a_session_is_taken_over_only_by_a_newer_one_that_went_to_work(self):
        self.records = [
            {"cliSessionId": "o25", "title": "Orchestrator 25", "originCwd": "r", "createdAt": 1000,
             "lastActivityAt": self.now * 1000},
            {"cliSessionId": "o26", "title": "Orchestrator 26", "originCwd": "r", "createdAt": 2000,
             "lastActivityAt": 2000 + 30 * 1000}]
        self.assertFalse(resources.taken_over("o25", self.records))
        self.records[1]["lastActivityAt"] = self.now * 1000
        self.assertFalse(resources.taken_over("o25", self.records))  # it used no tool in the sprint
        ctx = self.ctx("o26")
        ctx.session["sprint"] = {"working": True}
        ctx.save()
        self.assertTrue(resources.taken_over("o25", self.records))
        self.assertFalse(resources.taken_over("o26", self.records))

    def test_a_terminal_session_is_left_alone(self):
        self.procs[500] = proc(1, ["/usr/bin/konsole"])
        self.procs[501] = proc(500, ["/home/u/claude-code/2.1/claude"])
        self.procs[502] = proc(501, ["node", "server.mjs"], 10, "term")
        self.assertEqual({}, self.why())

    def test_the_sweep_signals_only_finished_sessions_and_never_itself(self):
        self.session(200, "long", "Builder: handbook", 180)
        self.session(300, "me", "Research notes", 180)
        self.session(400, "short", "Another", 5)
        stopped = resources.sweep(str(self.repo), own="me", force=True, kill=lambda p, s: self.killed.append(p),
                                  now=self.now, procs=self.procs, records=self.records)
        self.assertEqual([200], self.killed)
        self.assertEqual(["long"], [row["sid"] for row in stopped])

    def test_the_setting_turns_the_sweep_off(self):
        self.session(200, "long", "Builder: handbook", 180)
        h.write_user_config({"resources": {"enabled": False}})
        self.assertEqual([], resources.sweep(str(self.repo), force=True, kill=lambda p, s: self.killed.append(p),
                                             now=self.now, procs=self.procs, records=self.records))
        self.assertEqual([], self.killed)

    def test_leftovers_are_the_detached_processes_and_named_tmp_entries(self):
        folder = self.home / "left"
        self.session(200, "s", "Builder", 5)
        self.procs[900] = proc(1, ["node", "proxy.mjs"], 250, "s")
        name = f"/tmp/po-left-{os.getpid()}"
        os.makedirs(name, exist_ok=True)
        self.addCleanup(os.rmdir, name)
        run = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": f"mkdir {name}"}}]}}
        folder.write_text(json.dumps(run) + "\n")
        found = [item["id"] for item in resources.leftovers("s", folder, self.now - 60, self.procs)]
        self.assertEqual(["p900", name], found)

    def test_a_kept_item_is_no_longer_asked(self):
        out = self.ctl("leftovers", "keep", "p900", "--why", "the panel preview needs the proxy")
        self.assertEqual(0, out.returncode, out.stderr)
        self.assertIn("p900", self.ctx().session["leftovers_kept"])

    def test_the_warning_speaks_only_above_the_share(self):
        self.session(200, "s", "Builder", 5)
        self.assertEqual("", resources.warning(str(self.repo), self.procs, total=16))
        self.procs[200]["mb"] = 13 * 1024
        self.assertIn("share", resources.warning(str(self.repo), self.procs, total=16))


if __name__ == "__main__":
    unittest.main()
