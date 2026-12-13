"""The headless Meta worker: its command line and its start through the process table, against the fake claude."""
import json
import unittest
from unittest import mock

from helpers import FakeClaude
from tools.skill_tune import procs
from tools.skill_tune.procs import ProcessTable, RunnerError
from tools.skill_tune.runners import META_AGENT, META_TOOLS, meta_command, meta_prompt, run_meta

EXPECTED_FLAGS = ["--output-format", "stream-json", "--verbose", "--model", "sonnet",
                  "--setting-sources", "", "--strict-mcp-config", "--permission-mode", "dontAsk",
                  "--tools", "Read", "Edit", "Write", "Glob", "Grep",
                  "--allowedTools", "Read(./**)", "Glob(./**)", "Grep(./**)", "Edit(./edit/**)", "Write(./edit/**)"]
# Tools that run commands or reach the network. None may appear on the Meta command line.
FORBIDDEN = ("Bash", "WebFetch", "WebSearch", "Task", "Agent", "NotebookEdit", "--mcp-config", "--add-dir",
             "--dangerously-skip-permissions", "bypassPermissions")


class MetaTest(FakeClaude):
    def setUp(self):
        super().setUp()
        self.scratch = self.tmp / "scratch" / "brief-001"
        (self.scratch / "brief").mkdir(parents=True)
        (self.scratch / "edit").mkdir()
        (self.scratch / "brief" / "brief.md").write_text("# Skill tuning brief\n\nBRIEF BODY\n", encoding="utf-8")
        self.table = ProcessTable(self.tmp / "procs.json")

    def test_command_line_has_exactly_the_file_tools(self):
        cmd = meta_command("PROMPT", "sonnet")
        self.assertEqual(["claude", "-p", "PROMPT"], cmd[:3])
        self.assertEqual(EXPECTED_FLAGS, cmd[3:])
        self.assertEqual(("Read", "Edit", "Write", "Glob", "Grep"), META_TOOLS)
        for word in FORBIDDEN:
            self.assertNotIn(word, cmd, word)

    def test_prompt_is_the_role_text_then_the_brief(self):
        prompt = meta_prompt(self.scratch)
        self.assertTrue(META_AGENT.is_file())
        self.assertFalse(prompt.startswith("---"))  # front matter stripped
        self.assertIn("You propose one edit to one skill.", prompt)
        self.assertTrue(prompt.endswith("# Skill tuning brief\n\nBRIEF BODY\n"))

    def test_worker_starts_in_the_scratch_folder_with_the_allowlist(self):
        reply = run_meta(self.table, self.scratch, "sonnet", self.tmp / "meta")
        self.assertEqual("fake intent: tightened the rules", reply)
        calls = self.fake_calls()
        self.assertEqual(1, len(calls))
        self.assertEqual(str(self.scratch.resolve()), calls[0]["cwd"])
        self.assertEqual(list(META_TOOLS), calls[0]["tools"])
        self.assertEqual(EXPECTED_FLAGS, calls[0]["args"])
        self.assertNotIn("Bash", calls[0]["args"])
        self.assertTrue((self.tmp / "meta" / "transcript.jsonl").is_file())
        self.assertFalse((self.scratch / "transcript.jsonl").exists())  # the transcript stays outside the scratch
        self.assertEqual({}, json.loads((self.tmp / "procs.json").read_text()))

    def test_worker_is_recorded_while_it_runs(self):
        seen = []
        original = ProcessTable._update

        def spy(table, pid, record):
            if record is not None:
                seen.append(record["label"])
            original(table, pid, record)
        with mock.patch.object(ProcessTable, "_update", spy):
            run_meta(self.table, self.scratch, "sonnet", self.tmp / "meta")
        self.assertEqual(["meta brief-001"], seen)

    def test_memory_floor_applies_before_the_start(self):
        with mock.patch.object(procs, "wait_for_memory", side_effect=RunnerError("memory wait limit")) as wait:
            with self.assertRaises(RunnerError):
                run_meta(self.table, self.scratch, "sonnet", self.tmp / "meta")
        wait.assert_called_once_with(self.table.floor_mb)
        self.assertEqual([], self.fake_calls())

    def test_failed_worker_is_a_runner_error(self):
        with mock.patch.dict("os.environ", {"FAKE_CLAUDE_FAIL": "1"}):
            with self.assertRaises(RunnerError):
                run_meta(self.table, self.scratch, "sonnet", self.tmp / "meta")


if __name__ == "__main__":
    unittest.main()
