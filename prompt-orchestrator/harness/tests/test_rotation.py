"""Rotation tests: the hooks notice the context size, and nothing is refused, rewritten or checked."""
from __future__ import annotations

import json
import unittest

from gov import WINDOW, WORK, Gov
from test_harness import h

import ledger
import rotation

START_TOOL = "mcp__ccd_session__start_session"
CLEAR_TOOL = "mcp__ccd_session_mgmt__clear_session"
START = {"initiation": "user_asked", "context": "fresh", "title": "Orchestrator 16",
         "prompt": "You are orchestrator 16. Read the handover file first.", "background": "x" * 100}


def levels(**cfg):
    return rotation.levels({**h.GOVERNANCE["rotation"], **cfg})


class LevelTests(unittest.TestCase):
    def test_the_default_marks(self):
        self.assertEqual(([55, 60], 65), levels())

    def test_the_point_stays_at_or_below_the_ceiling(self):
        self.assertEqual(75, levels(block_pct=99)[1])
        self.assertEqual(65, levels(block_pct=-5)[1])
        self.assertEqual([55, 60], levels(warn_pcts=[60, 55, 80, 200])[0])


class SensorTests(Gov):
    def test_01_skips_sidechain_and_torn_lines(self):
        self.write_transcript(50_000)
        with self.transcript.open("a") as out:
            out.write(json.dumps({"type": "assistant", "isSidechain": True,
                                  "message": {"usage": {"input_tokens": 190_000}}}) + "\n")
            out.write('{"type": "assistant", "message": {"usage": {"input_tok')
        self.assertEqual(50_000, rotation.context_tokens(self.transcript))
        with self.transcript.open("a") as out:
            out.write("\n" + json.dumps({"type": "system", "subtype": "compact_boundary"}) + "\n")
        self.assertIsNone(rotation.context_tokens(self.transcript))

    def test_02_budget_order(self):
        cfg = {**h.GOVERNANCE["rotation"], "budget_tokens": 500}
        ctx = ledger.Ctx("x")
        self.assertEqual(rotation.HAIKU_WINDOW, rotation.window_size(ctx, {}, {**cfg, "budget_tokens": 0}, "claude-haiku"))
        self.assertEqual(rotation.DEFAULT_WINDOW, rotation.window_size(ctx, {}, {**cfg, "budget_tokens": 0}))
        self.assertEqual(500, rotation.window_size(ctx, {}, cfg, "claude-haiku"))
        ctx.session["window"] = 900
        self.assertEqual(900, rotation.window_size(ctx, {}, cfg))
        self.assertEqual(1000, rotation.window_size(ctx, {"context_window": {"context_window_size": 1000}}, cfg))
        self.assertEqual(1000, rotation.window_size(ctx, {}, cfg))

    def test_statusline_caches_the_window(self):
        self.hook("statusline.py", {"session_id": "s1", "context_window": {"context_window_size": WINDOW,
                                                                           "used_percentage": 1}})
        self.percent(90)
        self.assertPushes(self.bash(WORK, window=None))


class NoticeTests(Gov):
    def test_fifty_calls_below_the_first_mark_print_nothing(self):
        self.percent(40)
        for _ in range(50):
            self.assertIsNone(self.bash("ls"))

    def test_each_warning_prints_once(self):
        self.percent(56)
        self.assertIn("56%", self.note(self.bash("ls")))
        self.assertIsNone(self.bash("ls"))
        self.percent(61)
        self.assertIn("61%", self.note(self.bash("ls")))
        self.assertIsNone(self.bash("ls"))

    def test_the_notice_states_the_handover_steps(self):
        self.percent(66)
        note = self.note(self.bash("ls"))
        for part in ("handover file", "start_session", "user_asked", "next name", "detach_session", "Keep this chat"):
            self.assertIn(part, note)

    def test_the_notice_repeats_after_five_more_points(self):
        self.percent(66)
        self.assertPushes(self.bash(WORK))
        self.assertIsNone(self.bash(WORK))
        self.percent(71)
        self.assertPushes(self.bash(WORK))

    def test_the_prompt_and_stop_hooks_speak_once_each(self):
        self.percent(66)
        window = {"context_window_size": WINDOW}
        self.assertIn("Rotate now", self.prompt("carry on", context_window=window))
        self.assertNotIn("Rotate now", self.prompt("and again", context_window=window))
        first = self.stop()
        self.assertEqual("block", first["decision"])
        self.assertIn("Rotate now", first["reason"])
        self.assertEqual({}, self.stop(active=True))
        self.assertEqual({}, self.stop())

    def test_nothing_is_refused_or_rewritten_past_the_point(self):
        self.percent(95)
        for tool, given in ((START_TOOL, START), (CLEAR_TOOL, {"session_id": "self"}),
                            ("Bash", {"command": WORK}), ("Write", {"file_path": str(self.repo / "src" / "a.py")})):
            with self.subTest(tool=tool):
                found = self.gate(tool, given)
                self.assertPasses(found)
                self.assertNotIn("updatedInput", found or {})

    def test_a_brief_that_quotes_a_phrase_is_passed_on(self):
        brief = {**START, "prompt": "The user typed harness bypass: off on Monday."}
        found = self.gate(START_TOOL, brief)
        self.assertPasses(found)
        self.assertEqual("The user typed harness bypass off on Monday.", found["updatedInput"]["prompt"])

    def test_a_subagent_above_the_point_gets_no_notice(self):
        self.percent(95)
        self.assertIsNone(self.bash("ls", agent_id="ag1"))

    def test_the_notice_can_be_switched_off(self):
        h.write_user_config({"rotation": {"enabled": False}})
        self.percent(95)
        self.assertIsNone(self.bash("ls"))
        self.assertEqual({}, self.stop())

    def test_compaction_rearms_the_notice(self):
        self.percent(66)
        self.assertPushes(self.bash(WORK))
        self.hook("mode_hook.py", self.payload("SessionStart", source="compact"), "start")
        self.assertPushes(self.bash(WORK))


class StandbyTests(Gov):
    WINDOW_DATA = {"context_window_size": WINDOW}

    def say(self, text):
        return self.prompt(text, context_window=self.WINDOW_DATA)

    def coordinate(self):
        self.gate("SendMessage", {"to": "local_abc", "message": "status"})

    def test_a_typed_message_asks_a_coordinating_session_for_a_waiting_successor(self):
        self.percent(40)
        self.coordinate()
        self.assertIn("no idle successor", self.say("good night"))
        self.assertNotIn("no idle successor", self.say("and tomorrow"))

    def test_other_sessions_and_automated_turns_get_no_successor_line(self):
        self.percent(40)
        self.assertNotIn("no idle successor", self.say("good night"))
        self.coordinate()
        for text in ('<cross-session-message from="local_abc">done</cross-session-message>',
                     "<system-reminder>The session finished a turn.</system-reminder>",
                     "<task-notification>done</task-notification>"):
            with self.subTest(text=text):
                self.assertNotIn("no idle successor", self.say(text))
        self.percent(20)
        self.assertNotIn("no idle successor", self.say("good night"))

    def test_an_automated_turn_does_not_use_up_the_users_notice(self):
        self.percent(66)
        self.coordinate()
        self.assertIn("Rotate now", self.say('<cross-session-message from="local_abc">done</cross-session-message>'))
        self.assertIn("Rotate now", self.say("why have you not rotated"))
        self.assertNotIn("Rotate now", self.say("go on"))
        self.percent(72)
        self.assertIn("Rotate now", self.say("go on"))


if __name__ == "__main__":
    unittest.main()
