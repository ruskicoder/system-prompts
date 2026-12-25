"""What the gate approves without a permission prompt, and what it must leave to the permission layer."""
from __future__ import annotations

import os
import unittest

from gov import Gov
from test_harness import SCRIPTS, h




class Approval(Gov):
    def setUp(self):
        super().setUp()
        self.ctl_path = f"{SCRIPTS.as_posix()}/harnessctl.py"
        self.python = h.python_exe()

    def allowed(self, found):
        return self.decision(found) == "allow"

    def file(self, tool, path, sid=None, **extra):
        return self.gate(tool, {"file_path": str(path)}, sid, **extra)

    def run_ctl(self, rest, script=None, python=None, sid=None):
        return self.bash(f"{python or self.python} {script or self.ctl_path} {rest}", sid)


class CommandTests(Approval):
    def test_one_plain_harness_command_for_this_session_is_approved(self):
        for rest in ("parked --session=s1",
                     "intent propose --session s1 --restate 'fix (the) parser; keep $HOME' --path 'src/**'",
                     "intent show", 'decide "kept the old name" --undo "rename it"', "park --question 'which one?'",
                     "parked --session s1"):
            with self.subTest(rest=rest):
                self.assertTrue(self.allowed(self.run_ctl(rest)))
        self.assertTrue(self.allowed(self.run_ctl("parked", python="python3 -B")))

    def test_chaining_expansion_and_other_commands_are_refused(self):
        status = "parked --session s1"
        for rest in (f"{status}; rm -rf src", f"{status} && git push", f"{status} || true", f"{status} | tee x",
                     f"{status} > out.txt", f"{status} 2>&1", f"{status} < in", f"{status} &", f"{status}\nls",
                     f"{status} $(git push)", f"{status} `id`", "parked --session $OTHER",
                     "park --question \"$(cat /etc/passwd)\"", "park --question *", "parked --session other",
                     "parked --sess other", "intent confirm", "set-profile --profile api",
                     "ci-install --rules all", "usage --json x", "parked extra", "decide one two",
                     "parked --repo /x", "park --question -x", "parked \\"):
            with self.subTest(rest=rest):
                self.assertFalse(self.allowed(self.run_ctl(rest)))

    def test_another_interpreter_or_script_is_refused(self):
        fake = self.repo / "harnessctl.py"
        fake.write_text("print(1)\n")
        for command in (f"./python3 {self.ctl_path} parked", f"PYTHONPATH=. python3 {self.ctl_path} parked",
                        f"python3 {fake} parked", "python3 harness/scripts/harnessctl.py parked",
                        f"python3 -c 'print(1)' {self.ctl_path} parked", f"sudo python3 {self.ctl_path} parked"):
            with self.subTest(command=command):
                self.assertFalse(self.allowed(self.bash(command)))


if __name__ == "__main__":
    unittest.main()
