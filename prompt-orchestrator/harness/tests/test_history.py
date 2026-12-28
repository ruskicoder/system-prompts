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


def reply(at):
    return {"type": "assistant", "timestamp": iso(at), "message": {"content": [{"type": "text", "text": "ok"}]}}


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
        return "".join(history.give(self.data(sid, path, event, **more), part) + "\n" for part in range(1, 9))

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

    def test_the_prompt_is_kept_at_once_and_only_once(self):
        path = self.session("o28", "orchestrator 28")
        history.keep(self.data("o28", path, "UserPromptSubmit", prompt="Install it in five minutes."))
        self.session("o28", "orchestrator 28", typed(time.time(), "Install it in five minutes."))
        history.keep(self.data("o28", path, "Stop"))
        rows = history.load(history.record_path(str(self.repo)))
        self.assertEqual(["Install it in five minutes."], [r["text"] for r in rows])

    def test_a_session_message_prompt_is_not_recorded_as_the_user(self):
        path = self.session("o28", "orchestrator 28")
        history.keep(self.data("o28", path, "UserPromptSubmit",
                               prompt='<cross-session-message from="x">install it</cross-session-message>'))
        self.assertEqual([], history.load(history.record_path(str(self.repo))))

    def test_a_project_with_one_session_gets_nothing(self):
        path = self.session("s1", "fix", typed(time.time() - 60, "fix the parser"))
        self.assertEqual("", self.shown("s2", self.session("s2", "next")).strip())
        self.assertTrue(history.load(history.record_path(str(self.repo))), path)

    def test_long_reports_do_not_crowd_out_the_user(self):
        now = time.time()
        rows = [report(now - 900 + i, f"report {i} " + "x" * 400) for i in range(300)]
        self.session("o28", "orchestrator 28", typed(now - 1000, "Never install release 3 today."), *rows)
        text = self.shown("o29", self.session("o29", "orchestrator 29"))
        self.assertIn("Never install release 3 today.", text)
        for part in range(1, 9):
            self.assertLess(len(history.give(self.data("o29", self.transcript, "SessionStart"), part)), 10_000)

    def test_keys_are_removed(self):
        fake = "sk" + "-" + "a1" * 15  # built here, so the secret scan sees no key in the file
        made = history.row("you", f"use {fake} now", time.time(), "s", "")
        self.assertEqual("use [removed] now", made["text"])


if __name__ == "__main__":
    unittest.main()
