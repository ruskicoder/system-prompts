"""End-to-end runs of the command line against the fixture repository and the fake claude.

Covers AC 1, 2, 3, 6, 7, 8, 10, 11, 12, 13, 14, 16, 17 (state side), 18 and 19, and the headless
Meta worker that brief starts.
"""
import contextlib
import io
import json
import os
import subprocess
import threading
import time
import unittest
from pathlib import Path

from helpers import FakeClaude, git, make_repo, snapshot_tree
from tools.skill_tune import Refusal, read_json
from tools.skill_tune import run as runs
from tools.skill_tune.cli import main
from tools.skill_tune.run import Run
from tools.skill_tune.runners import META_TOOLS

HOLDOUT_PROMPTS = ("Review case 1.", "Review case 2.")


class FlowTest(FakeClaude):
    def setUp(self):
        super().setUp()
        self.po = make_repo(self.tmp)
        self.top = self.po.parent
        self.state = self.po / "ignore" / "skill-tune" / "demo"

    def cli(self, *args: str) -> tuple[int, object, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args), root=self.po)
        text = out.getvalue()
        try:
            return code, json.loads(text) if text.strip() else None, err.getvalue()
        except ValueError:
            return code, text, err.getvalue()

    def ok(self, *args: str):
        code, data, err = self.cli(*args)
        self.assertEqual(0, code, err)
        return data

    def refused(self, code_name: str, *args: str) -> None:
        code, _, err = self.cli(*args)
        self.assertEqual(2, code)
        self.assertIn(f"refused: {code_name}", err)

    def start(self, *estimate_args: str) -> str:
        self.ok("estimate", "--skill", "demo", *estimate_args)
        return self.ok("start", "--skill", "demo", "--max-parallel", "4")["run_id"]

    def edit(self, scratch: Path, old: str, new: str) -> None:
        path = scratch / "edit" / "skills" / "demo.md"
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new))

    def ingest(self, run_id: str, scratch: Path) -> dict:
        return self.ok("ingest", "--run", run_id, "--scratch", str(scratch), "--max-parallel", "4")

    def holdout_ids(self, run_id: str) -> list[str]:
        return Run.find(self.po, run_id).split["holdout"]

    # -------------------------------------------------------------- the full path

    def test_full_run_passes_the_gate_and_writes_only_under_ignore(self):
        before = snapshot_tree(self.top)
        refs = git(self.top, "for-each-ref") + git(self.top, "rev-parse", "HEAD")

        report = self.ok("estimate", "--skill", "demo", "--neighbours", "other")  # AC 1
        self.assertIsNone(report["blocking"])
        self.assertEqual({"trigger_queries": 4, "behaviour_cases": 4}, report["tune"])
        self.assertEqual({"trigger_queries": 2, "behaviour_cases": 2}, report["holdout"])
        self.assertEqual({"target_processes": 132, "grader_calls": 60, "meta_spawns": 3}, report["run"])
        self.assertEqual(146, report["budget"]["target_processes"])

        run_id = self.ok("start", "--skill", "demo", "--max-parallel", "4")["run_id"]
        status = self.ok("status", "--run", run_id)
        self.assertEqual("running", status["state"])
        self.assertEqual(24, status["used"]["target_processes"])
        holdout = self.holdout_ids(run_id)
        exposure = read_json(self.state / "exposure.json")["items"]
        self.assertFalse(set(holdout) & set(exposure))

        scratch = Path(self.ok("brief", "--run", run_id, "--mode", "normal")["scratch"])
        text = (scratch / "brief" / "brief.md").read_text()
        for leaked in holdout + list(HOLDOUT_PROMPTS):  # AC 12
            self.assertNotIn(leaked, text)
        self.assertIn("case:3", text)
        self.assertTrue((scratch / "rules" / "prose-and-wording.md").exists())

        rules = "".join(f"expectation {n}.{k} met\n" for n in range(1, 7) for k in range(1, 6) if (n, k) != (6, 5))
        self.edit(scratch, "- flags a swallowed exception\n", "- flags a swallowed exception\n" + rules)
        self.edit(scratch, "kw-beta.", "kw-beta. kw-q2")
        (scratch / "edit" / "scratch-notes.txt").write_text("not part of the candidate")
        result = self.ingest(run_id, scratch)
        self.assertEqual("evaluated", result["verdict"])
        self.assertEqual(["scratch-notes.txt"], result["ignored"])

        cards = (Run.find(self.po, run_id).dir / "cards.jsonl").read_text()
        for leaked in holdout + list(HOLDOUT_PROMPTS):  # AC 12
            self.assertNotIn(leaked, cards)
        card = json.loads(cards.splitlines()[0])
        self.assertEqual("kept-as-parent", card["verdict"])
        self.assertGreater(card["net"], 0)
        self.assertTrue(card["intent_claim"].startswith("claim: "))

        gate = self.ok("gate", "--run", run_id, "--max-parallel", "4")
        self.assertEqual("gate-pass", gate["result"])
        self.assertTrue(all(gate["gate"]["conditions"].values()))
        self.assertIn("other", gate["gate"]["neighbours"])
        entries = Run.find(self.po, run_id).ledger.read()
        kinds = [(e["type"], e.get("set")) for e in entries]
        self.assertLess(kinds.index(("nominee", None)), kinds.index(("slot", "holdout")))  # AC 10
        self.assertEqual({gate["gate"]["holdout_version"]: 1}, read_json(self.state / "holdout-uses.json"))
        self.refused("wrong-state", "brief", "--run", run_id, "--mode", "normal")  # the run closes after the gate

        bundle = Path(self.ok("bundle", "--run", run_id)["bundle"])  # AC 19
        for name in ("promotion.patch", "gate.json", "summary.md"):
            self.assertTrue((bundle / name).exists(), name)
        patch = (bundle / "promotion.patch").read_text()
        self.assertIn("+expectation 1.1 met", patch)
        subprocess.run(["git", "apply", "--check", str(bundle / "promotion.patch")], cwd=self.top, check=True)
        closed = self.ok("status", "--run", run_id)  # the worktree is gone, the tuning scores stay
        self.assertFalse((Run.find(self.po, run_id).dir / "worktree").exists())
        self.assertTrue(all(c["tune_score"] is not None for c in closed["candidates"]), closed["candidates"])
        self.assertFalse((Run.find(self.po, run_id).dir / "worktree").exists())
        self.assertEqual(1, git(self.top, "worktree", "list").count("\n"))
        self.assertEqual(refs, git(self.top, "for-each-ref") + git(self.top, "rev-parse", "HEAD"))
        self.assertEqual("", git(self.top, "status", "--porcelain"))
        self.assertEqual("closed", self.ok("status", "--run", run_id)["state"])

        after = snapshot_tree(self.top)  # AC 18
        touched = {p for p in set(before) | set(after) if before.get(p) != after.get(p)}
        self.assertTrue(touched)
        outside = sorted(p for p in touched if not p.startswith("prompt-orchestrator/ignore/skill-tune/"))
        self.assertEqual([], outside)

    # -------------------------------------------------------------- blocking results

    def test_estimate_blocking_results(self):
        self.refused("target-protected", "estimate", "--skill", "vendored")  # AC 3
        self.refused("target-protected", "estimate", "--skill", "prose-and-wording")

        (self.po / "skills" / "tiny.md").write_text("---\nname: tiny\ndescription: Tiny.\n---\n\n# Tiny\n\n## Rules\nx\n")
        (self.po / "evals" / "tiny").mkdir()
        cases = [{"id": n, "prompt": "p", "files": [], "expectations": ["e"]} for n in range(1, 4)]
        (self.po / "evals" / "tiny" / "evals.json").write_text(json.dumps({"skill_name": "tiny", "evals": cases}))
        code, report, err = self.cli("estimate", "--skill", "tiny")  # AC 1, 2
        self.assertEqual(2, code)
        self.assertEqual("holdout-too-small", report["blocking"])
        self.assertIn("refused: holdout-too-small", err)
        self.assertFalse((self.po / "ignore" / "skill-tune" / "tiny").exists())
        self.refused("no-estimate", "start", "--skill", "tiny", "--max-parallel", "2")
        self.assertEqual([], self.fake_calls())

        report = self.ok("estimate", "--skill", "demo")  # AC 13 at estimate
        (self.state / "holdout-uses.json").write_text(json.dumps({report["holdout_version"]: 3}))
        code, report, _ = self.cli("estimate", "--skill", "demo")
        self.assertEqual("holdout-spent", report["blocking"])

    def test_signed_out_claude_stops_start_before_any_slot(self):
        self.ok("estimate", "--skill", "demo")
        os.environ["FAKE_CLAUDE_AUTH_FAIL"] = "1"
        self.refused("auth-failed", "start", "--skill", "demo", "--max-parallel", "2")
        self.assertEqual([], self.fake_calls())  # no trigger, behaviour or grader call
        self.assertEqual(1, len(self.fake_calls(preflight=True)))

    def test_spent_held_out_version_refuses_the_gate(self):  # AC 13
        run_id = self.start()
        version = Run.find(self.po, run_id).data["holdout_version"]
        (self.state / "holdout-uses.json").write_text(json.dumps({version: 3}))
        self.refused("holdout-spent", "gate", "--run", run_id, "--max-parallel", "2")

    # -------------------------------------------------------------- discards, stop rule, no nominee

    def test_bad_candidates_are_discarded_before_any_slot_run(self):  # AC 7, 8
        edits = [
            ("protected path", lambda s: (s / "edit" / "evals" / "demo").mkdir(parents=True)
             or (s / "edit" / "evals" / "demo" / "evals.json").write_text("{}")),
            ("front-matter key", lambda s: self.edit(s, "name: demo", "name: renamed")),
            ("prose gate", lambda s: self.edit(s, "- flags a swallowed exception", "- flags \u2014 an exception")),
            ("body budget", lambda s: self.edit(s, "# Skill: Demo\n", "# Skill: Demo\n" + "padding line\n" * 60)),
            ("validator", lambda s: self.edit(s, "description: Demo skill for the tuning tests. Fires on kw-alpha and kw-beta.",
                                              "description: ")),
        ]
        run_id = None
        for number, (label, apply) in enumerate(edits):
            if number % 2 == 0:
                run_id = self.start("--rounds", "6")
            scratch = Path(self.ok("brief", "--run", run_id, "--mode", "conserve")["scratch"])
            apply(scratch)
            calls = len(self.fake_calls())
            result = self.ingest(run_id, scratch)
            self.assertEqual("discarded", result["verdict"], label)
            self.assertTrue(result["problems"], label)
            self.assertEqual(calls, len(self.fake_calls()), label)  # no target process
            card = json.loads((Run.find(self.po, run_id).dir / "cards.jsonl").read_text().splitlines()[-1])
            self.assertEqual(("discarded", {"precheck": "form-violation"}), (card["verdict"], card["classes"]), label)
            if number % 2 == 1:
                self.refused("tuning-stopped", "brief", "--run", run_id, "--mode", "normal")  # 2 rounds without a rise
                gate = self.ok("gate", "--run", run_id, "--max-parallel", "4")
                self.assertEqual(("closed", "no-nominee"), (gate["state"], gate["result"]))
                entries = Run.find(self.po, run_id).ledger.read()
                self.assertFalse(any(e.get("set") == "holdout" for e in entries))

    def test_identical_edit_is_evaluated_once(self):
        run_id = self.start()
        scratch = Path(self.ok("brief", "--run", run_id, "--mode", "normal")["scratch"])
        calls = len(self.fake_calls())
        result = self.ingest(run_id, scratch)
        self.assertEqual("duplicate", result["verdict"])
        self.assertEqual(calls, len(self.fake_calls()))

    # -------------------------------------------------------------- interruption

    def test_continue_runs_only_missing_slots_and_checks_digests(self):  # AC 6, 16
        run_id = self.start()
        run = Run.find(self.po, run_id)
        lines = run.ledger.path.read_text().splitlines(keepends=True)
        kept, dropped = lines[:10], [json.loads(line) for line in lines[10:]]
        run.ledger.path.write_text("".join(kept) + '{"type": "slot", "trunc')  # crash mid-write
        run.mutate(lambda d: (d.update(state="paused"), d["candidates"][0].update(status="evaluating")))
        self.log.unlink()
        self.ok("continue", "--run", run_id, "--max-parallel", "3")
        expected = sum(2 if e["item"].startswith("case:") else 1 for e in dropped)
        self.assertEqual(expected, len(self.fake_calls()))
        keys = [(e["item"], e["run"]) for e in run.ledger.read() if e.get("type") == "slot"]
        self.assertEqual(24, len(keys))
        self.assertEqual(24, len(set(keys)))

        trigger = run.wt_po / "evals" / "demo" / "trigger.json"
        trigger.write_text(trigger.read_text().replace("kw-n1", "kw-n9"))
        self.refused("evals-changed", "continue", "--run", run_id, "--max-parallel", "2")
        self.refused("evals-changed", "gate", "--run", run_id, "--max-parallel", "2")

    def test_critical_mode_and_halt_pause_the_run(self):  # AC 14, 17
        run_id = self.start()
        self.refused("power-critical", "brief", "--run", run_id, "--mode", "critical")
        self.assertEqual("paused", self.ok("status", "--run", run_id)["state"])
        self.refused("wrong-state", "brief", "--run", run_id, "--mode", "normal")
        self.assertEqual("running", self.ok("continue", "--run", run_id, "--max-parallel", "2")["state"])
        self.assertEqual({"stopped_process_groups": []}, self.ok("halt", "--run", run_id))
        self.assertEqual("paused", self.ok("status", "--run", run_id)["state"])
        gate = self.ok("gate", "--run", run_id, "--max-parallel", "2")  # gate ends tuning from a paused run
        self.assertEqual(("closed", "no-nominee"), (gate["state"], gate["result"]))
        self.refused("wrong-state", "halt", "--run", run_id)

    # -------------------------------------------------------------- the Meta worker

    def test_brief_runs_the_meta_worker_headless_in_the_scratch_folder(self):
        run_id = self.start()
        calls = len(self.fake_calls())
        result = self.ok("brief", "--run", run_id, "--mode", "normal")
        scratch = Path(result["scratch"])
        self.assertEqual("fake intent: tightened the rules", result["intent"])
        meta = self.fake_calls()[calls:]
        self.assertEqual(1, len(meta))
        self.assertEqual(str(scratch.resolve()), meta[0]["cwd"])
        self.assertEqual(list(META_TOOLS), meta[0]["tools"])
        self.assertNotIn("Bash", meta[0]["args"])
        self.assertIn("--strict-mcp-config", meta[0]["args"])
        self.assertEqual(1, self.ok("status", "--run", run_id)["used"]["meta_spawns"])
        self.edit(scratch, "- flags a swallowed exception\n", "- flags a swallowed exception\nexpectation 3.1 met\n")
        self.ingest(run_id, scratch)
        card = Run.find(self.po, run_id).cards()[-1]
        self.assertEqual("claim: fake intent: tightened the rules", card["intent_claim"])

    def test_failed_meta_worker_withdraws_the_brief(self):
        run_id = self.start()
        os.environ["FAKE_CLAUDE_FAIL"] = "1"
        self.refused("meta-failed", "brief", "--run", run_id, "--mode", "normal")
        run = Run.find(self.po, run_id)
        self.assertEqual([], run.data["briefs"])
        self.assertFalse((run.dir / "scratch" / "brief-001").exists())
        self.assertEqual("runner-error", [e for e in run.ledger.read() if e.get("type") == "meta"][-1]["status"])
        del os.environ["FAKE_CLAUDE_FAIL"]
        scratch = Path(self.ok("brief", "--run", run_id, "--mode", "normal")["scratch"])
        self.assertEqual("brief-001", scratch.name)
        self.assertEqual(2, self.ok("status", "--run", run_id)["used"]["meta_spawns"])

    def test_halt_stops_a_running_meta_worker(self):  # AC 17 for the Meta process
        run_id = self.start()
        run = Run.find(self.po, run_id)
        os.environ["FAKE_CLAUDE_SLEEP"] = "60"
        outcome = []

        def brief() -> None:
            try:
                outcome.append(runs.brief(self.po, run_id, "normal"))
            except Refusal as refusal:
                outcome.append(refusal.code)
        worker = threading.Thread(target=brief)
        began = time.monotonic()
        worker.start()
        deadline = time.monotonic() + 20
        while not read_json(run.procs.path, {}) and time.monotonic() < deadline:
            time.sleep(0.05)
        [record] = read_json(run.procs.path, {}).values()
        self.assertEqual("meta brief-001", record["label"])
        self.refused("meta-running", "ingest", "--run", run_id, "--scratch", str(run.dir / "scratch" / "brief-001"),
                     "--max-parallel", "2")
        self.assertEqual(1, len(self.ok("halt", "--run", run_id)["stopped_process_groups"]))
        worker.join(20)
        self.assertFalse(worker.is_alive())
        self.assertLess(time.monotonic() - began, 30)
        self.assertEqual(["meta-failed"], outcome)
        self.assertEqual("paused", run.data["state"])

    def test_class_override_is_recorded(self):
        run_id = self.start()
        scratch = Path(self.ok("brief", "--run", run_id, "--mode", "normal")["scratch"])
        self.edit(scratch, "- flags a swallowed exception\n", "- flags a swallowed exception\nexpectation 3.1 met\n")
        cid = self.ingest(run_id, scratch)["candidate"]
        self.refused("bad-class", "classify", "--run", run_id, "--candidate", cid, "--unit", "case:4#1", "--class", "x")
        self.ok("classify", "--run", run_id, "--candidate", cid, "--unit", "case:4#1", "--class", "rule-not-applied")
        card = Run.find(self.po, run_id).cards()[-1]
        self.assertEqual("rule-not-applied", card["classes"]["case:4#1"])
        self.assertEqual("rule-missing", card["overridden"]["case:4#1"])
        self.assertEqual("gained", card["units"]["case:3#1"])


if __name__ == "__main__":
    unittest.main()
