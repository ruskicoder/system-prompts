"""The project record: the hooks keep the user's words and give them to the other sessions."""
import datetime as dt
import json
import os
import time
import unittest

from gov import Gov

import history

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

    def shown(self, sid, path, event="SessionStart", **more):
        return "".join(history.give(self.data(sid, path, event, **more), part) + "\n" for part in range(1, history.PARTS + 1))

    def old_manager(self):
        now = time.time()
        return self.session("o28", "orchestrator 28", typed(now - 500, "The drill sheet I already done."),
                            queued(now - 400, "status"), answered(now - 300, "Which model?", "Opus"),
                            report(now - 200, "D2: drill 4 passed"), told(now - 100, "Drills 1 to 7 are done."))

    def test_a_new_session_gets_the_words_of_the_earlier_ones(self):
        self.old_manager()
        text = self.shown("o29", self.session("o29", "orchestrator 29"))
        for part in ("The drill sheet I already done.", "status", "Which model? -> Opus", "drill 4 passed",
                     "Drills 1 to 7 are done.", "USER typed to orchestrator 28"):
            self.assertIn(part, text)

    def test_a_deleted_transcript_leaves_its_rows_in_the_record(self):
        old = self.old_manager()
        history.keep(self.data("o28", old, "Stop"))
        os.unlink(old)
        self.assertIn("The drill sheet I already done.", self.shown("o29", self.session("o29", "orchestrator 29")))

    def test_the_waiting_successor_gets_what_was_typed_after_its_start(self):
        old = self.old_manager()
        waiting = self.session("o29", "orchestrator 29", reply(time.time() - 50))
        self.shown("o29", waiting)
        self.session("o28", "orchestrator 28", typed(time.time() - 5, "Vault is switched on."))
        history.keep(self.data("o28", old, "Stop"))
        text = self.shown("o29", waiting, "UserPromptSubmit", prompt="")
        self.assertIn("Vault is switched on.", text)
        self.assertNotIn("The drill sheet", text)

    def test_a_row_is_recorded_once(self):
        path = self.session("o28", "orchestrator 28", typed(time.time(), "Install it in five minutes."))
        history.keep(self.data("o28", path, "Stop"))
        history.keep(self.data("o28", path, "Stop"))
        rows = history.load(history.record_path(str(self.repo), path))
        self.assertEqual(["Install it in five minutes."], [r["text"] for r in rows])

    def test_a_timer_prompt_is_not_recorded_as_the_user(self):
        beat = {"type": "user", "timestamp": iso(time.time()), "message": {"content": "Orchestrator heartbeat."}}
        path = self.session("o28", "orchestrator 28", beat)
        history.keep(self.data("o28", path, "UserPromptSubmit", prompt="Orchestrator heartbeat."))
        self.assertEqual([], history.load(history.record_path(str(self.repo), path)))

    def test_a_project_with_one_session_gets_nothing(self):
        path = self.session("s1", "fix", typed(time.time() - 60, "fix the parser"))
        self.assertEqual("", self.shown("s2", self.session("s2", "next")).strip())
        self.assertTrue(history.load(history.record_path(str(self.repo), path)))

    def test_long_reports_do_not_crowd_out_the_user(self):
        now = time.time()
        rows = [report(now - 900 + i, f"report {i} " + "x" * 400) for i in range(300)]
        self.session("o28", "orchestrator 28", typed(now - 1000, "Never install release 3 today."), *rows)
        text = self.shown("o29", self.session("o29", "orchestrator 29"))
        self.assertIn("Never install release 3 today.", text)
        for part in range(1, history.PARTS + 1):
            self.assertLess(len(history.give(self.data("o29", self.transcript, "SessionStart"), part)), 10_000)

    def team(self):
        now = time.time()
        long = "drill " * 700 + "END-OF-MESSAGE"
        lead = self.session("d2", "Team lead D2", report(now - 800, "brief"), typed(now - 700, "Lead, check the fan."))
        boss = self.session("o28", "orchestrator 28", typed(now - 600, long), reply(now - 595, "Let me look at the vault."),
                            called(now - 594, "Bash", command="cat vault"), reply(now - 590, "The vault is off. " + "The reason follows. " * 20),
                            called(now - 580, "Bash", command="git commit -m vault"),
                            called(now - 570, "mcp__ccd_session__start_session", title="Team lead D3"),
                            report(now - 500, "D3: done"), reply(now - 490, "automatic turn text"),
                            told(now - 480, "Lead D3 finished."))
        history.keep(self.data("d2", lead, "Stop"))
        return boss

    def test_the_ledger_holds_whole_words_replies_and_calls(self):
        self.team()
        text = self.shown("o29", self.session("o29", "orchestrator 29"))
        for part in ("END-OF-MESSAGE", "The vault is off.", "ran git commit -m vault", "Lead D3 finished.",
                     "Lead, check the fan.", "Open demands"):
            self.assertIn(part, text)
        self.assertNotIn("automatic turn text", text)
        self.assertNotIn("Let me look at the vault.", text)

    def test_a_session_outside_the_line_gets_the_demands_only(self):
        self.team()
        text = self.shown("d4", self.session("d4", "Team lead D4"))
        self.assertIn("Open demands", text)
        self.assertNotIn("The vault is off.", text)

    def test_what_does_not_fit_is_named_and_can_be_read(self):
        now = time.time()
        rows = [typed(now - 3000 + i * 10, f"note {i} " + "word " * 1200) for i in range(40)]
        self.session("o28", "orchestrator 28", report(now - 4000, "D2: ready"), *rows)
        path = self.session("o29", "orchestrator 29")
        text = self.shown("o29", path)
        self.assertIn("Not loaded whole:", text)
        self.assertIn("note 39", text)
        self.assertLess(len(text), history.LIMIT + 12_000)
        number = next(r["n"] for r in history.load(history.record_path(str(self.repo), path))
                      if r["text"].startswith("note 0 "))
        self.assertIn("--- original ---", history.show(str(self.repo), path, number))

    def test_the_parts_of_one_event_come_from_one_text(self):
        self.old_manager()
        path = self.session("o29", "orchestrator 29")
        first = history.compose(self.data("o29", path, "SessionStart"))
        self.session("o28", "orchestrator 28", typed(time.time(), "late words"))
        self.assertEqual(first, history.compose(self.data("o29", path, "SessionStart")))

    def test_a_gap_in_the_ledger_is_reported(self):
        old = self.old_manager()
        history.keep(self.data("o28", old, "Stop"))
        self.assertEqual("", history.audit(self.data("o28", old, "Stop")))
        history.record_path(str(self.repo), old).write_text("")
        self.assertIn("missing from the ledger", history.audit(self.data("o28", old, "Stop")))

    def test_old_record_rows_come_over_once(self):
        now = time.time()
        path = self.session("o28", "orchestrator 28", report(now - 50, "D2: ready"))
        old = history.beside(str(self.repo), path, ".jsonl")
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_text(json.dumps({"at": now - 900000, "kind": "you", "sid": "gone", "title": "orchestrator 9",
                                   "text": "From the old record."}) + "\n")
        self.assertIn("From the old record.", self.shown("o29", self.session("o29", "orchestrator 29")))
        self.assertEqual(1, history.record_path(str(self.repo), path).read_text().count("From the old record."))

    def test_keys_are_removed(self):
        fake = "sk" + "-" + "a1" * 15  # built here, so the secret scan sees no key in the file
        made = history.row("you", f"use {fake} now", time.time(), "s", "")
        self.assertEqual("use [removed] now", made["text"])


if __name__ == "__main__":
    unittest.main()
