"""Fixture for the governance tests: a repo, a transcript, an install record and hook helpers."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

from test_harness import SCRIPTS, TempHome, h

import ledger  # noqa: E402  (on sys.path through test_harness)
import rotation  # noqa: E402

WINDOW = 200_000
WORK = "python3 build.py"  # neither a read nor a save: blocked while a session rotates
STOPPED = "git push --force origin main"  # on the catastrophic list


class Gov(TempHome):
    """A governed session `s1` that started after the gates were installed."""

    sid = "s1"

    def setUp(self):
        super().setUp()
        self.installed(time.time() - 3600)
        self.repo = self.home / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "T")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.py").write_text("x = 1\n")
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "d.md").write_text("doc\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")
        self.transcript = self.home / "s1.jsonl"
        self.write_transcript(20_000)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, env=self.env)

    def installed(self, stamp):
        h.write_json(h.state_dir() / "install-manifest.json", {"gates_installed_at": stamp})

    def write_transcript(self, tokens, path=None, started=None, extra=(), model="claude-opus-5-5"):
        stamp = dt.datetime.fromtimestamp(started or time.time(), dt.timezone.utc).isoformat()
        usage = {"input_tokens": 2, "cache_creation_input_tokens": 1000,
                 "cache_read_input_tokens": tokens - 1002, "output_tokens": 5}
        rows = [{"type": "user", "timestamp": stamp, "message": {"content": "please fix the parser"}},
                *extra,
                {"type": "assistant", "timestamp": stamp, "isSidechain": False, "message": {"model": model, "usage": usage}}]
        (path or self.transcript).write_text("".join(json.dumps(r) + "\n" for r in rows))

    def percent(self, value, path=None):
        self.write_transcript(int(WINDOW * value / 100), path)

    def payload(self, event, sid=None, **extra):
        return {"session_id": sid or self.sid, "cwd": str(self.repo), "hook_event_name": event,
                "transcript_path": str(extra.pop("transcript", self.transcript)), **extra}

    def gate(self, tool, tool_input, sid=None, window=WINDOW, **extra):
        if window:
            extra["context_window"] = {"context_window_size": window}
        out = self.hook("gate.py", self.payload("PreToolUse", sid, tool_name=tool, tool_input=tool_input,
                                                tool_use_id=extra.pop("tool_use_id", "tu1"), **extra))
        return json.loads(out)["hookSpecificOutput"] if out else None

    def bash(self, command, sid=None, **extra):
        return self.gate("Bash", {"command": command}, sid, **extra)

    def write(self, path, sid=None, **extra):
        return self.gate("Write", {"file_path": str(path), "content": "y\n"}, sid, **extra)

    def decision(self, found):
        return (found or {}).get("permissionDecision")

    def note(self, found):
        return (found or {}).get("additionalContext", "")

    def assertPushes(self, found, message=None):
        """The call runs, and the reminder to rotate comes with the result."""
        self.assertPasses(found, message)
        self.assertIn("rotate snapshot", self.note(found), message)

    def assertPasses(self, found, message=None):
        """Not refused and not asked: silent, or approved as housekeeping."""
        self.assertIn(self.decision(found), (None, "allow"), message)

    def prompt(self, text, sid=None, **extra):
        return self.hook("mode_hook.py", self.payload("UserPromptSubmit", sid, prompt=text, **extra), "prompt")

    def stop(self, message="done", sid=None, active=False, **extra):
        extra.setdefault("context_window", {"context_window_size": WINDOW})
        out = self.hook("audit_gate.py", self.payload("Stop", sid, last_assistant_message=message,
                                                      stop_hook_active=active, **extra))
        return json.loads(out) if out else {}

    def ctl(self, *args, sid=None):
        return subprocess.run([sys.executable, "-B", str(SCRIPTS / "harnessctl.py"), *args, "--session",
                               sid or self.sid], capture_output=True, text=True, env=self.env, cwd=self.repo,
                              timeout=60)

    def ctx(self, sid=None):
        return ledger.Ctx(sid or self.sid)

    def role(self, name="orch", sid=None, **extra):
        out = self.prompt(f"harness role: {name}", sid, **extra)
        self.assertIn(f"lineage {name} created", out)
        return Path(self.ctx(sid).ldir)

    def contract(self, *paths, confirm=True, sid=None):
        args = ["intent", "propose", "--restate", "fix the parser"]
        for path in paths:
            args += ["--path", path]
        self.assertEqual(0, self.ctl(*args, sid=sid).returncode)
        if confirm:
            self.assertIn("confirmed", self.prompt("yes", sid))

    def command(self, sub):
        return f"{rotation.python_exe()} {SCRIPTS.as_posix()}/harnessctl.py rotate {sub} --session {self.sid}"

    def fill(self, folder, claims="- verified: tests pass | evidence: exit 0", verify="1. run git status",
             read_first="- none"):
        charter = folder / "charter.md"
        charter.write_text("# Charter: orch\n\n## Role\norch\n\n## Method\nplan, build, check\n\n## Process\n"
                           f"review before merge\n\n## Standing instructions\nnone\n\n## Read first\n{read_first}\n")
        self.assertEqual(0, self.ctl("rotate", "snapshot").returncode)
        path = next(folder.glob("*-handover.md"))
        path = sorted(folder.glob("*-handover.md"))[-1]
        text = path.read_text()
        start = text.index("## Current plan")
        path.write_text(text[:start] + "## Current plan\nfix the parser, then add a check\n\n## What worked\n"
                        "the unit run\n\n## What failed\nnone\n\n## In flight\nparser fix\n\n## Waiting on the user\nnone\n\n"
                        f"## Claims\n{claims}\n\n## Verify first\n{verify}\n")
        return path

    def handover(self, name="orch"):
        """A lineage held by s1 with a handover that passes check."""
        folder = self.role(name)
        self.fill(folder)
        result = self.ctl("rotate", "check")
        self.assertEqual(0, result.returncode, result.stdout)
        self.assertEqual("allow", self.decision(self.gate("Read", {"file_path": str(folder / "charter.md")})))  # records the window
        return folder

    def successor(self, sid="s2", lineage="orch", percent=10):
        transcript = self.home / f"{sid}.jsonl"
        self.percent(percent, transcript)
        return self.prompt(f"harness takeover: {lineage}", sid, transcript=transcript)
