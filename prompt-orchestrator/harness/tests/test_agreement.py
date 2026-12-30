"""The banned agreement phrase, the board of a standby that took over, dialog answers, and the light wait."""
import json
import os
import subprocess
import sys
import time
import unittest

from gov import SCRIPTS, Gov, h

import agreement
import book
import history
import ledger
import orders
from test_team import iso

ROOT = SCRIPTS.parent.parent
REAL = [  # what orchestrators 37 to 44 wrote to the user, shortened
    ('You are right, "ready" was the wrong word. I check.', '"Ready" was the wrong word. I check.'),
    ("**You're right, it wasn't ready.** Jellyfin is not installed.", "**It wasn't ready.** Jellyfin is not installed."),
    ("You were right about the gap. The old timetable had few points.", "The old timetable had few points."),
    ("You are right that B is risky.", "B is risky."),
    ("You reckon right: a full rework would exceed the schedule.", "A full rework would exceed the schedule."),
    ("You are right on item 1, and I described it wrongly.", "I described it wrongly."),
    ("I did not stop, but you are right that the leads were idle.", "I did not stop, but the leads were idle."),
    ("**You are right about the address.** It is a name.", "It is a name."),
]
KEPT = ['The user wrote "you are right" there.', "You are right now at step 2.", "The right address is here.",
        "Run `echo you are right` once.", "If you are right-handed, turn it."]


class Phrase(Gov):
    def test_the_real_sentences_lose_the_clause(self):
        for text, want in REAL:
            with self.subTest(text=text):
                self.assertEqual(want, agreement.cut(text))

    def test_quotes_code_and_other_meanings_stay(self):
        for text in KEPT:
            with self.subTest(text=text):
                self.assertEqual((text, ""), (agreement.cut(text), agreement.found(text)))

    def test_the_two_copies_are_equal(self):
        self.assertEqual((ROOT / "skills/ci-enforcement/agreement.py").read_text(),
                         (SCRIPTS / "agreement.py").read_text())

    def test_the_box_and_the_dialog_are_refused(self):
        for tool, given in (("mcp__ccd_turn__wrap_up", {"recap": "You're right, it was late."}),
                            ("AskUserQuestion", {"questions": [{"question": "You are right. Go?"}]})):
            with self.subTest(tool=tool):
                self.assertEqual("deny", (self.gate(tool, given) or {}).get("permissionDecision"))
        clean = self.gate("mcp__ccd_turn__wrap_up", {"recap": "It was late."}) or {}
        self.assertNotEqual("deny", clean.get("permissionDecision"))

    def test_the_display_hook_cuts_the_phrase(self):
        def shown(text):
            done = subprocess.run([sys.executable, "-B", str(ROOT / "skills/ci-enforcement/guard.py")], text=True,
                                  input=json.dumps({"hook_event_name": "MessageDisplay", "delta": text}),
                                  capture_output=True, env=self.env)
            return json.loads(done.stdout)["displayContent"] if done.stdout else None
        self.assertEqual("The gap is real.", shown("You're right. The gap is real."))
        self.assertEqual("Noted.", shown("You're right."))
        self.assertIsNone(shown("Noted, thanks."))


class Seat(Gov):
    def setUp(self):
        super().setUp()
        self.write_transcript(20_000, extra=[{"type": "custom-title", "customTitle": "Orchestrator 44 (standby)"}])

    def data(self, prompt=""):
        return {"session_id": self.sid, "cwd": str(self.repo), "transcript_path": str(self.transcript), "prompt": prompt}

    def test_a_standby_title_belongs_to_its_line(self):
        for title in ("Orchestrator 44 (standby)", "Orchestrator 39", "Orchestrator 3 (rotated 2026-12-28)"):
            with self.subTest(title=title):
                self.assertEqual("Orchestrator", history.line_of(title))

    def test_a_standby_waits_until_a_handover_or_a_tool(self):
        self.assertTrue(book.waiting(self.data("reply ready")))
        self.assertFalse(book.waiting(self.data('<cross-session-message from="local_1">take over')))
        self.gate("Bash", {"command": "ls"})
        self.assertFalse(book.waiting(self.data()))


class Answers(Gov):
    def test_a_dialog_answer_opens_an_entry(self):
        now = time.time()
        ask = {"type": "assistant", "timestamp": iso(now - 60), "message": {"content": [
            {"type": "tool_use", "id": "q1", "name": "AskUserQuestion",
             "input": {"questions": [{"question": "Install?"}]}}]}}
        said = {"type": "user", "timestamp": iso(now - 50), "message": {"content": [
            {"type": "tool_result", "tool_use_id": "q1", "content": "ok"}]},
            "toolUseResult": {"questions": [{"question": "Install?"}],
                              "answers": {"Install?": "no, fix the login first"}}}
        report = {"type": "user", "timestamp": iso(now - 90), "isMeta": True, "message": {"content": "..."},
                  "origin": {"kind": "peer", "name": "Team lead D2", "body": "ready"}}
        self.transcript.write_text("".join(json.dumps(r) + "\n" for r in (report, ask, said)))
        data = {"session_id": self.sid, "cwd": str(self.repo), "transcript_path": str(self.transcript)}
        orders.sync(data)
        found = orders.read(str(self.repo), self.transcript)["orders"]
        self.assertEqual(["unmarked"], [o["status"] for o in found])
        self.assertIn("order #1: demand", orders.mark(data, "demand", "no, fix the login first"))


class LightWait(Gov):
    ARM = ("def arm(data):\n    big = bytearray(200 << 20)\n    c = ledger.Ctx(data['session_id'])\n"
           "    c.session['sprint'] = {'token': 7}; c.save()\n"
           "    return {'token': 7, 'start': time.time(), 'seconds': SECONDS}\n"
           "def decide(data, armed):\n    return 'wake up'\n")

    def start(self, seconds):
        script = self.repo / "waiter.py"
        script.write_text(f"import sys, time\nsys.path.insert(0, {str(SCRIPTS)!r})\nimport ledger\n"
                          f"ledger.WAIT_STEP = 0.2\n{self.ARM.replace('SECONDS', seconds)}\n"
                          "sys.exit(ledger.light_wait(sys.argv[1], __file__, 'sprint', arm, decide))\n")
        return subprocess.Popen([sys.executable, "-B", str(script), "wake"], stdin=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=self.env)

    def test_the_wait_ends_with_the_message_and_code_2(self):
        done = self.start("0.5")
        _, err = done.communicate(json.dumps({"session_id": self.sid}), timeout=30)
        self.assertEqual((2, "wake up"), (done.returncode, err.strip()))

    @unittest.skipUnless(os.path.isdir("/proc/self"), "reads /proc")
    def test_the_waiter_is_small_and_a_newer_one_ends_it(self):
        waiter = self.start("60")
        waiter.stdin.write(json.dumps({"session_id": self.sid}))
        waiter.stdin.close()
        for _ in range(100):
            time.sleep(0.1)
            if self.ctx().session.get("sprint", {}).get("token") == 7:
                break
        time.sleep(0.5)
        with open(f"/proc/{waiter.pid}/status") as handle:
            size = next(int(line.split()[1]) for line in handle if line.startswith("VmRSS"))
        self.assertLess(size, 60_000)
        with h.lock(self.sid):
            ctx = ledger.Ctx(self.sid)
            ctx.session["sprint"]["token"] = 8
            ctx.save()
        self.assertEqual(0, waiter.wait(timeout=10))
        waiter.stderr.close()


if __name__ == "__main__":
    unittest.main()
