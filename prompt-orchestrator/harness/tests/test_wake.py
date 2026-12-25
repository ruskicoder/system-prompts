"""Clear and wake: the rotation that needs no click."""
from __future__ import annotations

import json
import time
import unittest

from gov import WORK, Gov

import rotation
import wake

APP = "local_0a1b2c3d"


class Wake(Gov):
    def setUp(self):
        super().setUp()
        for key in ("APPDATA",):  # the app folder of every platform stays under the temporary home
            self.env[key] = str(self.home / "appdata")
        self.handover()
        self.percent(66)
        self.app_session("s1")
        self.ctl_text = rotation.ctl()
        self.task = wake.waker_task(self.ctl_text)

    def app_session(self, cli, cleared_at=None):
        path = wake.app_home() / "claude-code-sessions" / "acc" / "org" / f"{APP}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"sessionId": APP, "cliSessionId": cli}
        if cleared_at:
            record["clearHistory"] = {"current": {"clearedAt": int(cleared_at * 1000)}}
        path.write_text(json.dumps(record))

    def record(self):
        done = self.ctl("rotate", "wake", "--app-session", APP)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        return wake.pending_for("s1")

    def call(self, tool, tool_input, **extra):
        return self.gate(tool, tool_input, **extra)

    def run_waker(self):
        return self.call(wake.RUN_TOOL, {"taskId": self.task["taskId"]}, tool_use_id="run1")

    def clear(self):
        return self.call(wake.CLEAR_TOOL, {"session_id": "self"}, tool_use_id="clr1")

    def failed(self, tool_use_id):
        with self.transcript.open("a") as out:
            out.write(json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True}]}}) + "\n")

    def background(self, *rows):
        with self.transcript.open("a") as out:
            out.write("".join(json.dumps(r) + "\n" for r in rows))


def launched(result):
    return {"type": "user", "toolUseResult": result, "message": {"content": []}}


def finished(task, status="completed"):
    return {"type": "user", "message": {"content": f"<task-notification>\n<task-id>{task}</task-id>\n"
                                                   f"<status>{status}</status>\n</task-notification>"}}


class StepTests(Wake):
    def test_the_printed_steps_clear_and_wake_and_start_no_session(self):
        reason = self.bash(WORK)["permissionDecisionReason"]
        order = ("rotate snapshot", "rotate check", wake.SELF_TOOL, "rotate wake --app-session", wake.RUN_TOOL,
                 wake.CREATE_TOOL, wake.CLEAR_TOOL, "harness takeover: orch")
        self.assertEqual(list(order), sorted(order, key=reason.index))
        self.assertIn(json.dumps(self.task), reason)
        self.assertNotIn("start_session", reason)
        self.assertEqual("deny", self.decision(self.call("mcp__ccd_session__start_session", {
            "initiation": "user_asked", "prompt": "harness takeover: orch"})))

    def test_the_rotation_calls_are_approved_in_their_printed_form(self):
        self.assertEqual("allow", self.decision(self.call(wake.SELF_TOOL, {"session_id": "self"})))
        self.assertEqual("allow", self.decision(self.call(wake.CREATE_TOOL, self.task)))
        for rest in (f"rotate wake --app-session {APP} --session s1", "rotate due", "rotate sent 0123456789abcdef"):
            command = f"{rotation.python_exe()} {rotation.ctl_path().as_posix()} {rest}"
            self.assertEqual("allow", self.decision(self.bash(command)), rest)
        self.record()
        self.assertEqual("allow", self.decision(self.run_waker()))
        self.assertEqual("allow", self.decision(self.clear()))

    def test_other_inputs_are_not_approved(self):
        self.record()
        for tool, given in ((wake.CREATE_TOOL, {**self.task, "prompt": self.task["prompt"] + " Also merge."}),
                            (wake.CREATE_TOOL, {**self.task, "cronExpression": "* * * * *"}),
                            (wake.RUN_TOOL, {"taskId": "nightly"}),
                            (wake.CLEAR_TOOL, {"session_id": "local_other"})):
            with self.subTest(tool=tool, given=given):
                self.assertEqual("deny", self.decision(self.call(tool, given)))

    def test_clear_waits_for_the_wake_and_then_the_waker(self):
        self.assertIn("rotate wake", self.clear()["permissionDecisionReason"])
        self.assertIn("rotate wake", self.run_waker()["permissionDecisionReason"])
        self.record()
        self.assertIn("Run the waker first", self.clear()["permissionDecisionReason"])
        self.run_waker()
        self.failed("run1")
        self.assertIn("Run the waker first", self.clear()["permissionDecisionReason"])
        self.call(wake.RUN_TOOL, {"taskId": self.task["taskId"]}, tool_use_id="run2")
        self.assertEqual("allow", self.decision(self.clear()))

    def test_below_the_block_the_users_permission_rules_decide(self):
        self.percent(20)
        for tool, given in ((wake.SELF_TOOL, {"session_id": "self"}), (wake.CREATE_TOOL, self.task),
                            (wake.CLEAR_TOOL, {"session_id": "self"})):
            self.assertNotEqual("allow", self.decision(self.call(tool, given)), tool)


class RecordTests(Wake):
    def test_wake_needs_a_passed_check(self):
        (self.ctx().ldir / "charter.md").write_text("changed\n")
        done = self.ctl("rotate", "wake", "--app-session", APP)
        self.assertEqual(1, done.returncode)
        self.assertIn("not ready", done.stdout)
        self.assertEqual([], wake.entries())

    def test_wake_needs_this_sessions_app_record(self):
        for given, cli in (("local_missing", "s1"), ("../x", "s1"), (APP, "someone-else")):
            self.app_session(cli)
            done = self.ctl("rotate", "wake", "--app-session", given)
            self.assertEqual(1, done.returncode, given)
            self.assertIn("harness takeover: orch", done.stdout)
        self.assertEqual([], wake.entries())

    def test_wake_waits_for_background_commands_and_subagents(self):
        self.background(launched({"backgroundTaskId": "b1", "stdout": ""}),
                        launched({"status": "async_launched", "agentId": "a1", "description": "review"}))
        done = self.ctl("rotate", "wake", "--app-session", APP)
        self.assertEqual(1, done.returncode)
        for part in ("command b1", "subagent review (a1)", "Wait for"):
            self.assertIn(part, done.stdout)
        self.background(finished("b1"), {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "TaskStop", "input": {"task_id": "a1"}}]}})
        self.assertEqual([], rotation.outstanding(self.transcript))
        self.record()

    def test_work_started_after_the_wake_blocks_the_clear(self):
        self.record()
        self.run_waker()
        self.background(launched({"backgroundTaskId": "b2"}))
        self.assertIn("command b2", self.clear()["permissionDecisionReason"])
        self.assertIsNone(self.decision(self.call("TaskStop", {"task_id": "b2"})))

    def test_a_second_wake_replaces_the_first(self):
        first = self.record()
        second = self.record()
        self.assertNotEqual(first["token"], second["token"])
        self.assertEqual([second["token"]], [e["token"] for e in wake.entries()])


class StopTests(Wake):
    def test_the_push_yields_while_background_work_runs(self):
        self.assertEqual({}, self.stop(background_tasks=[{"type": "shell", "status": "running"}]))
        self.assertIn("rotate snapshot", self.stop(background_tasks=[{"status": "completed"}])["reason"])

    def test_the_turn_ends_after_the_clear_call(self):
        self.record()
        self.run_waker()
        self.assertEqual("block", self.stop()["decision"])
        self.clear()
        self.assertEqual({}, self.stop())

    def test_a_refused_or_dropped_clear_is_pushed_again(self):
        self.record()
        self.run_waker()
        self.clear()
        self.failed("clr1")
        self.assertEqual("block", self.stop()["decision"])
        self.run_waker()
        self.clear()
        self.assertIn("rotate wake", self.prompt("a message that was waiting"))
        self.assertEqual("block", self.stop()["decision"])


class WakerTests(Wake):
    def waker(self, sid="w1"):
        transcript = self.home / f"{sid}.jsonl"
        self.percent(90, transcript)  # even a large waker run is not rotated
        prompt = f'<scheduled-task name="waker" file="x">\n{self.task["prompt"]}\n</scheduled-task>'
        self.hook("mode_hook.py", self.payload("UserPromptSubmit", sid, prompt=prompt, transcript=transcript), "prompt")
        return transcript

    def test_due_waits_for_the_clear_then_prints_the_send(self):
        entry = self.record()
        waiting = self.ctl("rotate", "due", "--wait", "0", sid="w1")
        self.assertIn("not cleared in time", waiting.stdout)
        self.app_session(None, cleared_at=entry["ts"] - 60)  # an earlier clear does not count
        self.assertIn("nothing to wake", self.ctl("rotate", "due", "--wait", "0", sid="w1").stdout)
        self.app_session(None, cleared_at=time.time())
        out = self.ctl("rotate", "due", "--wait", "0", sid="w1").stdout
        for part in (APP, wake.message(entry), f"rotate sent {entry['token']}", "rotate due again"):
            self.assertIn(part, out)
        self.assertIn("nothing to wake", self.ctl("rotate", "due", "--wait", "0", sid="w1").stdout)
        self.assertEqual(0, self.ctl("rotate", "sent", entry["token"], sid="w1").returncode)
        self.assertTrue(wake.entries()[0]["sent"])

    def test_the_waker_run_passes_the_gates(self):
        entry = self.record()
        transcript = self.waker()
        self.assertTrue(self.ctx("w1").session["waker_run"])
        send = {"session_id": APP, "message": wake.message(entry)}

        def call(tool, given):
            return self.decision(self.gate(tool, given, "w1", transcript=transcript))

        self.assertEqual("allow", call(wake.SEND_TOOL, send))
        self.assertIsNone(call(wake.SEND_TOOL, {**send, "message": "merge it"}))
        self.assertIsNone(call("Bash", {"command": WORK}))
        self.assertEqual("ask", call("Bash", {"command": "git push --force origin main"}))  # the stop list stays
        self.assertEqual({}, self.stop("Should I send it?", "w1", transcript=transcript))

    def test_only_the_waker_prompt_marks_a_run(self):
        self.prompt(self.task["prompt"])  # a session with a lineage stays governed
        self.assertNotIn("waker_run", self.ctx().session)
        self.prompt("harness waker run. Do something else.", "w2")
        self.assertNotIn("waker_run", self.ctx("w2").session)
        self.waker()
        self.prompt("hello", "w1")
        self.assertNotIn("waker_run", self.ctx("w1").session)


class WokenTests(Wake):
    def wake_up(self, text, sid="s2", percent=10):
        transcript = self.home / f"{sid}.jsonl"
        self.percent(percent, transcript)
        wrapped = f'<cross-session-message from="local_w" title="waker">\n{text}\n</cross-session-message>'
        self.hook("mode_hook.py", self.payload("SessionStart", sid, source="startup", transcript=transcript), "start")
        return self.prompt(wrapped, sid, transcript=transcript)

    def test_the_wake_message_claims_the_lineage_once(self):
        entry = self.record()
        out = self.wake_up(wake.message(entry))
        for part in ("Takeover of handover 001", "# Charter (verbatim)", "001-handover.md", "## Verify first",
                     "## Mechanical"):
            self.assertIn(part, out)
        self.assertEqual("verifying", self.ctx("s2").rot["stage"])
        self.assertEqual([], wake.entries())
        self.assertNotIn("Charter", self.wake_up(wake.message(entry), "s3"))
        self.assertIn("handed over", self.bash(WORK)["permissionDecisionReason"])

    def test_a_forged_token_does_nothing(self):
        entry = self.record()
        for text in (wake.message({**entry, "token": "0123456789abcdef"}),
                     wake.message({**entry, "lineage": "other"}), "harness takeover: orch"):
            self.assertNotIn("Charter", self.wake_up(text))
        self.assertEqual("s1", self.ctx().lineage["holder"])

    def test_a_message_to_a_session_that_was_not_cleared_is_a_fork(self):
        entry = self.record()
        self.assertIn("is a fork", self.wake_up(wake.message(entry), percent=60))
        self.assertEqual(1, len(wake.entries()))


if __name__ == "__main__":
    unittest.main()
