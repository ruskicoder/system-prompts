"""Tests for the coverage layers: Bash messages, Bash writes, replies, UI strings, markers, merge gate.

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
import check  # noqa: E402
import guard  # noqa: E402
import merge_gate  # noqa: E402
import ui_strings  # noqa: E402

EM = "—"


def ids(line: str) -> set[str]:
    return {checker for checker, _ in addendum_a.scan_line(line)}


class ShapeTests(unittest.TestCase):
    def test_aphorisms(self):
        for line in ("A ledger that doubles as a TODO list is neither.",
                     "A predicate that can match other text is a predicate that lies.",
                     "Speed is the new currency."):
            self.assertIn("prose.aphorism", ids(line), line)
        self.assertNotIn("prose.aphorism", ids("The tool is neither fast nor small, according to the log."))

    def test_cross_sentence_antithesis(self):
        for line in ("It's not a bug. It's a feature.", "This is not just a rename, it changes the API."):
            self.assertIn("prose.x-not-y", ids(line), line)

    def test_precision_needs_evidence(self):
        self.assertIn("prose.precision", ids("The job cut the time by 40 percent."))
        self.assertIn("prose.precision", ids("The artifact hash is a1bb75c5d0."))
        self.assertNotIn("prose.precision", ids("The job cut the time by 40 percent (measured with `time`)."))
        self.assertNotIn("prose.precision", ids("The job cut the time by 40 percent (unverified)."))


class UiStringTests(unittest.TestCase):
    def test_json_locale_strings_are_extracted_and_scanned(self):
        text = json.dumps({"save": "Save", "hint": f"Press save {EM} the draft is kept for every user."}, indent=2)
        self.assertEqual([s for _, s in ui_strings.extract("src/locales/en.json", text)],
                         [f"Press save {EM} the draft is kept for every user."])
        found = {f.checker for f in check.string_findings("src/locales/en.json", text)}
        self.assertTrue({"prose.em-dash", "prose.quantifier"} <= found, found)

    def test_template_text_and_attributes(self):
        html = '<button aria-label="Close the dialog, it saves nothing">Close</button>\n<p>Open the file and read it.</p>\n'
        found = check.string_findings("ui/index.html", html)
        self.assertEqual({f.checker for f in found}, {"prose.back-reference"})

    def test_waiver_comment_on_the_source_line_lifts_the_quantifier_in_templates(self):
        html = ("<td>Key storage never leaves the device <!-- prose-allow --></td>\n"
                "<td>Key storage never leaves the device</td>\n")
        found = [(f.checker, f.line) for f in check.string_findings("ui/mock.html", html)]
        self.assertEqual(found, [("prose.quantifier", 2)])

    def test_non_ui_json_and_class_lists_are_skipped(self):
        self.assertEqual(check.string_findings("package.json", json.dumps({"d": f"Build {EM} the tool for every user."})), [])
        self.assertFalse(ui_strings.looks_like_copy("flex items-center gap-2"))

    def test_added_findings_cover_ui_strings(self):
        text = json.dumps({"hint": f"Press save {EM} the draft stays."})
        self.assertEqual([f.checker for f in check.added_findings("locales/en.json", "{}", text)], ["prose.em-dash"])


class MarkerTests(unittest.TestCase):
    def test_added_exemption_marker_is_a_finding_old_one_is_not(self):
        marked = "<!-- Generated from skills/x.md. Edit the source file. -->\nBody text.\n"
        plain = "Body text.\n"
        added = check.added_findings("docs/a.md", plain, marked)
        self.assertEqual([f.checker for f in added], ["prose.exemption-marker"])
        self.assertEqual(check.added_findings("docs/a.md", marked, marked + "More body text.\n"), [])
        self.assertEqual(check.added_findings("docs/a.md", plain, marked, markers=False), [])


class MessageTests(unittest.TestCase):
    def texts(self, command: str) -> list[str]:
        return guard.message_texts(command, "/tmp")

    def test_git_commit_forms(self):
        self.assertEqual(self.texts('git commit -m "fix: one" -m "second body"'), ["fix: one", "second body"])
        self.assertEqual(self.texts('git commit -am "fix: all"'), ["fix: all"])
        self.assertEqual(self.texts("git -C repo commit --message='fix: eq'"), ["fix: eq"])
        self.assertEqual(self.texts("git status"), [])

    def test_heredoc_bodies(self):
        command = 'git commit -m "$(cat <<\'EOF\'\nfix: a thing\n\nBody line.\nEOF\n)"'
        self.assertEqual(self.texts(command), ["fix: a thing\n\nBody line."])

    def test_forge_commands(self):
        self.assertEqual(self.texts('gh pr create --title "T one" --body "B one"'), ["T one", "B one"])
        self.assertEqual(self.texts('fj pr create --title "T two" --body "B two"'), ["T two", "B two"])
        self.assertEqual(self.texts('tea pr create --title "T3" --description "D3"'), ["T3", "D3"])
        self.assertEqual(self.texts("gh pr list --search x"), [])

    def test_fj_title_is_positional_and_merge_uses_flags(self):
        self.assertEqual(self.texts('fj pr create "Add the guard" --body "Body here" --base main'),
                         ["Add the guard", "Body here"])
        self.assertEqual(self.texts('fj pr create --base main "Title two" --body-file /nonexistent'), ["Title two"])
        self.assertEqual(self.texts('fj pr merge 5 --title "Merge title" --message "Merge body"'),
                         ["Merge title", "Merge body"])

    def test_body_file_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "b.md").write_text("Body from file.\n", encoding="utf-8")
            self.assertEqual(guard.message_texts("gh pr edit 3 --body-file b.md", tmp), ["Body from file.\n"])


BLOCK_HOME = tempfile.TemporaryDirectory()
Path(BLOCK_HOME.name, "config").mkdir()
Path(BLOCK_HOME.name, "config", "harness.toml").write_text('[prose]\nguard = "block"\n', encoding="utf-8")
BLOCK_ENV = {"PO_HARNESS_HOME": BLOCK_HOME.name}


def call(payload: dict, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", str(SKILL / "guard.py")], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=60, env={**os.environ, **BLOCK_ENV, **(env or {})})


class BashGateTests(unittest.TestCase):
    def test_commit_with_a_bad_message_is_refused(self):
        out = call({"tool_name": "Bash", "tool_input": {"command": f'git commit -m "fix {EM} the thing"'}, "cwd": "/tmp"})
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertIn("guard.prose-message", out.stderr)
        self.assertIn("prose.em-dash", out.stderr)

    def test_clean_pr_text_passes(self):
        cmd = 'gh pr create --title "feat: add the guard" --body "On Monday, the guard blocks bad edits."'
        self.assertEqual(call({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": "/tmp"}).returncode, 0)

    def test_bad_pr_body_is_refused(self):
        cmd = "gh pr create --title \"feat: add the guard\" --body \"Let's merge this soon.\""
        out = call({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": "/tmp"})
        self.assertEqual(out.returncode, 2, out.stderr)

    def test_bash_write_is_caught_after_the_command(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as state:
            env = {"PROSE_GUARD_STATE": state}
            for argv in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "T"]):
                subprocess.run(["git", "-C", tmp, *argv], check=True, capture_output=True)
            Path(tmp, "old.md").write_text("Old line stays.\n", encoding="utf-8")
            subprocess.run(["git", "-C", tmp, "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", tmp, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "init"],
                           check=True, capture_output=True)
            command = f"printf 'The rule is loaded {EM} verify.\\n' >> {tmp}/old.md"
            pre = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command},
                   "cwd": tmp, "tool_use_id": "t1", "session_id": "s"}
            self.assertEqual(call(pre, env).returncode, 0)
            subprocess.run(command, shell=True, check=True)
            post = {**pre, "hook_event_name": "PostToolUse", "tool_response": {}}
            out = call(post, env)
            self.assertEqual(out.returncode, 2, out.stderr)
            self.assertIn("guard.prose-bash-write", out.stderr)
            self.assertIn("old.md", out.stderr)
            self.assertNotIn("Old line", out.stderr)

    def test_cd_target_and_absolute_paths_find_the_repository(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as state:
            subprocess.run(["git", "-C", tmp, "init", "-q"], check=True, capture_output=True)
            env = {"PROSE_GUARD_STATE": state}
            command = f"cd {tmp} && printf 'The rule is loaded {EM} verify.\\n' > note.md"
            pre = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command},
                   "cwd": "/", "tool_use_id": "t2", "session_id": "s"}
            self.assertEqual(call(pre, env).returncode, 0)
            Path(tmp, "note.md").write_text(f"The rule is loaded {EM} verify.\n", encoding="utf-8")
            out = call({**pre, "hook_event_name": "PostToolUse", "tool_response": {}}, env)
            self.assertEqual(out.returncode, 2, out.stderr)
            self.assertIn("note.md", out.stderr)

    def test_git_history_commands_are_not_watched(self):
        self.assertFalse(guard.watches("git merge origin/master"))
        self.assertFalse(guard.watches("ls -la"))
        self.assertTrue(guard.watches("printf x > a.md"))
        self.assertTrue(guard.watches("python3 build.py"))


class DisplayHookTests(unittest.TestCase):
    BAD = f"The rule is loaded {EM} verify that the rule drops traffic on `port 22` and `port 443` for every host."
    GOOD = "The rule is loaded. Verify that the rule drops traffic on `port 22` and `port 443` for the web hosts."

    def run_hook(self, text: str, rewrite: str | None, env_extra: dict | None = None):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp, "claude")
            out = Path(tmp, "out.txt")
            out.write_text(rewrite or "", encoding="utf-8")
            fake.write_text(f'#!/bin/sh\ncat "{out}"\n', encoding="utf-8")
            fake.chmod(0o755)
            env = {"PROSE_REWRITE_CLAUDE": str(fake), "PROSE_GUARD_STATE": str(Path(tmp, "state"))}
            env.update(env_extra or {})
            payload = {"hook_event_name": "MessageDisplay", "delta": text, "final": True, "index": 0}
            result = call(payload, env)
            log = Path(tmp, "state", "display.log")
            return result, (log.read_text(encoding="utf-8") if log.exists() else "")

    def test_clean_text_passes_untouched_and_calls_no_model(self):
        result, log = self.run_hook("On Monday, the job checks the results and posts the summary to the team.", "ignored")
        self.assertEqual((result.returncode, result.stdout, log), (0, "", ""))

    def test_valid_rewrite_replaces_the_shown_text(self):
        result, log = self.run_hook(self.BAD, self.GOOD)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"displayContent": self.GOOD})
        self.assertIn('"outcome": "rewritten"', log)

    def test_rewrite_that_drops_a_protected_token_is_rejected(self):
        dropped = "The rule is loaded. Verify that the rule drops traffic on `port 22` for the web hosts."
        result, log = self.run_hook(self.BAD, dropped)
        self.assertEqual(result.stdout, "")
        self.assertIn("protected token lost", log)

    def test_rewrite_that_keeps_a_finding_falls_back_to_the_original(self):
        result, log = self.run_hook(self.BAD, self.BAD.replace(EM, ","))
        self.assertEqual(result.stdout, "")
        self.assertIn("finding(s) left", log)

    def test_nested_call_and_short_text_skip_the_hook(self):
        self.assertEqual(self.run_hook(self.BAD, self.GOOD, {"CLAUDE_PROSE_REWRITE": "1"})[0].stdout, "")
        self.assertEqual(self.run_hook(f"Done {EM} ok", self.GOOD)[0].stdout, "")

    def test_missing_model_shows_the_original(self):
        result, _ = self.run_hook(self.BAD, None, {"PROSE_REWRITE_CLAUDE": "/nonexistent/claude"})
        self.assertEqual((result.returncode, result.stdout), (0, ""))


class BlockTests(unittest.TestCase):
    def test_split_blocks_keeps_a_fence_whole(self):
        import rewrite

        text = "First block.\n\n```\ncode\n\nmore code\n```\n\nLast block."
        spans = rewrite.split_blocks(text)
        lines = text.split("\n")
        self.assertEqual(["\n".join(lines[a:b]) for a, b in spans],
                         ["First block.", "```\ncode\n\nmore code\n```", "Last block."])

    def test_only_flagged_blocks_are_rewritten(self):
        import rewrite

        calls = []

        def fake(prompt, timeout):
            calls.append(prompt)
            return "The rule is loaded. Verify that the rule drops traffic."

        original = rewrite.call_model
        rewrite.call_model = fake
        try:
            text = f"On Monday, the job runs and posts the summary.\n\nThe rule is loaded {EM} verify that it drops traffic.\n\n```\nx {EM} y\n```"
            findings = lambda t: [(f.line, f.checker, f.message) for f in check.prose_findings("r.md", t)  # noqa: E731
                                  if f.checker in check.EDIT_GATES]
            shown, outcome = rewrite.rewrite_blocks(text, findings)
        finally:
            rewrite.call_model = original
        self.assertEqual(outcome, "rewritten")
        self.assertEqual(len(calls), 1)
        self.assertEqual(shown, text.replace(f"The rule is loaded {EM} verify that it drops traffic.",
                                             "The rule is loaded. Verify that the rule drops traffic."))


class PreservationTests(unittest.TestCase):
    def test_word_drift_and_structure_checks(self):
        import rewrite

        original = "The service restarted and the health check passed on the staging host after the deploy finished."
        self.assertTrue(rewrite.preserved(original, original.replace("passed", "succeeded"))[0])
        invented = original + " The database migration also completed without errors on the production cluster."
        self.assertFalse(rewrite.preserved(original, invented)[0])
        self.assertFalse(rewrite.preserved("Run `make test` now.", "Run `make check` now.")[0])
        self.assertFalse(rewrite.preserved("Open https://a.example/x now.", "Open the site now.")[0])
        self.assertFalse(rewrite.preserved("```\nx\n```\nText here.", "Text here.")[0])

    def test_repeated_noun_adds_no_drift(self):
        import rewrite

        original = "The hook failed and the hook should rewrite text. It showed the sentence."
        fixed = "The hook failed and the hook should rewrite text. The hook showed the sentence."
        self.assertTrue(rewrite.preserved(original, fixed)[0])


class ColonQuantifierAndLongLineTests(unittest.TestCase):
    def test_colon_starts_a_list_only_at_the_line_end(self):
        flagged = lambda t: [c for c, _ in addendum_a.scan_line(t, t)]  # noqa: E731
        self.assertEqual([], flagged("The items apply:"))
        self.assertEqual([], flagged("At 10:30 the job runs."))
        self.assertIn("prose.inline-list-colon", flagged("Rule: the worker stops."))
        self.assertEqual([], flagged("fix(ci-enforcement): accept more rewrites"))

    def test_a_number_after_every_is_a_frequency(self):
        flagged = lambda t: [c for c, _ in addendum_a.scan_line(t, t)]  # noqa: E731
        self.assertNotIn("prose.quantifier", flagged("The job runs every 10 seconds."))
        self.assertNotIn("prose.quantifier", flagged("The job runs every two hours."))
        self.assertIn("prose.quantifier", flagged("The job runs every result."))

    def test_long_lines_scan_in_bounded_time(self):
        import time

        for line in ("<div class=x " * 60000, "[a](b " * 80000, "alpha beta " * 100000):
            started = time.time()
            check.scan_any("long.md", line)
            self.assertLess(time.time() - started, 15)


class OpeningArticleTests(unittest.TestCase):
    def test_sentence_openers_a_and_an_are_flagged(self):
        flagged = lambda t: [c for c, _ in addendum_a.scan_line(t, t)]  # noqa: E731
        self.assertIn("prose.opening-article", flagged("A watchdog stalks the search."))
        self.assertIn("prose.opening-article", flagged("On Monday. An error ends the run."))
        self.assertEqual([], flagged("The watchdog watches the search service."))
        self.assertEqual([], flagged("A and B differ in size."))
        self.assertIn("prose.opening-article", check.EDIT_GATES)


class TomlAndRustStringTests(unittest.TestCase):
    def test_toml_values_under_a_messages_folder_are_scanned(self):
        text = 'title = "Open the file"\n[err]\nbad = "The file is missing, so retry."\nid = "abc"\n'
        self.assertEqual([(1, "Open the file"), (3, "The file is missing, so retry.")],
                         ui_strings.extract("messages/en.toml", text))
        self.assertFalse(ui_strings.applies("Cargo.toml"))

    def test_rust_literals_read_placeholders_and_raw_strings(self):
        text = ('// A comment line that is skipped here.\n'
                'let a = "Could not open {path}, so retry.";\n'
                'let b = r#"Raw string with quotes inside"#;\n'
                'let c = "ok";\n')
        self.assertEqual([(2, "Could not open X, so retry."), (3, "Raw string with quotes inside")],
                         ui_strings.extract("src/messages.rs", text))
        self.assertTrue(ui_strings.applies("src/messages.rs"))
        self.assertFalse(ui_strings.applies("src/main.rs"))

    def test_a_bad_rust_string_blocks_as_an_added_finding(self):
        after = 'let a = "The job runs \u2014 verify the result.";\n'.replace("\\u2014", EM)
        found = check.added_findings("src/messages.rs", "", after)
        self.assertEqual(["prose.em-dash"], [f.checker for f in found])

    def test_ui_paths_from_the_harness_config_add_folders(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".harness.toml").write_text('ui_paths = ["crates/app/text/"]\n')
            old = os.getcwd()
            os.chdir(tmp)
            ui_strings.configured_paths.cache_clear()
            try:
                self.assertTrue(ui_strings.applies("crates/app/text/errors.rs"))
                self.assertFalse(ui_strings.applies("crates/app/src/lib.rs"))
            finally:
                os.chdir(old)
                ui_strings.configured_paths.cache_clear()


class MergeGateTests(unittest.TestCase):
    DIFF = (f"diff --git a/docs/a.md b/docs/a.md\n--- a/docs/a.md\n+++ b/docs/a.md\n@@ -1,2 +1,3 @@\n"
            f" Old line {EM} stays.\n+On Monday, the job runs.\n+The rule is loaded {EM} verify.\n")

    def test_parse_diff_keeps_line_numbers(self):
        self.assertEqual(merge_gate.parse_diff(self.DIFF), {"docs/a.md": [(2, "On Monday, the job runs."),
                                                                          (3, f"The rule is loaded {EM} verify.")]})

    def test_added_lines_only_decide_the_verdict(self):
        found = merge_gate.diff_findings(self.DIFF)
        self.assertEqual([(n, f.line, f.checker) for n, f in found], [("docs/a.md", 3, "prose.em-dash")])

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            diff, title, body = Path(tmp, "d"), Path(tmp, "t"), Path(tmp, "b")
            diff.write_text(self.DIFF, encoding="utf-8")
            title.write_text("feat: add the guard\n", encoding="utf-8")
            body.write_text("On Monday, the guard blocks bad edits.\n", encoding="utf-8")
            run = lambda *a: subprocess.run([sys.executable, "-B", str(SKILL / "merge_gate.py"), *a],  # noqa: E731
                                            capture_output=True, text=True)
            self.assertEqual(run("--title-file", str(title), "--body-file", str(body)).returncode, 0)
            self.assertEqual(run("--diff-file", str(diff)).returncode, 1)
            body.write_text("Let's merge it.\n", encoding="utf-8")
            self.assertEqual(run("--body-file", str(body)).returncode, 1)


class CheckerCommandTests(unittest.TestCase):
    def run_check(self, *argv: str, stdin: str = "") -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", str(SKILL / "check.py"), *argv], input=stdin,
                              capture_output=True, text=True)

    def test_text_gates_with_the_message_rule(self):
        out = self.run_check("text", "-", stdin=f"fix: the rule {EM} loaded\n")
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertIn("GATE prose.em-dash", out.stdout)

    def test_text_reads_a_pull_request_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            event = Path(tmp, "e.json")
            event.write_text(json.dumps({"pull_request": {"title": "feat: add it", "body": "Let's go."}}), encoding="utf-8")
            out = self.run_check("text", "--event", str(event))
            self.assertEqual(out.returncode, 1, out.stdout)
            self.assertIn("pull-request-body", out.stdout)

    def test_added_only_gates_new_lines_not_old_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = lambda *a: subprocess.run(["git", "-C", tmp, *a], check=True, capture_output=True, text=True)  # noqa: E731
            run("init", "-q"), run("config", "user.email", "t@example.com"), run("config", "user.name", "T")
            Path(tmp, "a.md").write_text("The build runs every day.\n", encoding="utf-8")
            run("add", "."), run("-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "base")
            base = run("rev-parse", "HEAD").stdout.strip()
            Path(tmp, "a.md").write_text("The build runs every day.\nOn Monday, the job runs.\n", encoding="utf-8")
            run("add", "."), run("-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "clean add")
            ok = self.run_check("prose", "--added-only", "--repo", tmp, "--base", base, "--head", "HEAD")
            self.assertEqual(ok.returncode, 0, ok.stdout)
            Path(tmp, "a.md").write_text("The build runs every day.\nOn Monday, the job runs.\nThe job runs every week.\n",
                                         encoding="utf-8")
            run("add", "."), run("-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "bad add")
            bad = self.run_check("prose", "--added-only", "--repo", tmp, "--base", base, "--head", "HEAD")
            self.assertEqual(bad.returncode, 1, bad.stdout)
            self.assertIn("GATE prose.quantifier a.md:3", bad.stdout)

    def test_sweep_lists_files_with_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = lambda *a: subprocess.run(["git", "-C", tmp, *a], check=True, capture_output=True, text=True)  # noqa: E731
            run("init", "-q")
            Path(tmp, "a.md").write_text(f"The rule {EM} loaded.\nThe job runs every day.\n", encoding="utf-8")
            Path(tmp, "b.md").write_text("On Monday, the job runs.\n", encoding="utf-8")
            run("add", ".")
            out = self.run_check("sweep", "--repo", tmp)
            self.assertEqual(out.returncode, 0, out.stdout)
            self.assertIn("2 edit-gate finding(s) in 1 of 2", out.stdout)
            self.assertIn("a.md", out.stdout)

    def test_protection_audit_reads_through_gh(self):
        with tempfile.TemporaryDirectory() as tmp:
            gh = Path(tmp, "gh")
            gh.write_text("#!/bin/sh\necho '{\"required_status_checks\":{\"contexts\":[\"quality\"]},"
                          "\"enforce_admins\":{\"enabled\":false}}'\n", encoding="utf-8")
            gh.chmod(0o755)
            out = subprocess.run([sys.executable, "-B", str(SKILL / "check.py"), "protection", "o/r"], capture_output=True,
                                 text=True, env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}"})
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertIn("ADVISORY repo.protection", out.stdout)
            self.assertIn("ci-enforcement-gate", out.stdout)
            self.assertIn("enforce_admins is off", out.stdout)



class ProseSkipTests(unittest.TestCase):
    HTML = "<td>Key storage never leaves it, Not working: x</td>\n"

    def run_with_skip(self, path: str, globs: str) -> set[str]:
        with tempfile.TemporaryDirectory() as tmp:
            skip = Path(tmp) / "prose-skip.txt"
            skip.write_text(globs, encoding="utf-8")
            old = os.environ.get(check.PROSE_SKIP_ENV)
            os.environ[check.PROSE_SKIP_ENV] = str(skip)
            try:
                return {f.checker for f in check.added_findings(path, "", self.HTML)}
            finally:
                if old is None:
                    os.environ.pop(check.PROSE_SKIP_ENV, None)
                else:
                    os.environ[check.PROSE_SKIP_ENV] = old

    def test_listed_path_skips_the_shapes_and_keeps_the_hard_rules(self):
        html = self.HTML.replace("Not working", "Not working \u2014 x")
        with tempfile.TemporaryDirectory() as tmp:
            skip = Path(tmp) / "prose-skip.txt"
            skip.write_text("# generated\nspecs/platform/*/mockups/*.html\n", encoding="utf-8")
            os.environ[check.PROSE_SKIP_ENV] = str(skip)
            try:
                found = {f.checker for f in check.added_findings("specs/platform/v1/mockups/a.html", "", html)}
                other = {f.checker for f in check.added_findings("docs/a.html", "", html)}
            finally:
                os.environ.pop(check.PROSE_SKIP_ENV, None)
        self.assertEqual(found, {"prose.em-dash"})
        self.assertTrue({"prose.em-dash", "prose.quantifier", "prose.inline-list-colon"} <= other, other)

    def test_no_skip_file_changes_nothing(self):
        self.assertTrue({"prose.quantifier"} <= self.run_with_skip("specs/platform/v1/mockups/a.html", "# none\n"))

if __name__ == "__main__":
    unittest.main()
