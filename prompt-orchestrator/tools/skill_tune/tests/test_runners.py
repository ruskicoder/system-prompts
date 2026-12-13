"""Runners against the fake claude: the run_eval.py --isolated adapter, behaviour runs, grading, scripted checks."""
import json
import shutil
import unittest

from helpers import FakeClaude, make_repo
from tools.skill_tune.evalset import Item, load_items
from tools.skill_tune.procs import ProcessTable, RunnerError
from tools.skill_tune.runners import render_transcript, run_behaviour, run_trigger


class RunnerTest(FakeClaude):
    def setUp(self):
        super().setUp()
        self.po = make_repo(self.tmp)
        self.table = ProcessTable(self.tmp / "procs.json")
        self.skills = self.tmp / "generated"
        for name in ("demo", "communication-tone", "prose-and-wording"):
            (self.skills / name).mkdir(parents=True)
            shutil.copy2(self.po / "skills" / f"{name}.md", self.skills / name / "SKILL.md")
        self.items = {i.id: i for i in load_items(self.po / "evals" / "demo")}

    def query(self, text: str, positive: bool = True) -> Item:
        return Item("query:x", "trigger", text, should_trigger=positive)

    def test_trigger_adapter_runs_run_eval_isolated(self):
        self.assertTrue(run_trigger(self.table, self.po, self.skills / "demo", self.query("please check kw-alpha"),
                                    "sonnet", self.tmp / "w1"))
        self.assertFalse(run_trigger(self.table, self.po, self.skills / "demo", self.query("other kw-zzz"),
                                     "sonnet", self.tmp / "w2"))
        calls = self.fake_calls()
        self.assertEqual(2, len(calls))
        for call in calls:
            self.assertEqual(["Skill", "Read", "Glob", "Grep"], call["tools"])
            self.assertIn("skilltrig-", call["cwd"])  # run_eval.py's throwaway project
        self.assertEqual({}, json.loads((self.tmp / "procs.json").read_text()))

    def test_trigger_adapter_reports_a_broken_runner(self):
        (self.po / "skills" / "skill-creator" / "scripts" / "run_eval.py").write_text("raise SystemExit(3)\n")
        with self.assertRaises(RunnerError):
            run_trigger(self.table, self.po, self.skills / "demo", self.query("kw-alpha"), "sonnet", self.tmp / "w")

    def test_behaviour_run_and_grader(self):
        work = self.tmp / "slot"
        units = run_behaviour(self.table, self.po, "demo", self.skills / "demo", self.skills,
                              self.items["case:6"], "sonnet", "opus", work)
        self.assertEqual(5, len(units))
        self.assertTrue(units["case:6#5"]["met"])  # "Contains no em dash" is decided by script
        self.assertIn("scripted", units["case:6#5"]["evidence"])
        self.assertFalse(units["case:6#1"]["met"])
        self.assertEqual("rule-missing", units["case:6#1"]["class"])
        for name in ("transcript.jsonl", "transcript.md", "final.md", "grading.json"):
            self.assertTrue((work / name).exists(), name)
        target, grader = self.fake_calls()
        self.assertEqual(["Skill", "Read", "Glob", "Grep", "Bash", "Write", "Edit"], target["tools"])
        self.assertEqual(["Read", "Glob", "Grep", "Write"], grader["tools"])

    def test_skill_text_reaches_the_reply_and_the_grader(self):
        skill = self.skills / "demo" / "SKILL.md"
        skill.write_text(skill.read_text() + "\nexpectation 6.1 met\n")
        units = run_behaviour(self.table, self.po, "demo", self.skills / "demo", self.skills,
                              self.items["case:6"], "sonnet", "opus", self.tmp / "slot")
        self.assertTrue(units["case:6#1"]["met"])

    def test_em_dash_in_the_reply_fails_the_scripted_unit(self):
        skill = self.skills / "demo" / "SKILL.md"
        skill.write_text(skill.read_text() + "\nA rule \u2014 with a dash.\n")
        units = run_behaviour(self.table, self.po, "demo", self.skills / "demo", self.skills,
                              self.items["case:6"], "sonnet", "opus", self.tmp / "slot")
        self.assertFalse(units["case:6#5"]["met"])
        self.assertEqual("form-violation", units["case:6#5"]["class"])

    def test_fixtures_are_placed_at_their_repository_paths(self):
        run_behaviour(self.table, self.po, "demo", self.skills / "demo", self.skills,
                      self.items["case:2"], "sonnet", "opus", self.tmp / "slot")
        final = (self.tmp / "slot" / "final.md").read_text()
        self.assertIn("files: evals/demo/files/shared.py evals/demo/files/single.py", final)

    def test_crash_is_a_runner_error(self):
        item = Item("case:9", "behaviour", "[crash] review", expectations=("x",))
        with self.assertRaises(RunnerError):
            run_behaviour(self.table, self.po, "demo", self.skills / "demo", self.skills, item, "sonnet", "opus",
                          self.tmp / "slot")
        self.assertEqual(1, len(self.fake_calls()))  # no grader call after a failed target run

    def test_transcript_rendering_is_bounded(self):
        events = [{"type": "user", "message": {"content": [{"type": "tool_result", "content": "x" * 5000}]}},
                  {"type": "result", "result": "done"}]
        text = render_transcript(events)
        self.assertLess(len(text), 1200)
        self.assertIn("done", text)


if __name__ == "__main__":
    unittest.main()
