"""Tests for the Addendum A detectors and the guard.prose-edit hook.

Run: python3 -B -m unittest discover -s skills/ci-enforcement/tests -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL))

import addendum_a  # noqa: E402
import guard  # noqa: E402

EM = "—"

DETECTED = {
    "prose.inline-list-colon": [
        "Response data is generated once, for the session: success, error and timeout.",
        "Base class of the workers: lifecycle, callback and thread posting.",
        "Note: the worker restarts.",
    ],
    "prose.quantifier": ["The handler is called for every result.", "The worker never stops."],
    "prose.back-reference": [
        "The controller creates the worker and starts it.",
        "It lives in the tools folder.",
        "This means the worker restarts.",
        "The worker posts them.",
    ],
    "prose.sequence-word": ["The controller then creates the worker."],
    "prose.x-not-y": [
        "The external app displays the screens, not this app.",
        "This is not a preference, it is a requirement.",
    ],
    "prose.spaced-dash": ["The worker reads the records - then posts the result."],
}
CLEAN = [
    "On the background thread, the worker reads the records.",
    "Write 3 - 5 or 16 - 24 px.",
    "**Done:**",
    "The job runs at 10:30 on Monday.",
    "The tool checks not only prose but also commits.",
    "This file holds the registry.",
    "It is possible that the check fails.",
    "| every | it, not x |",
    "## Every rule",
]


def ids(line: str) -> set[str]:
    return {checker for checker, _ in addendum_a.scan_line(line)}


class DetectorTests(unittest.TestCase):
    def test_each_shape_is_detected(self):
        for checker, lines in DETECTED.items():
            for line in lines:
                self.assertIn(checker, ids(line), line)

    def test_clean_lines_pass(self):
        for line in CLEAN:
            self.assertEqual(ids(line), set(), line)

    def test_waiver_applies_to_the_quantifier_only(self):
        self.assertEqual(ids("Never push to main. prose-allow"), set())
        self.assertIn("prose.back-reference", ids("Never push it to main. prose-allow"))

    def test_front_matter_is_skipped(self):
        masked = raw = "---\ndescription: every rule, it and them\n---\nThe worker runs.\n"
        self.assertEqual(addendum_a.scan(masked, raw), [])


BLOCK_HOME = tempfile.TemporaryDirectory()
Path(BLOCK_HOME.name, "config").mkdir()
Path(BLOCK_HOME.name, "config", "harness.toml").write_text('[prose]\nguard = "block"\n', encoding="utf-8")
BLOCK_ENV = {"PO_HARNESS_HOME": BLOCK_HOME.name}


def call(tool: str, env: dict | None = None, **tool_input) -> subprocess.CompletedProcess:
    payload = {"tool_name": tool, "tool_input": tool_input, "cwd": "/tmp"}
    return subprocess.run([sys.executable, "-B", str(SKILL / "guard.py")], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=60,
                          env={**os.environ, **(BLOCK_ENV if env is None else env)})


class EditGuardTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def path(self, name: str, text: str | None = None) -> str:
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if text is not None:
            p.write_text(text, encoding="utf-8")
        return str(p)

    def test_write_with_an_em_dash_is_refused(self):
        out = call("Write", file_path=self.path("a.md"), content=f"The rule is loaded {EM} verify it.\n")
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertIn("prose.em-dash", out.stderr)
        self.assertIn("line 1", out.stderr)

    def test_clean_write_is_allowed(self):
        out = call("Write", file_path=self.path("a.md"), content="On Monday, the job runs.\n")
        self.assertEqual((out.returncode, out.stderr), (0, ""))

    def test_old_violations_stay_but_new_ones_block(self):
        old = f"The build is green {EM} ship it.\nOn Monday, the job runs.\n"
        target = self.path("old.md", old)
        keep = call("Edit", file_path=target, old_string="On Monday, the job runs.", new_string="On Tuesday, the job runs.")
        self.assertEqual(keep.returncode, 0, keep.stderr)
        add = call("Edit", file_path=target, old_string="On Monday, the job runs.",
                   new_string="On Monday, the job runs for every result.")
        self.assertEqual(add.returncode, 2, add.stderr)
        self.assertIn("prose.quantifier", add.stderr)
        self.assertNotIn("em-dash", add.stderr)

    def test_unchanged_write_of_a_flawed_file_is_allowed(self):
        text = f"The build is green {EM} ship it.\n"
        target = self.path("same.md", text)
        self.assertEqual(call("Write", file_path=target, content=text).returncode, 0)

    def test_waiver_passes_quantifier_but_not_em_dash(self):
        ok = call("Write", file_path=self.path("w.md"), content="Never push to main. <!-- prose-allow -->\n")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        bad = call("Write", file_path=self.path("w2.md"), content=f"Never push {EM} prose-allow\n")
        self.assertEqual(bad.returncode, 2, bad.stderr)

    def test_multiedit_is_checked(self):
        target = self.path("m.md", "On Monday, the job runs.\nOn Friday, the job stops.\n")
        out = call("MultiEdit", file_path=target, edits=[
            {"old_string": "runs", "new_string": "starts"},
            {"old_string": "stops", "new_string": "stops. Let's rest"}])
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertIn("prose.banned-opener", out.stderr)

    def test_code_files_are_checked_on_comment_lines_only(self):
        comment = call("Write", file_path=self.path("c.py"), content=f"# keep this {EM} always\nx = 1\n")
        self.assertEqual(comment.returncode, 2, comment.stderr)
        string = call("Write", file_path=self.path("d.py"), content=f'x = "a {EM} b"\n')
        self.assertEqual(string.returncode, 0, string.stderr)

    def test_other_files_and_exempt_paths_are_allowed(self):
        bad = f"Install it {EM} then run it.\n"
        for name in ("data.json", "tests/fixtures/x.md", "node_modules/p/README.md", "packs/p/skills/s/SKILL.md"):
            self.assertEqual(call("Write", file_path=self.path(name), content=bad).returncode, 0, name)

    def test_existing_exempt_files_stay_exempt_new_markers_are_refused(self):
        third = f"---\norigin: third-party\n---\nInstall it {EM} then run it.\n"
        generated = f"<!-- Generated from skills/x.md. Edit the source file. -->\nInstall it {EM} run it.\n"
        for name, text in (("t.md", third), ("g.md", generated)):
            target = self.path(name, text)
            self.assertEqual(call("Write", file_path=target, content=text + "More text.\n").returncode, 0, name)
            fresh = call("Write", file_path=self.path("new-" + name), content=text)
            self.assertEqual(fresh.returncode, 2, fresh.stderr)
            self.assertIn("prose.exemption-marker", fresh.stderr)

    def test_memory_folder_under_dot_claude_is_checked(self):
        out = call("Write", file_path=self.path(".claude/projects/p/memory/n.md"), content=f"Note {EM} fact.\n")
        self.assertEqual(out.returncode, 2, out.stderr)

    def test_unrebuildable_edit_is_left_to_the_tool(self):
        target = self.path("e.md", "On Monday, the job runs.\n")
        out = call("Edit", file_path=target, old_string="absent text", new_string=f"x {EM} y")
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_bash_calls_still_reach_the_command_guard(self):
        self.assertEqual(call("Bash", command="gh pr merge 3 --admin").returncode, 2)
        self.assertEqual(call("Bash", command="ls").returncode, 0)


class WarnModeTests(unittest.TestCase):
    """The default on this machine: a note with the violations, and the action goes ahead."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.env = {"PO_HARNESS_HOME": str(self.dir / "home")}
        self.text = f"The rule is loaded {EM} verify it.\n" * 5

    def context(self, out):
        self.assertEqual(0, out.returncode, out.stderr)
        return json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_an_edit_is_warned_with_three_findings_at_most(self):
        note = self.context(call("Write", self.env, file_path=str(self.dir / "a.md"), content=self.text))
        self.assertIn("guard.prose-edit (warning)", note)
        self.assertEqual(3, note.count("line "))
        self.assertIn("more", note)

    def test_a_commit_message_is_warned(self):
        note = self.context(call("Bash", self.env, command=f'git commit -m "Fixed {EM} done"'))
        self.assertIn("guard.prose-message (warning)", note)

    def test_a_repo_file_turns_refusal_on_for_that_repo(self):
        (self.dir / ".harness.toml").write_text('[prose]\nguard = "block"\n', encoding="utf-8")
        out = call("Write", self.env, file_path=str(self.dir / "a.md"), content=self.text)
        self.assertEqual(2, out.returncode, out.stderr)

    def test_the_other_guards_still_refuse(self):
        out = call("Bash", self.env, command="git push --force origin main")
        self.assertEqual(2, out.returncode, out.stderr)


if __name__ == "__main__":
    unittest.main()
