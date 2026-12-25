"""Rotation tests (design section 7, items 1 to 11) and the threshold rules."""
from __future__ import annotations

import json
import time
import unittest

from gov import WINDOW, WORK, Gov
from test_harness import h

import ledger
import rotation

START = {"initiation": "user_asked", "context": "fresh", "prompt": "harness takeover: orch",
         "background": "Context rotation under the harness rule. Verify the handover before other work."}
START_TOOL = "mcp__ccd_session__start_session"


def levels(rot=None, scope=None, lineage=True, **cfg):
    return rotation.levels({**h.GOVERNANCE["rotation"], **cfg}, scope or {}, rot or {}, lineage)


class LevelTests(unittest.TestCase):
    def test_default_and_upper_levels(self):
        self.assertEqual(([55, 60], 65), levels())
        self.assertEqual(([65, 70], 75), levels(scope={"upper": True}))

    def test_nothing_moves_a_block_above_the_ceiling(self):
        self.assertEqual(75, levels(block_pct=99)[1])
        self.assertEqual(75, levels(scope={"upper": True}, upper_block_pct=90)[1])
        self.assertEqual(75, levels(rot={"defers": 50}, defer_pct=30)[1])
        self.assertEqual(75, levels(rot={"off": True}, block_pct=100)[1])
        self.assertEqual(75, levels(lineage=False, block_sessions="lineage")[1])
        self.assertEqual(65, levels(block_pct=-5)[1])
        self.assertEqual(65, levels(rot={"defers": 2}, defer_pct=-20)[1])
        self.assertEqual([55, 60], levels(warn_pcts=[60, 55, 80, 200])[0])

    def test_defer_and_now(self):
        self.assertEqual(70, levels(rot={"defers": 1})[1])
        self.assertEqual(0, levels(rot={"now": True})[1])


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


class ThresholdTests(Gov):
    def test_03_fifty_calls_below_warn_print_nothing(self):
        self.percent(40)
        for _ in range(50):
            self.assertIsNone(self.bash("ls"))

    def test_04_each_warning_prints_once(self):
        self.percent(56)
        self.assertIn("56%", self.bash("ls")["additionalContext"])
        self.assertIsNone(self.bash("ls"))
        self.percent(61)
        self.assertIn("61%", self.bash("ls")["additionalContext"])
        self.assertIsNone(self.bash("ls"))

    def test_upper_mode_from_the_users_words(self):
        out = self.prompt("this is urgent, keep working up to the upper limit")
        self.assertIn("upper mode on", out)
        self.percent(62)
        self.assertIsNone(self.bash("ls"))
        self.percent(66)
        self.assertNotIn("rotate snapshot", self.note(self.bash(WORK)))
        self.percent(76)
        self.assertPushes(self.bash(WORK))
        self.assertIn("upper mode off", self.prompt("harness rotate: normal"))
        self.percent(82)
        self.assertPushes(self.bash(WORK))

    def test_upper_mode_ignores_quotes_and_negation(self):
        for text in ('the doc says "work up to the upper limit"', "do not work up to the upper limit"):
            self.assertNotIn("upper mode on", self.prompt(text))
        self.assertIn("upper mode on", self.prompt("harness rotate: upper"))

    def test_rotate_off_still_stops_at_the_ceiling(self):
        self.prompt("harness rotate: off")
        self.percent(74)
        self.assertIsNone(self.bash("ls"))
        self.percent(75)
        self.assertPushes(self.bash(WORK))

    def test_the_reminder_repeats_after_five_more_points(self):
        self.percent(66)
        self.assertPushes(self.bash(WORK))
        self.assertIsNone(self.bash(WORK))
        self.percent(71)
        self.assertPushes(self.bash(WORK))

    def test_a_plain_rotate_order_rotates(self):
        self.percent(10)
        for text in ("rotate", "Rotate, do not think.", "Please rotate the session. next orchestrator.",
                     "Auto rotate session.", "i said rotate", "you rotate yourself"):
            with self.subTest(text=text):
                self.assertIn("Rotate now", self.prompt(text))
                self.prompt("harness rotate: off")
        for text in ("do not rotate", "rotate the password today", "why does the log rotate so often in this setup"):
            with self.subTest(text=text):
                self.assertNotIn("Rotate now", self.prompt(text))

    def test_lineage_setting_leaves_ordinary_sessions_to_the_ceiling(self):
        h.write_user_config({"rotation": {"block_sessions": "lineage", "block_pct": 80}})
        self.percent(70)
        self.assertIsNone(self.decision(self.bash(WORK)))
        self.percent(76)
        self.assertPushes(self.bash(WORK))


class HardBlockTests(Gov):
    def test_05_the_whole_rotation_runs_with_no_step_refused(self):
        """A session with no role starts a successor with its own brief. The harness completes the start."""
        self.percent(66)
        first = self.bash(WORK)
        self.assertPushes(first)
        self.assertPasses(self.write(self.repo / "src" / "a.py"))
        found = self.gate(START_TOOL, {**START, "title": "Orchestrator 2", "prompt": "Carry on with the parser."})
        self.assertEqual("allow", self.decision(found))
        lineage = self.ctx().lineage["id"]
        given = found["updatedInput"]
        self.assertEqual(f"harness takeover: {lineage}\n\nCarry on with the parser.", given["prompt"])
        self.assertIn("detach_session", self.note(found))
        self.assertTrue((self.ctx().ldir / "001-handover.md").is_file())
        self.assertPasses(self.bash(WORK))  # the old chat stays usable
        self.assertPasses(self.write(self.repo / "src" / "a.py"))
        out = self.successor(lineage=lineage)
        self.assertIn("previous transcript", out)
        self.assertIn(str(self.transcript), out)
        self.assertIn("please fix the parser", out)

    def test_a_start_that_is_no_successor_stays_as_written(self):
        self.handover()
        self.percent(66)
        for change in ({"title": "Builder for the VPN page", "prompt": "build the page"},
                       {"prompt": "harness takeover: other"}, {"target": "cloud"}, {"context": "fork"}):
            with self.subTest(change=change):
                found = self.gate(START_TOOL, {**START, **change})
                self.assertPasses(found)
                self.assertNotIn("updatedInput", found or {})

    def test_a_long_brief_still_hands_over(self):
        self.handover()
        transcript = self.home / "s2.jsonl"
        self.percent(10, transcript)
        brief = "Background (from the session that started this one): " + "b" * 900 + "\n\nTask:\n"
        out = self.prompt(brief + "harness takeover: orch\n\n" + "x" * 5000, "s2", transcript=transcript)
        self.assertIn("Takeover of handover 001" if False else "You take over from handover 001", out)

    def test_a_second_order_rotates_again(self):
        self.handover()
        self.percent(66)
        self.gate(START_TOOL, START)
        self.successor()
        self.assertEqual({}, self.stop())
        self.assertIn("Rotate now", self.prompt("rotate"))
        found = self.gate(START_TOOL, START)
        self.assertEqual("allow", self.decision(found))
        self.assertIn("You take over from handover 002", self.successor("s3"))

    def test_06_a_subagent_above_the_block_gets_no_output(self):
        self.percent(95)
        self.assertIsNone(self.bash("ls", agent_id="ag1"))
        self.assertIsNone(self.write(self.repo / "src" / "a.py", agent_id="ag1"))

    def test_stop_drives_the_rotation_twice_then_yields(self):
        self.percent(66)
        first = self.stop()
        self.assertEqual("block", first["decision"])
        self.assertIn("rotate snapshot", first["reason"])
        self.assertEqual("block", self.stop(active=True)["decision"])
        self.assertEqual({}, self.stop(active=True))
        self.assertEqual("block", self.stop()["decision"])  # a new turn

    def test_stop_yields_on_the_takeover_line(self):
        self.handover()
        self.percent(66)
        self.assertEqual({}, self.stop("Paste this into a new session:\nharness takeover: orch"))
        self.assertEqual({}, self.stop("anything else"))

    def test_a_defer_rearms_the_push_after_a_yield(self):
        self.handover()
        self.percent(66)
        self.stop("harness takeover: orch")
        self.assertIn("deferred", self.prompt("harness rotate: defer"))
        self.assertIsNone(self.bash("ls"))
        self.percent(71)
        self.assertEqual("block", self.stop()["decision"])

    def test_stop_is_silent_below_the_block(self):
        self.percent(50)
        self.assertEqual({}, self.stop())

    def test_failed_start_keeps_the_session_rotating(self):
        self.handover()
        self.percent(66)
        self.assertEqual("allow", self.decision(self.gate(START_TOOL, START, tool_use_id="tu9")))
        self.assertEqual({}, self.stop())
        with self.transcript.open("a") as out:
            out.write(json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tu9", "is_error": True}]}}) + "\n")
        self.assertEqual("block", self.stop()["decision"])


class HandoverTests(Gov):
    def test_07_check_rejects_each_defect(self):
        folder = self.role()
        self.assertIn("snapshot first", self.ctl("rotate", "check").stdout)
        path = self.fill(folder)
        good = path.read_text()

        def rejected(part, text=None):
            path.write_text(text if text is not None else good)
            result = self.ctl("rotate", "check")
            self.assertEqual(1, result.returncode, part)
            self.assertIn(part, result.stdout)

        rejected("'In flight' is missing", good.replace("## In flight\nparser fix\n", ""))
        rejected("'Claims' still holds a placeholder", good.replace("- verified: tests pass | evidence: exit 0", "TODO"))
        rejected("without evidence", good.replace("evidence: exit 0", ""))
        rejected("1 carried claim(s) but 0 verify step(s)",
                 good.replace("verified: tests pass | evidence: exit 0", "carried: ci green | source: notes")
                 .replace("1. run git status", "none"))
        path.write_text(good)
        charter = folder / "charter.md"
        charter.write_text(charter.read_text() + "one more line\n")
        rejected("charter changed")
        self.fill(folder)
        good = path.read_text()
        (self.repo / "src" / "a.py").write_text("x = 2\n")
        self.git("commit", "-qam", "move")
        rejected("HEAD moved")
        self.fill(folder)
        good = path.read_text()
        state = h.read_json(folder / "state.json")
        state["snapshot"]["ts"] = time.time() - 3600
        h.write_json(folder / "state.json", state)
        rejected("older than 30 minutes")

    def test_snapshot_holds_the_mechanical_block(self):
        folder = self.role()
        self.write_transcript(30_000, extra=[
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "a1", "name": "Agent", "input": {"description": "review the parser"}},
                {"type": "tool_use", "id": "w1", "name": "Write", "input": {"file_path": "/x/y.py"}}]}},
            {"type": "system", "subtype": "compact_boundary"}])
        self.assertEqual(0, self.ctl("rotate", "snapshot").returncode)
        text = (folder / "001-handover.md").read_text()
        for part in ("please fix the parser", "review the parser", "/x/y.py", "compactions: 1", 
                     "branch: main", "charter sha256", "AFK: off"):
            self.assertIn(part, text)

    def test_08_takeover_injects_the_charter_and_refuses_others(self):
        folder = self.handover()
        charter = (folder / "charter.md").read_text().rstrip()  # the helper strips the hook output
        fork = self.successor("fork", percent=60)
        self.assertIn("is a fork", fork)
        out = self.successor("s2")
        self.assertIn(charter, out)
        self.assertIn("## Verify first", out)
        self.assertLessEqual(len(out), 10_000)
        self.assertIn("already claimed", self.successor("s3"))
        self.assertEqual("s2", h.read_json(folder / "state.json")["holder"])

    def test_successor_inherits_upper_mode_and_afk(self):
        folder = self.role()
        self.prompt("harness rotate: upper")
        self.prompt("harness afk: 2h")
        self.fill(folder)
        out = self.successor()
        self.assertIn("upper mode on", out)
        scope = self.ctx("s2").scope
        self.assertTrue(scope["upper"])
        self.assertTrue(ledger.afk_active(scope))

    def test_09_the_successor_edits_at_once(self):
        self.handover()
        self.contract("src")
        self.successor()
        transcript = self.home / "s2.jsonl"
        self.assertIsNone(self.gate("Write", {"file_path": str(self.repo / "src" / "a.py")}, "s2",
                                    transcript=transcript))
        self.assertIsNone(self.gate("Agent", {"subagent_type": "reviewer"}, "s2", transcript=transcript))

    def test_10_a_handed_over_session_keeps_working(self):
        self.handover()
        self.successor()
        self.percent(20)
        self.assertPasses(self.bash(WORK))
        self.assertEqual({}, self.stop())

    def test_11_compaction_reinjects_the_charter(self):
        folder = self.handover()
        out = self.hook("mode_hook.py", self.payload("SessionStart", source="compact"), "start")
        self.assertIn((folder / "charter.md").read_text().rstrip(), out)
        other = self.hook("mode_hook.py", self.payload("SessionStart", "s5", source="compact"), "start")
        self.assertNotIn("Charter", other)


if __name__ == "__main__":
    unittest.main()
