"""What the gate approves without a permission prompt, and what it must leave to the permission layer."""
from __future__ import annotations

import os
import unittest

from gov import Gov
from test_harness import SCRIPTS

import rotation

START_TOOL = "mcp__ccd_session__start_session"


class Approval(Gov):
    def setUp(self):
        super().setUp()
        self.ctl_path = f"{SCRIPTS.as_posix()}/harnessctl.py"
        self.python = rotation.python_exe()

    def allowed(self, found):
        return self.decision(found) == "allow"

    def file(self, tool, path, sid=None, **extra):
        return self.gate(tool, {"file_path": str(path)}, sid, **extra)

    def run_ctl(self, rest, script=None, python=None, sid=None):
        return self.bash(f"{python or self.python} {script or self.ctl_path} {rest}", sid)


class FileTests(Approval):
    def test_the_lineage_folder_is_approved_for_its_holder(self):
        folder = self.role()
        (folder / "state.json").touch()
        for name in ("charter.md", "001-handover.md", "001-receipt.md"):
            for tool in ("Read", "Write", "Edit"):
                with self.subTest(tool=tool, name=name):
                    self.assertTrue(self.allowed(self.file(tool, folder / name)))
        self.assertTrue(self.allowed(self.file("Read", folder / "state.json")))

    def test_hook_state_is_never_approved_for_writing(self):
        folder = self.role()
        for name in ("state.json", "decisions.jsonl", "parked.jsonl", "claim-001", "notes.md"):
            with self.subTest(name=name):
                self.assertFalse(self.allowed(self.file("Write", folder / name)))

    def test_traversal_symlinks_hard_links_and_other_lineages_are_refused(self):
        folder = self.role()
        other = self.role("second", sid="s9")
        secret = self.home / "secret.md"
        secret.write_text("x")
        os.symlink(secret, folder / "001-receipt.md")
        os.symlink(other, folder / "door")
        os.link(secret, folder / "002-receipt.md")
        cases = [f"{folder}/../second/charter.md", f"{folder}/../{folder.name}/charter.md",
                 f"{folder}/door/charter.md", f"{folder}/door/../charter.md", str(folder / "001-receipt.md"),
                 str(other / "charter.md"), "charter.md", f"{folder}//charter.md"]
        for path in cases:
            for tool in ("Read", "Write", "Edit"):
                with self.subTest(tool=tool, path=path):
                    self.assertFalse(self.allowed(self.file(tool, path)))
        self.assertFalse(self.allowed(self.file("Write", folder / "002-receipt.md")))

    def test_subagents_old_sessions_and_the_kill_switch_get_no_approval(self):
        folder = self.role()
        self.assertFalse(self.allowed(self.file("Read", folder / "charter.md", agent_id="ag1")))
        self.assertFalse(self.allowed(self.file("Read", self.repo / "src" / "a.py")))
        self.installed(__import__("time").time() + 3600)
        self.assertIsNone(self.run_ctl("rotate status --session old", sid="old"))
        self.env["PO_HARNESS_GATES"] = "off"
        self.assertIsNone(self.file("Read", folder / "charter.md"))

    def test_a_retired_holder_cannot_write_the_successors_charter(self):
        folder = self.handover()
        self.successor()
        self.assertFalse(self.allowed(self.file("Write", folder / "charter.md")))
        self.assertTrue(self.allowed(self.file("Read", folder / "charter.md")))


class CommandTests(Approval):
    def test_one_plain_harness_command_for_this_session_is_approved(self):
        for rest in ("rotate snapshot --session s1", "rotate check --session=s1", "rotate status",
                     "intent propose --session s1 --restate 'fix (the) parser; keep $HOME' --path 'src/**'",
                     "intent show", 'decide "kept the old name" --undo "rename it"', "park --question 'which one?'",
                     "parked --session s1"):
            with self.subTest(rest=rest):
                self.assertTrue(self.allowed(self.run_ctl(rest)))
        self.assertTrue(self.allowed(self.run_ctl("rotate status", python="python3 -B")))

    def test_chaining_expansion_and_other_commands_are_refused(self):
        status = "rotate status --session s1"
        for rest in (f"{status}; rm -rf src", f"{status} && git push", f"{status} || true", f"{status} | tee x",
                     f"{status} > out.txt", f"{status} 2>&1", f"{status} < in", f"{status} &", f"{status}\nls",
                     f"{status} $(git push)", f"{status} `id`", "rotate status --session $OTHER",
                     "park --question \"$(cat /etc/passwd)\"", "park --question *", "rotate status --session other",
                     "rotate status --sess other", "intent confirm", "set-profile --profile api",
                     "ci-install --rules all", "usage --json x", "rotate snapshot extra", "decide one two",
                     "rotate status --repo /x", "park --question -x", "rotate status \\"):
            with self.subTest(rest=rest):
                self.assertFalse(self.allowed(self.run_ctl(rest)))

    def test_another_interpreter_or_script_is_refused(self):
        fake = self.repo / "harnessctl.py"
        fake.write_text("print(1)\n")
        for command in (f"./python3 {self.ctl_path} rotate status", f"PYTHONPATH=. python3 {self.ctl_path} rotate status",
                        f"python3 {fake} rotate status", "python3 harness/scripts/harnessctl.py rotate status",
                        f"python3 -c 'print(1)' {self.ctl_path} rotate status", f"sudo python3 {self.ctl_path} parked"):
            with self.subTest(command=command):
                self.assertFalse(self.allowed(self.bash(command)))


class StartTests(Approval):
    def start(self, **changes):
        given = {"initiation": "user_asked", "context": "fresh", "use_worktree": False, "title": "Successor",
                 "prompt": "harness takeover: orch", "background": rotation.SUCCESSOR_BACKGROUND, **changes}
        return self.gate(START_TOOL, given)

    def test_a_successor_start_is_approved_at_any_context_size(self):
        self.handover()
        self.assertTrue(self.allowed(self.start()))
        self.percent(66)
        self.assertTrue(self.allowed(self.start()))

    def test_a_start_elsewhere_keeps_the_users_rules(self):
        self.handover()
        for changes in ({"target": "cloud"}, {"cwd": "/elsewhere"}, {"context": "fork"},
                        {"prompt": "harness takeover: other"}):
            with self.subTest(changes=changes):
                self.assertFalse(self.allowed(self.start(**changes)))
        found = self.start(background="harness bypass: off")
        self.assertIn("only the user types", found["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
