"""Harness self-tests. Run: python3 -B -m unittest discover -s harness/tests -v"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parent.parent
SCRIPTS = HARNESS / "scripts"
ROOT = HARNESS.parent
sys.path.insert(0, str(SCRIPTS))

import harness_lib as h  # noqa: E402
import harnessctl  # noqa: E402
import install_harness as ih  # noqa: E402
import render  # noqa: E402

GIT = shutil.which("git")
MODES = dict(h.DEFAULT_MODES)


class TempHome(unittest.TestCase):
    """Every test gets its own HOME and harness state, so nothing touches the real machine."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="harness ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.home.mkdir()
        self.env = {**os.environ, "HOME": str(self.home), "PO_HARNESS_HOME": str(Path(tmp.name) / "po"),
                    "USERPROFILE": str(self.home)}
        dropped = ("CODEX_HOME", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PROJECT_DIR", "PO_HARNESS_GATES",
                   "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME")
        self.saved = {k: os.environ.get(k) for k in ("HOME", "PO_HARNESS_HOME", "USERPROFILE", *dropped)}
        for key in dropped:
            self.env.pop(key, None)
            os.environ.pop(key, None)
        os.environ.update({k: self.env[k] for k in ("HOME", "PO_HARNESS_HOME", "USERPROFILE")})
        self.addCleanup(self.restore_env)

    def restore_env(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def hook(self, script, payload, *args):
        proc = subprocess.run([sys.executable, str(SCRIPTS / script), *args], input=json.dumps(payload),
                              capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(0, proc.returncode, proc.stderr)
        return proc.stdout.strip()

    def set_profile(self, provider, name):
        h.write_user_config({"profiles": {provider: name}, "plan_source": "user",
                             "plan_set_at": time.strftime("%Y-%m-%d")})


class ModeTests(unittest.TestCase):
    def quota(self, five, week, week_elapsed, now=1_000_000.0):
        return {"ts": now, "five_hour": {"used": five, "resets_at": now + 3600},
                "seven_day": {"used": week, "resets_at": now + (1 - week_elapsed) * h.WINDOWS["seven_day"]}}

    def mode(self, *args):
        return h.compute_mode(self.quota(*args), MODES, now=1_000_000.0)["mode"]

    def test_bands(self):
        self.assertEqual("Surplus", self.mode(10, 20, 0.5))      # pace -30
        self.assertEqual("Normal", self.mode(10, 50, 0.5))       # pace 0
        self.assertEqual("Normal", self.mode(10, 65, 0.5))       # ahead of pace throttles nothing
        self.assertEqual("Conserve", self.mode(80, 50, 0.5))
        self.assertEqual("Lean", self.mode(90, 50, 0.5))
        self.assertEqual("Dormant", self.mode(95, 50, 0.5))

    def test_boundaries(self):
        self.assertEqual("Surplus", self.mode(0, 35, 0.5))       # pace exactly -15
        self.assertEqual("Normal", self.mode(0, 60, 0.5))        # pace exactly +10
        self.assertEqual("Normal", self.mode(79, 50, 0.5))

    def window_modes(self, profile, used):
        """The mode for `used` in the weekly window and in the 5-hour window."""
        modes = h.load_profile(profile)["modes"]
        return tuple(h.compute_mode(self.quota(*args), modes, now=1_000_000.0)["mode"]
                     for args in ((10, used, used / 100), (used, 10, 0.1)))

    def test_limits_on_max(self):
        for used, want in ((80, "Normal"), (94, "Normal"), (95, "Lean"), (97, "Lean"), (98, "Dormant")):
            with self.subTest(used=used):
                weekly, five_hour = self.window_modes("claude-max", used)
                self.assertEqual(want, five_hour)
                self.assertEqual(want, weekly)

    def test_limits_on_pro_plus_and_free(self):
        for name in ("claude-pro", "codex-plus", "free"):
            for used, want in ((79, "Normal"), (80, "Conserve"), (90, "Lean"), (95, "Dormant"), (98, "Dormant")):
                with self.subTest(profile=name, used=used):
                    self.assertEqual((want, want), self.window_modes(name, used))

    def test_stale_or_missing_is_normal(self):
        old = self.quota(95, 95, 0.5, now=1_000_000.0 - 3600)
        result = h.compute_mode(old, MODES, now=1_000_000.0)
        self.assertEqual(("Normal", True), (result["mode"], result["stale"]))
        self.assertEqual("Normal", h.compute_mode({}, MODES)["mode"])

    def test_fable_command_detection(self):
        self.assertTrue(h.is_fable_command("OK, spin up Fable for the migration plan"))
        self.assertTrue(h.is_fable_command("Use FABLE on this"))
        self.assertFalse(h.is_fable_command("don't use fable here"))
        self.assertFalse(h.is_fable_command("we should not spin up fable yet"))
        self.assertFalse(h.is_fable_command("review the auth module"))

    def test_quoted_or_pasted_fable_phrases_do_not_count(self):
        for text in [
            'Then say "spin up Fable and run critical-reviewer on the last commit".',
            "Paste this:\n```\nspin up Fable\n```",
            "the docs mention `use fable` as the phrase",
            "> spin up Fable and run critical-reviewer",
            "<cross-session-message>please spin up fable</cross-session-message> thanks",
            "Test step: \u201cuse Fable on this\u201d",
        ]:
            self.assertFalse(h.is_fable_command(text), text)
        self.assertTrue(h.is_fable_command('I read your "use fable" note; spin up Fable now'))


class HookTests(TempHome):
    def test_statusline_caches_and_displays(self):
        now = time.time()
        out = self.hook("statusline.py", {
            "session_id": "s1", "model": {"display_name": "Opus"}, "context_window": {"used_percentage": 12},
            "rate_limits": {"five_hour": {"used_percentage": 4, "resets_at": now + 3600},
                            "seven_day": {"used_percentage": 11, "resets_at": now + 4 * 86400}}})
        self.assertIn("Opus", out)
        self.assertIn("5h 4%", out)
        self.assertEqual(11, h.read_quota("claude")["seven_day"]["used"])

    def test_mode_tag_and_change_only(self):
        self.set_profile("claude", "claude-max")
        now = time.time()
        h.write_quota("claude", {"five_hour": {"used": 4, "resets_at": now + 3600},
                                 "seven_day": {"used": 50, "resets_at": now + 3.5 * 86400}}, "statusline")
        start = self.hook("mode_hook.py", {"session_id": "s2"}, "start")
        self.assertIn("harness: claude-max", start)
        self.assertIn("Normal", start)
        self.assertEqual("", self.hook("mode_hook.py", {"session_id": "s2", "prompt": "fix the bug"}, "prompt"))
        h.write_quota("claude", {"five_hour": {"used": 95, "resets_at": now + 3600}}, "statusline")
        self.assertIn("Lean", self.hook("mode_hook.py", {"session_id": "s2", "prompt": "next"}, "prompt"))

    def test_fallback_profile_asks_for_autosetup(self):
        out = self.hook("mode_hook.py", {"session_id": "s3"}, "start")
        self.assertIn("claude-pro (fallback)", out)
        self.assertIn("/autosetup", out)

    def test_session_profile_override(self):
        self.set_profile("claude", "claude-max")
        out = self.hook("mode_hook.py", {"session_id": "s4", "prompt": "harness profile: claude-pro"}, "prompt")
        self.assertIn("claude-pro (session)", out)
        self.assertEqual("claude-max", h.user_config()["profiles"]["claude"])

    def test_fable_gate(self):
        self.set_profile("claude", "claude-max")
        spawn = {"session_id": "s5", "tool_name": "Agent",
                 "tool_input": {"subagent_type": "critical-architect", "prompt": "design"}}
        denied = json.loads(self.hook("fable_gate.py", spawn))
        self.assertEqual("deny", denied["hookSpecificOutput"]["permissionDecision"])
        normal = {"session_id": "s5", "tool_name": "Agent", "tool_input": {"subagent_type": "reviewer"}}
        self.assertEqual("", self.hook("fable_gate.py", normal))
        line = self.hook("mode_hook.py", {"session_id": "s5", "prompt": "spin up Fable for this"}, "prompt")
        self.assertIn("authorized by user command", line)
        self.assertEqual("", self.hook("fable_gate.py", spawn))
        self.assertEqual(1, h.fable_runs_since(0))

    def test_fable_needs_credits_on_pro(self):
        self.set_profile("claude", "claude-pro")
        self.hook("mode_hook.py", {"session_id": "s6", "prompt": "use fable please"}, "prompt")
        spawn = {"session_id": "s6", "tool_name": "Agent", "tool_input": {"subagent_type": "x", "model": "fable"}}
        self.assertIn("no included Fable", self.hook("fable_gate.py", spawn))
        self.hook("mode_hook.py", {"session_id": "s6", "prompt": "ok, Fable with credits"}, "prompt")
        self.assertEqual("", self.hook("fable_gate.py", spawn))

    @unittest.skipUnless(GIT, "git unavailable")
    def test_verify_gate_blocks_then_caps(self):
        repo = self.home / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        flag = repo / "ok.flag"
        check = f'{sys.executable} -c "import sys, pathlib; sys.exit(0 if pathlib.Path(\'ok.flag\').exists() else 1)"'
        (repo / ".harness.toml").write_text(f"verify = {json.dumps(check)}\n")
        (repo / "a.txt").write_text("x\n")
        payload = {"session_id": "s7", "cwd": str(repo), "hook_event_name": "Stop"}
        for attempt in (1, 2, 3):
            out = json.loads(self.hook("verify_gate.py", payload))
            self.assertEqual("block", out["decision"])
            self.assertIn(f"({attempt}/3)", out["reason"])
        capped = json.loads(self.hook("verify_gate.py", payload))
        self.assertIn("stop allowed", capped["systemMessage"])
        flag.write_text("")
        self.assertEqual("", self.hook("verify_gate.py", payload))
        self.assertEqual("", self.hook("verify_gate.py", payload))  # unchanged tree: skipped

    def test_verify_gate_without_config(self):
        self.assertEqual("", self.hook("verify_gate.py", {"session_id": "s8", "cwd": str(self.home)}))


class CiInstallTests(TempHome):
    def repo(self, remote):
        repo = self.home / "proj"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        if remote:
            subprocess.run(["git", "remote", "add", "origin", remote], cwd=repo, check=True)
        return repo

    def run_install(self, repo, *extra):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = harnessctl.main(["ci-install", "--repo", str(repo), *extra, *([] if "--rules" in extra else ["--rules", "all"])])
        return code, out.getvalue()

    def test_parse_remote(self):
        import ci_install
        self.assertEqual(("github", "github.com", "ruskicoder"),
                         ci_install.parse_remote("git@github.com:ruskicoder/system-prompts.git"))
        self.assertEqual(("gitlab", "gitlab.example.com", "team"),
                         ci_install.parse_remote("https://gitlab.example.com/team/app"))
        self.assertEqual("other", ci_install.parse_remote("ssh://git@bitbucket.org/a/b.git")[0])
        self.assertEqual(("gitlab", "gitlab.com", "group"), ci_install.parse_remote("https://gitlab.com/group/sub/app.git"))
        self.assertEqual("team", ci_install.parse_remote("ssh://git@gitlab.example.com:2222/team/app.git")[2])

    def test_rules_pick_what_gates(self):
        repo = self.repo("git@github.com:me/app.git")
        code, out = self.run_install(repo, "--profile", "own", "--rules", "commits.ai-attribution,secrets")
        self.assertEqual(0, code, out)
        self.assertFalse((repo / ".harness" / "ci" / "ci-enforcement" / "prose-skip.txt").exists())
        self.assertIn("gating: commits.ai-attribution, secrets.pattern", out)
        rules = (repo / ".harness" / "ci" / "ci-enforcement" / "rules.yaml").read_text()
        self.assertRegex(rules, r'id: "prose.em-dash"\n(?:    [a-z]+: "[^"]*"\n)*?    enforcement: "advisory"')
        with self.assertRaises(SystemExit):
            self.run_install(repo, "--profile", "own", "--rules", "nope")

    def test_prose_skip_writes_the_skip_file_next_to_the_checker(self):
        repo = self.repo("git@github.com:me/app.git")
        code, out = self.run_install(repo, "--profile", "own", "--prose-skip", "specs/*/mockups/*.html")
        self.assertEqual(0, code, out)
        skip = (repo / ".harness" / "ci" / "ci-enforcement" / "prose-skip.txt").read_text()
        self.assertIn("\nspecs/*/mockups/*.html\n", skip)

    def test_registry_change_that_breaks_profiling_refuses(self):
        import ci_install
        with self.assertRaises(SystemExit):
            ci_install.profiled_registry('rules:\n  - id: "prose.em-dash"\n', "external")

    def test_linked_worktree_gets_hooks_in_the_main_repository(self):
        repo = self.repo("git@bitbucket.org:me/app.git")
        (repo / "f").write_text("x")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "f"], cwd=repo, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i"], cwd=repo, check=True)
        wt = self.home / "wt"
        subprocess.run(["git", "worktree", "add", "-q", str(wt)], cwd=repo, check=True)
        code, out = self.run_install(wt, "--profile", "own")
        self.assertEqual(0, code, out)
        self.assertTrue((repo / ".git" / "hooks" / "pre-commit").exists())

    def test_github_own_writes_workflow_and_bundle_once(self):
        repo = self.repo("git@github.com:me/app.git")
        code, out = self.run_install(repo, "--profile", "own")
        self.assertEqual(0, code)
        self.assertIn("profile: own (given on the command line)", out)
        workflow = (repo / ".github" / "workflows" / "harness-rules.yml").read_text()
        self.assertIn("Profile: own", workflow)
        self.assertIn("pull_request:", workflow)
        self.assertNotRegex(workflow, r"(?m)^\s+pull_request_target:")
        self.assertTrue((repo / ".harness" / "ci" / "human" / "scripts" / "_lang.py").exists())
        rules = (repo / ".harness" / "ci" / "ci-enforcement" / "rules.yaml").read_text()
        self.assertNotIn('enforcement: "advisory"\n    runs: "ci"\n    layer: "merge"\n  - id: "prose.en', rules)
        check = subprocess.run([sys.executable, "-B", str(repo / ".harness" / "ci" / "ci-enforcement" / "check.py"),
                                "rules"], capture_output=True, text=True)
        self.assertEqual(0, check.returncode, check.stdout + check.stderr)
        self.assertEqual("", subprocess.run(["git", "log", "-1"], cwd=repo, capture_output=True, text=True).stdout)
        self.assertIn("everything is current", self.run_install(repo, "--profile", "own")[1])

    def test_external_profile_makes_style_advisory_only(self):
        repo = self.repo("https://github.com/team/app.git")
        (repo / ".harness.toml").write_text('ci_profile = "external"\n')
        code, out = self.run_install(repo)
        self.assertIn("profile: external (ci_profile in .harness.toml)", out)
        sys.path.insert(0, str(repo / ".harness" / "ci" / "ci-enforcement"))
        import check
        try:
            rules = {r["id"]: r["enforcement"] for r in
                     check.load_registry(repo / ".harness" / "ci" / "ci-enforcement" / "rules.yaml")}
        finally:
            sys.path.pop(0)
        for rid in ("prose.em-dash", "prose.en-dash-separator", "prose.banned-opener", "prose.banned-phrase"):
            self.assertEqual("advisory", rules[rid])
        for rid in ("commits.ai-attribution", "pr.ai-attribution", "secrets.pattern", "unicode.invisible"):
            self.assertEqual("gate", rules[rid])

    def test_gitlab_creates_include_or_leaves_existing_ci_alone(self):
        repo = self.repo("git@gitlab.com:me/app.git")
        self.run_install(repo, "--profile", "own")
        self.assertIn("local: .gitlab/harness-rules.yml", (repo / ".gitlab-ci.yml").read_text())
        self.assertIn("merge_request_event", (repo / ".gitlab" / "harness-rules.yml").read_text())
        (repo / ".gitlab-ci.yml").write_text("test:\n  script: [make]\n")
        out = self.run_install(repo, "--profile", "own")[1]
        self.assertIn("left untouched", out)
        self.assertEqual("test:\n  script: [make]\n", (repo / ".gitlab-ci.yml").read_text())

    def test_forgejo_gets_a_workflow_with_the_gate_job(self):
        repo = self.repo("git@git.example.org:me/app.git")
        code, out = self.run_install(repo, "--profile", "own", "--host-kind", "forgejo", "--runner-label", "ubuntu-latest")
        self.assertEqual(0, code, out)
        workflow = (repo / ".forgejo" / "workflows" / "harness-rules.yml").read_text()
        self.assertIn("ci-enforcement-gate:", workflow)
        self.assertIn("runs-on: ubuntu-latest", workflow)
        self.assertIn("Profile: own.", workflow)
        self.assertNotIn("{runs_on}", workflow)
        self.assertNotIn("uses:", workflow.replace("# ", "").replace("`uses:` step", ""))
        self.assertFalse((repo / ".github").exists())

    def test_other_host_gets_local_hooks_and_respects_foreign_hooks(self):
        repo = self.repo("git@bitbucket.org:me/app.git")
        (repo / ".git" / "hooks").mkdir(exist_ok=True)
        (repo / ".git" / "hooks" / "commit-msg").write_text("#!/bin/sh\nmine\n")
        code, out = self.run_install(repo, "--profile", "own")
        self.assertIn("no supported CI; local git hooks only", out)
        self.assertIn("commit-msg hook exists and is not ours", out)
        self.assertTrue(os.access(repo / ".git" / "hooks" / "pre-commit", os.X_OK))
        self.assertEqual("#!/bin/sh\nmine\n", (repo / ".git" / "hooks" / "commit-msg").read_text())
        self.assertFalse((repo / ".github").exists())

    def test_installed_git_hooks_refuse_bad_wording(self):
        repo = self.repo("git@bitbucket.org:me/app.git")
        code, out = self.run_install(repo, "--profile", "own")
        self.assertEqual(0, code, out)

        def git(*args):
            return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=self.env)

        git("config", "user.email", "t@example.com")
        git("config", "user.name", "T")
        (repo / "a.md").write_text("On Monday, the job runs.\n")
        git("add", "a.md")
        ok = git("commit", "-q", "-m", "feat: add the file")
        self.assertEqual(0, ok.returncode, ok.stdout + ok.stderr)
        bad_message = git("commit", "--allow-empty", "-q", "-m", "Let's go now")
        self.assertNotEqual(0, bad_message.returncode)
        self.assertIn("banned opener", bad_message.stdout + bad_message.stderr)
        (repo / "a.md").write_text("On Monday, the job runs.\nThe job runs every week.\n")
        git("add", "a.md")
        bad_file = git("commit", "-q", "-m", "fix: tidy the file")
        self.assertNotEqual(0, bad_file.returncode)
        self.assertIn("prose.quantifier", bad_file.stdout + bad_file.stderr)

    def test_dry_run_writes_nothing(self):
        repo = self.repo("git@github.com:me/app.git")
        out = self.run_install(repo, "--profile", "own", "--dry-run")[1]
        self.assertIn("would write", out)
        self.assertFalse((repo / ".harness").exists())


class RenderTests(unittest.TestCase):
    def test_every_tool_renders_with_marker(self):
        agents = render.load_agents()
        self.assertEqual(20, len(agents))
        with tempfile.TemporaryDirectory() as tmp:
            for tool, profiles in render.TOOL_PROFILES.items():
                for name in profiles:
                    files = render.render_tool(tool, name, Path(tmp) / tool / name, agents)
                    self.assertEqual(20, len(files))
                    for path in files:
                        self.assertIn(h.MARKER, path.read_text())

    def test_claude_fields(self):
        agent = next(a for a in render.load_agents() if a["name"] == "ingest")
        _, text = render.render_claude(agent, h.load_profile("claude-max"))
        self.assertIn('model: "sonnet"', text)
        self.assertIn('disallowedTools: "Write, Edit, NotebookEdit"', text)
        self.assertIn("omitClaudeMd: true", text)
        crit = next(a for a in render.load_agents() if a["name"] == "critical-architect")
        self.assertIn('model: "fable"', render.render_claude(crit, h.load_profile("claude-max"))[1])
        self.assertIn('model: "opus"', render.render_claude(crit, h.load_profile("claude-pro"))[1])
        refactor = next(a for a in render.load_agents() if a["name"] == "refactor")
        self.assertIn('isolation: "worktree"', render.render_claude(refactor, h.load_profile("claude-max"))[1])

    def test_codex_effort_clamp_and_toml(self):
        import tomllib
        agent = next(a for a in render.load_agents() if a["name"] == "reviewer")
        profile = {"tiers": {"worker": "m1"}, "efforts": {"m1": ["low", "medium", "xhigh"]}}
        _, text = render.render_codex(agent, profile)
        data = tomllib.loads(text)
        self.assertEqual("xhigh", data["model_reasoning_effort"])  # high unsupported, next one up
        self.assertEqual("m1", data["model"])
        self.assertIn("read-only", data["developer_instructions"])

    def test_no_low_effort_and_no_overlap(self):
        agents = render.load_agents()
        self.assertFalse(any(a["effort"] == "low" for a in agents))
        self.assertEqual([], render.description_overlap(agents))

    def test_summary_limit_matches_the_word_limit_in_the_body(self):
        agent = render.load_agents()[0]
        self.assertEqual([], render.validate_agent(agent))
        wrong = dict(agent, summary_limit=agent["summary_limit"] + 1)
        self.assertIn("summary_limit must equal the 'within N words' limit in the body", render.validate_agent(wrong))
        no_limit_text = dict(agent, body=agent["body"].replace("within", "inside"))
        self.assertIn("summary_limit must equal the 'within N words' limit in the body", render.validate_agent(no_limit_text))


class InstallerTests(TempHome):
    def test_claude_install_and_uninstall_round_trip(self):
        claude = self.home / ".claude"
        (claude / "rules").mkdir(parents=True)
        legacy = claude / "rules" / "instructions.instructions.md"
        legacy.write_text("legacy rules\n")
        original = {"env": {"KEEP": "1"}, "statusLine": {"type": "command", "command": "my-status.sh"},
                    "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}]}}
        (claude / "settings.json").write_text(json.dumps(original))
        (claude / "CLAUDE.md").write_text("<!-- prompt-orchestrator:start -->\n@AGENTS.md\n<!-- prompt-orchestrator:end -->\n")
        (claude / "agents").mkdir()
        (claude / "agents" / "reviewer.md").write_text("my own reviewer\n")
        ih.LEGACY_KIRO = legacy
        notes = ih.install_tool("claude", ih.main.__globals__["argparse"].Namespace(
            profile="claude-max", no_subagent_model=False, no_statusline=False, no_hooks=False,
            no_legacy_move=False, discover=False, force_cursor_agents=False))
        settings = json.loads((claude / "settings.json").read_text())
        self.assertEqual("sonnet", settings["env"]["CLAUDE_CODE_SUBAGENT_MODEL"])
        self.assertIn("statusline.py", settings["statusLine"]["command"])
        self.assertEqual("my-status.sh", h.user_config()["statusline_wrap"])
        self.assertIn("SessionStart", settings["hooks"])
        self.assertEqual(4, len(settings["hooks"]["PreToolUse"]))  # the user's own, fable, governance, ledger read
        self.assertIn("@HARNESS.md", (claude / "CLAUDE.md").read_text())
        self.assertEqual("my own reviewer\n", (claude / "agents" / "reviewer.md").read_text())
        self.assertTrue(any("skipped" in n and "reviewer.md" in n for n in notes))
        self.assertTrue((claude / "agents" / "ingest.md").exists())
        self.assertTrue((claude / "workflows" / "pr-sweep.js").exists())
        self.assertFalse(legacy.exists())
        self.assertEqual("claude-max", h.user_config()["profiles"]["claude"])
        self.assertTrue((ih.data_home() / "scripts" / "mode_hook.py").exists())
        self.assertEqual(7, len(settings["hooks"]["Stop"]))  # verify, audit, orders (2), ledger, record, sprint wake

        ih.uninstall_tool("claude")
        self.assertEqual(original, json.loads((claude / "settings.json").read_text()))
        self.assertNotIn("HARNESS", (claude / "CLAUDE.md").read_text())
        self.assertFalse((claude / "agents" / "ingest.md").exists())
        self.assertTrue((claude / "agents" / "reviewer.md").exists())
        self.assertEqual("legacy rules\n", legacy.read_text())
        left = sorted(p.relative_to(ih.data_home()).as_posix() for p in ih.data_home().rglob("*") if p.is_file())
        self.assertEqual(sorted(f"scripts/{name}" for name in ih.ENTRY_POINTS), left)  # no-op hook stubs only

    def test_codex_install(self):
        codex = self.home / ".codex"
        codex.mkdir()
        (codex / "AGENTS.md").write_text("# core\n")
        ih.install_tool("codex", ih.main.__globals__["argparse"].Namespace(
            profile=None, no_subagent_model=False, no_statusline=False, no_hooks=False,
            no_legacy_move=True, discover=False, force_cursor_agents=False))
        self.assertTrue((codex / "agents" / "reviewer.toml").exists())
        self.assertIn("Harness Overlay", (codex / "AGENTS.md").read_text())
        self.assertIn("Stop", json.loads((codex / "hooks.json").read_text())["hooks"])
        ih.uninstall_tool("codex")
        self.assertEqual("# core\n", (codex / "AGENTS.md").read_text())
        self.assertFalse((codex / "agents" / "reviewer.toml").exists())

    def test_ctl_usage_parse(self):
        usage = {"plan": {"plan": "Max", "windows": [
            {"label": "5-hour limit", "percentUsed": 4, "resetsAt": "2026-10-30T04:00:00.088Z"},
            {"label": "Weekly · all models", "percentUsed": 11, "resetsAt": "2026-11-02T13:00:00.088Z"},
            {"label": "Weekly · Fable", "percentUsed": 0, "resetsAt": "2026-11-02T13:00:00.000Z"}]}}
        plan, windows, fable = harnessctl.parse_usage(usage)
        self.assertEqual("Max", plan)
        self.assertEqual(4, windows["five_hour"]["used"])
        self.assertEqual(11, windows["seven_day"]["used"])
        self.assertEqual(0, fable["used"])

    @unittest.skipUnless(shutil.which("bash"), "bash not installed")
    def test_installer_flags(self):
        """The generated installer passes the harness flags to install_harness.py."""
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.home), "TMPDIR": str(self.home)}
        run = subprocess.run(["bash", str(ROOT / "install" / "install.sh"), "--harness-only", "--tools", "claude,codex",
                              "--no-hooks", "--profile-claude", "claude-max", "--dry-run"],
                             capture_output=True, text=True, env=env)
        self.assertEqual(0, run.returncode, run.stderr)
        lines = [line for line in run.stdout.splitlines() if "install_harness.py install" in line]
        self.assertEqual(2, len(lines), run.stdout)
        self.assertIn("--tool claude --profile claude-max --no-hooks", lines[0])
        self.assertIn("--tool codex --no-hooks", lines[1])
        self.assertNotIn("=== core", run.stdout)
        bad = subprocess.run(["bash", str(ROOT / "install" / "install.sh"), "--tools", "nope", "--yes"],
                             capture_output=True, text=True, env=env)
        self.assertNotEqual(0, bad.returncode)

if __name__ == "__main__":
    unittest.main()
