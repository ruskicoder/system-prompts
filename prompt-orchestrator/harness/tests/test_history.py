"""The record and the linked ledger: the hooks keep the words and the line reads them first."""
import datetime as dt
import json
import os
import time
import unittest
from pathlib import Path

from gov import Gov

import book
import history
import ledger

WRAP = "mcp__ccd_turn__wrap_up"


def iso(at):
    return dt.datetime.fromtimestamp(at, dt.timezone.utc).isoformat()


def typed(at, text):
    return {"type": "user", "timestamp": iso(at), "origin": {"kind": "human"}, "message": {"content": text}}


def queued(at, text):
    return {"type": "attachment", "timestamp": iso(at),
            "attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": "human"}}}


def answered(at, question, answer):
    return {"type": "user", "timestamp": iso(at), "toolUseResult": {"answers": {question: answer}},
            "message": {"content": [{"type": "tool_result"}]}}


def report(at, text):
    return {"type": "user", "timestamp": iso(at), "isMeta": True, "message": {"content": "..."},
            "origin": {"kind": "peer", "name": "Team lead D2", "body": text}}


def told(at, recap):
    return {"type": "assistant", "timestamp": iso(at),
            "message": {"content": [{"type": "tool_use", "name": WRAP, "input": {"recap": recap}}]}}


def reply(at, text="ok"):
    return {"type": "assistant", "timestamp": iso(at), "message": {"content": [{"type": "text", "text": text}]}}


def called(at, name, **given):
    return {"type": "assistant", "timestamp": iso(at),
            "message": {"content": [{"type": "tool_use", "name": name, "input": given}]}}


class History(Gov):
    def session(self, name, title, *rows):
        path = self.transcript.with_name(f"{name}.jsonl")
        with open(path, "a") as handle:
            for made in ({"type": "custom-title", "customTitle": title}, *rows):
                handle.write(json.dumps(made) + "\n")
        return path

    def data(self, sid, path, event, **more):
        return {"session_id": sid, "cwd": str(self.repo), "transcript_path": str(path), "hook_event_name": event, **more}

    def old_manager(self):
        now = time.time()
        return self.session("o28", "orchestrator 28", typed(now - 500, "The drill sheet I already done."),
                            queued(now - 400, "status"), answered(now - 300, "Which model?", "Opus"),
                            report(now - 200, "D2: drill 4 passed"), told(now - 100, "Drills 1 to 7 are done."))

    def rows(self, path):
        return history.load(history.record_path(str(self.repo), path))

    def texts(self, path):
        return [r["text"] for r in self.rows(path)]

    def team(self):
        now = time.time()
        long = "drill " * 700 + "END-OF-MESSAGE"
        lead = self.session("d2", "Team lead D2", report(now - 800, "brief"), typed(now - 700, "Lead, check the fan."))
        boss = self.session("o28", "orchestrator 28", typed(now - 600, long), reply(now - 595, "Let me look."),
                            called(now - 594, "Bash", command="cat vault"),
                            reply(now - 590, "The vault is off. " + "The reason follows. " * 20),
                            called(now - 580, "Bash", command="git commit -m vault"),
                            called(now - 570, "mcp__ccd_session__start_session", title="Team lead D3"),
                            answered(now - 560, "Which model?", "Opus"), report(now - 500, "D3: done"),
                            reply(now - 490, "automatic turn text"), told(now - 480, "Lead D3 finished."),
                            typed(now - 400, "Never install release 3 today."))
        history.keep(self.data("d2", lead, "Stop"))
        return boss

    def ledger_text(self, path):
        return Path(book.render(self.data("o28", path, "Stop"))).read_text()

    def test_the_record_holds_whole_words_replies_and_calls(self):
        path = self.team()
        history.keep(self.data("o28", path, "Stop"))
        joined = "\n".join(self.texts(path))
        for part in ("END-OF-MESSAGE", "The vault is off.", "ran git commit -m vault", "Which model? -> Opus",
                     "Lead D3 finished.", "Lead, check the fan."):
            self.assertIn(part, joined)
        self.assertNotIn("automatic turn text", joined)
        self.assertNotIn("Let me look.", joined)

    def test_a_row_is_recorded_once_and_a_timer_is_not_the_user(self):
        beat = {"type": "user", "timestamp": iso(time.time()), "message": {"content": "Orchestrator heartbeat."}}
        path = self.session("o28", "orchestrator 28", typed(time.time(), "Install it in five minutes."), beat)
        history.keep(self.data("o28", path, "Stop"))
        history.keep(self.data("o28", path, "Stop"))
        self.assertEqual(["Install it in five minutes."], self.texts(path))

    def test_every_item_links_to_something_that_exists(self):
        path = self.team()
        data = self.data("o28", path, "Stop")
        (self.repo / "src" / "a.py").write_text("x = 1\ny = 2\n")
        self.assertIn("never typed", book.add_item(data, "rule", "", quote="Install release 3."))
        self.assertIn("does not resolve", book.add_item(data, "decision", "Vault off", evidence=["src/no.py:1"]))
        self.assertIn("needs --quote", book.add_item(data, "decision", "Vault off"))
        self.assertIn("needs --status", book.add_item(data, "thread", "Vault", evidence=["src/a.py"]))
        self.assertEqual("R-1", book.add_item(data, "rule", "", quote="Never install release 3 today."))
        self.assertEqual("D-1", book.add_item(data, "decision", "Opus runs the line", quote="Opus",
                                              why="chosen in a dialog", evidence=["src/a.py:2"]))
        self.assertEqual("D-2", book.add_item(data, "decision", "Sonnet runs the line", quote="Opus",
                                              replaces="D-1"))
        text = self.ledger_text(path)
        self.assertIn("**R-1**", text)
        self.assertIn("Sonnet runs the line", text)
        self.assertNotIn("Opus runs the line", text)
        day, at = text.split("**R-1**")[1].split("](")[1].split(")")[0].split("#L")
        held = (self.repo / "ignore" / "ledger" / day).read_text().splitlines()
        self.assertIn("Never install release 3 today.", held[int(at) - 1])
        self.assertEqual("*\n", (self.repo / "ignore" / "ledger" / ".gitignore").read_text())

    def test_the_ledger_stays_small_enough_for_one_read(self):
        path = self.team()
        data = self.data("o28", path, "Stop")
        for number in range(230):
            book.add_item(data, "decision", f"choice {number} " + "x" * 180, quote="Never install release 3 today.")
        text = self.ledger_text(path)
        self.assertLessEqual(len(text), book.CAP)
        self.assertIn("choice 229", text)
        self.assertIn("older lines are in", text)

    def gate(self, sid, path, tool, **given):
        return book.gate(dict(self.data(sid, path, "PreToolUse"), tool_name=tool, tool_input=given))

    def test_the_line_reads_the_whole_ledger_before_any_other_tool(self):
        path = self.team()
        target = book.render(self.data("o28", path, "Stop"))
        successor = self.session("o29", "orchestrator 29")
        self.assertIn("read", self.gate("o29", successor, "Bash", command="ls"))
        self.assertEqual("", self.gate("o29", successor, "Read", file_path=target))
        self.session("o29", "orchestrator 29", called(time.time(), "Read", file_path=target, limit=5))
        self.assertIn("read", self.gate("o29", successor, "Bash", command="ls"))
        whole = called(time.time(), "Read", file_path=target)
        whole["message"]["content"][0]["id"] = "r1"
        done = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "r1"}]}}
        self.session("o29", "orchestrator 29", whole, done)
        self.assertEqual("", self.gate("o29", successor, "Bash", command="ls"))
        self.session("o29", "orchestrator 29", {"type": "system", "subtype": "compact_boundary"})
        self.assertIn("read", self.gate("o29", successor, "Bash", command="ls"))
        lead = self.session("d4", "Team lead D4")
        self.assertEqual("", self.gate("d4", lead, "Bash", command="ls"))

    def test_a_task_to_another_session_names_its_source_in_a_sprint(self):
        path = self.team()
        data = self.data("o28", path, "PreToolUse")
        task = "Check the folders and report what you find. " * 10

        def send(text):
            return book.unsourced(dict(data, tool_name="SendMessage", tool_input={"message": text}))

        self.assertEqual("", send(task))  # no sprint, no rule
        (self.repo / ".harness.toml").write_text('[sprint]\nuntil = "2099-01-01 10:00"\n')
        self.assertIn("name the source", send(task))
        self.assertEqual("", send(task + " Source: acceptance row D22."))
        self.assertEqual("", send("ready"))

    def test_a_team_idea_is_filed_as_a_proposal(self):
        path = self.team()
        data = self.data("o28", path, "Stop")
        self.assertIn("needs --why", book.add_item(data, "proposal", "Rename Potato B"))
        self.assertEqual("I-1", book.add_item(data, "proposal", "Rename Potato B", why="team: screen reviewer"))
        self.assertIn("Proposals from the team", self.ledger_text(path))

    def test_an_answer_or_a_commit_without_a_line_refuses_the_turn_end(self):
        path = self.team()
        data = self.data("o28", path, "Stop")
        target = book.render(data)
        h_ledger = ledger.Ctx("o28")
        h_ledger.session["book"] = {"noted": 0, "read": True, "worked": True, "offset": os.path.getsize(path)}
        h_ledger.save()
        for _ in range(3):
            self.assertIn("no ledger line", book.check(data))
        self.assertEqual("", book.check(data))
        self.assertTrue(target)

    def test_a_full_force_order_switches_the_sprint_and_reaches_the_board(self):
        path = self.team()
        data = self.data("o28", path, "UserPromptSubmit")
        self.assertIn("--full-force needs", book.add_item(data, "schedule", "Install", evidence=["src/a.py"],
                                                          at="2099-01-01 10:00", full_force=True))
        self.assertIn("needs --at", book.add_item(data, "schedule", "Install", quote="Never install release 3 today."))
        self.assertEqual("A-1", book.add_item(data, "schedule", "Install window ends", quote="Never install release 3",
                                              at="2099-01-01 10:00", full_force=True))
        self.assertIn('until = "2099-01-01 10:00"', (self.repo / ".harness.toml").read_text())
        self.assertEqual("A-2", book.add_item(data, "schedule", "Pictures due", quote="Never install release 3",
                                              at="2020-01-01 10:00"))
        board = book.board(data)
        self.assertIn("OVERDUE 01/01 10:00 Pictures due", board)
        self.assertIn("Install window ends", board)
        self.assertLessEqual(len(board), book.BOARD)
        self.assertIn("## Schedule", self.ledger_text(path))

    def test_the_board_comes_once_and_after_a_change(self):
        path = self.team()

        def said(event="UserPromptSubmit", **more):
            return self.hook("book.py", self.data("o28", path, event, prompt="go on", **more), "brief")
        self.assertIn("harness board", said())
        self.assertEqual("", said())
        book.add_item(self.data("o28", path, "Stop"), "schedule", "Pictures due", quote="Never install release 3",
                      at="2099-01-01 10:00")
        self.assertIn("Pictures due", said())
        self.assertEqual("", said())
        self.assertIn("harness board", said("SessionStart", source="compact"))

    def test_the_clock_and_silent_leads_are_no_news(self):
        path = self.team()
        data = self.data("o28", path, "UserPromptSubmit")
        old = "[harness board: now 31/12 01:00, deadline 01/01 23:59, 46 h 59 min left | open demands 1, unmarked 0]"
        new = ("[harness board: now 31/12 02:10, deadline 01/01 23:59, 45 h 49 min left | open demands 1, unmarked 2 | "
               "silent: Lead D2 17 min]")
        self.assertTrue(book.board_news(data, old))
        self.assertFalse(book.board_news(data, new.replace(" | silent: Lead D2 17 min", "")))
        self.assertTrue(book.board_news(data, new.replace("demands 1", "demands 2")))

    def test_no_status_is_forced_by_the_clock(self):
        path = self.team()
        data = self.data("o28", path, "Stop")
        book.render(data)
        (self.repo / ".harness.toml").write_text('[sprint]\nuntil = "2099-01-01 10:00"\n')
        state = ledger.Ctx("o28")
        state.session["book"] = {"noted": time.time(), "read": True, "worked": True, "offset": os.path.getsize(path)}
        state.save()
        self.assertEqual("", book.check(data))

    def test_old_record_rows_come_over_once(self):
        now = time.time()
        path = self.session("o28", "orchestrator 28", report(now - 50, "D2: ready"))
        old = history.beside(str(self.repo), path, ".jsonl")
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_text(json.dumps({"at": now - 900000, "kind": "you", "sid": "gone", "title": "orchestrator 9",
                                   "text": "From the old record."}) + "\n")
        history.keep(self.data("o28", path, "Stop"))
        history.keep(self.data("o28", path, "Stop"))
        self.assertEqual(1, self.texts(path).count("From the old record."))

    def test_a_gap_in_the_record_is_reported(self):
        old = self.old_manager()
        history.keep(self.data("o28", old, "Stop"))
        self.assertEqual("", history.audit(self.data("o28", old, "Stop")))
        history.record_path(str(self.repo), old).write_text("")
        self.assertIn("missing from the ledger", history.audit(self.data("o28", old, "Stop")))

    def test_keys_are_removed(self):
        fake = "sk" + "-" + "a1" * 15  # built here, so the secret scan sees no key in the file
        made = history.row("you", f"use {fake} now", time.time(), "s", "")
        self.assertEqual("use [removed] now", made["text"])


class Notes(Gov):
    def test_the_note_list_skips_checkouts_and_deep_folders(self):
        import book
        top = self.repo / "ignore"
        for name in ("reports/a.md", "takeover/archive/old/b.md", "release/.git/config", "release/src/c.md",
                     "one/two/three/four/d.md"):
            path = top / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
        listed = " ".join(book.session_files(top / "ledger"))
        self.assertIn("reports/a.md", listed)
        self.assertIn("takeover/archive/old/b.md", listed)
        self.assertNotIn("c.md", listed)
        self.assertNotIn("d.md", listed)

    def test_the_installer_hooks_the_board_to_each_message(self):
        import inspect
        import install_harness
        self.assertIn('"UserPromptSubmit": [(None, hook_cmd("mode_hook.py", "prompt"), 10, "plan mode"), brief',
                      inspect.getsource(install_harness))


if __name__ == "__main__":
    unittest.main()
