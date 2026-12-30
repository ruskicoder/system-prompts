#!/usr/bin/env python3
"""Claude Code PreToolUse guard for the gates an admin identity could otherwise skip.

Reads the hook JSON on stdin and checks Bash commands. Exit 2 blocks the call and tells the agent
why; exit 0 lets it run. Refuses:

    guard.admin-merge           gh pr merge --admin
    guard.no-verify             git ... --no-verify, git commit -n, git -c core.hooksPath=...
    guard.force-push-protected  a force push to, or deletion of, a protected branch
    guard.protection-change     gh api (or curl to api.github.com) writing branch protection or rulesets

It also keeps wording clean (prose-and-wording): guard.prose-edit refuses a Write, Edit or MultiEdit that adds
breaking text; guard.prose-message scans commit, tag and PR text in Bash commands; guard.prose-bash-write
reports findings a Bash command leaves in files (PostToolUse); guard.prose-display rewrites the shown text of a reply (MessageDisplay).
For edits, the guard rebuilds the file as the edit would leave it and
compares the findings with the file as it is now, so only new violations block; lines that were
already wrong stay untouched. Prose files get every rule in check.EDIT_GATES; code files get the
dash and opener rules on comment lines.

Protected branches: main, master, release/* and any glob in CI_GUARD_PROTECTED (comma separated).
Compound commands (&&, ||, ;, |) and `bash -c "..."` are split and each part is checked.
Standard library only. Model: skills/no-ai-trailer/scripts/guard.py.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GUARDS = {
    "guard.admin-merge": "gh pr merge --admin bypasses branch protection",
    "guard.no-verify": "skipping git hooks bypasses the commit checks",
    "guard.force-push-protected": "force-pushing to or deleting a protected branch rewrites shared history",
    "guard.protection-change": "changing branch protection or rulesets lifts the gate",
    "guard.prose-edit": "an edit that adds text breaking prose-and-wording",
    "guard.prose-message": "commit, tag, PR or issue text that breaks prose-and-wording",
    "guard.prose-bash-write": "a Bash command that leaves text breaking prose-and-wording in a file",
    "guard.prose-display": "a chat reply that breaks prose-and-wording is shown as a validated rewrite",
}
EDIT_TOOLS = {"Write", "Edit", "MultiEdit"}
MAX_SHOWN = 12
OPERATORS = {"&&", "||", ";", "|", "&", "\n"}
WRAPPERS = {"sudo", "env", "command", "time", "nohup", "exec", "xargs"}
SHELLS = {"sh", "bash", "zsh", "dash"}
PROTECTION_PATH = re.compile(r"(^|/)(repos/[^/\s]+/[^/\s]+/)?(branches/[^/\s]+/protection\b|rulesets\b)|/orgs/[^/\s]+/rulesets\b")
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
GIT_GLOBAL_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}


def protected(branch: str) -> bool:
    branch = branch.removeprefix("refs/heads/")
    extra = [p.strip() for p in os.environ.get("CI_GUARD_PROTECTED", "").split(",") if p.strip()]
    return any(fnmatch.fnmatch(branch, p) for p in ["main", "master", "release/*", *extra])


def segments(command: str) -> list[list[str]]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return [command.split()]
    out, cur = [], []
    for tok in tokens:
        if tok in OPERATORS or set(tok) <= set(";&|"):
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(tok)
    if cur:
        out.append(cur)
    return out


def strip_prefix(words: list[str]) -> list[str]:
    i = 0
    while i < len(words) and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[i]) or words[i] in WRAPPERS):
        i += 1
    return words[i:]


def current_branch(cwd: str | None) -> str | None:
    try:
        out = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], cwd=cwd or None,
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def check_git(words: list[str], cwd: str | None) -> list[tuple[str, str]]:
    hits = []
    i = 1
    while i < len(words) and words[i].startswith("-"):
        flag = words[i]
        value = words[i + 1] if flag in GIT_GLOBAL_WITH_VALUE and i + 1 < len(words) else ""
        if (flag == "-c" and value.lower().startswith("core.hookspath")) or flag.lower().startswith("-ccore.hookspath"):
            hits.append(("guard.no-verify", "git -c core.hooksPath override"))
        i += 2 if flag in GIT_GLOBAL_WITH_VALUE else 1
    if i >= len(words):
        return hits
    sub, rest = words[i], words[i + 1:]
    if "--no-verify" in rest:
        hits.append(("guard.no-verify", f"git {sub} --no-verify"))
    if sub == "commit" and any(re.match(r"^-[a-zA-Z]*n[a-zA-Z]*$", w) for w in rest):
        hits.append(("guard.no-verify", "git commit -n"))
    if sub == "push":
        hits += check_push(rest, cwd)
    return hits


PUSH_WITH_VALUE = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}


def check_push(rest: list[str], cwd: str | None) -> list[tuple[str, str]]:
    force = deleting = every_branch = False
    positional: list[str] = []
    skip = False
    for w in rest:
        if skip:
            skip = False
        elif w in PUSH_WITH_VALUE:
            skip = True
        elif w in {"-f", "--force"} or w.startswith(("--force-with-lease", "--force-if-includes")):
            force = True
        elif re.match(r"^-[a-zA-Z]*f[a-zA-Z]*$", w):
            force = True
        elif w in {"-d", "--delete"}:
            deleting = True
        elif w in {"--all", "--branches", "--mirror"}:
            every_branch = True
            force = force or w == "--mirror"
        elif not w.startswith("-"):
            positional.append(w)
    targets: list[tuple[str, bool]] = []  # (branch, this refspec rewrites or deletes it)
    for spec in positional[1:]:
        plus = spec.startswith("+")
        spec = spec[1:] if plus else spec
        if spec.startswith(":"):
            targets.append((spec[1:], True))
            continue
        dst = spec.split(":", 1)[-1]
        if dst in {"HEAD", "@", ""}:
            dst = current_branch(cwd) or ""
        targets.append((dst, plus))
    if every_branch:
        targets += [("main", False), ("master", False)]
    if not positional[1:] and not every_branch:
        branch = current_branch(cwd)
        if branch is None:
            if force or deleting:
                return [("guard.force-push-protected",
                         "force push with no branch named and the current branch unknown; name the branch")]
            return []
        targets.append((branch, False))
    return [("guard.force-push-protected", f"force push or delete of protected branch {dst!r}")
            for dst, special in targets if dst and protected(dst) and (force or deleting or special)]


def check_gh(words: list[str]) -> list[tuple[str, str]]:
    if len(words) >= 3 and words[1] == "pr" and words[2] == "merge" and "--admin" in words[3:]:
        return [("guard.admin-merge", "gh pr merge --admin")]
    if len(words) >= 2 and words[1] == "api":
        method, path, has_fields = "GET", "", False
        rest = words[2:]
        for j, w in enumerate(rest):
            if w in {"-X", "--method"} and j + 1 < len(rest):
                method = rest[j + 1].upper()
            elif w.startswith("--method="):
                method = w.split("=", 1)[1].upper()
            elif re.match(r"^-X[A-Za-z]+$", w):
                method = w[2:].upper()
            elif w in {"-f", "-F", "--field", "--raw-field", "--input"} or w.startswith(("--field=", "--raw-field=", "--input=")):
                has_fields = True
            elif not w.startswith("-") and not path and (j == 0 or rest[j - 1] not in {"-X", "--method", "-H", "--header", "-f", "-F", "--field", "--raw-field", "--input", "-q", "--jq", "-t", "--template", "--hostname", "-p", "--preview", "--cache"}):
                path = w
        if method == "GET" and has_fields:
            method = "POST"
        if method in WRITE_METHODS and PROTECTION_PATH.search(path.split("?")[0]):
            return [("guard.protection-change", f"gh api {method} {path}")]
    return []


def check_curl(words: list[str]) -> list[tuple[str, str]]:
    text = " ".join(words)
    if "api.github.com" not in text:
        return []
    method = "GET"
    for j, w in enumerate(words):
        if w in {"-X", "--request"} and j + 1 < len(words):
            method = words[j + 1].upper()
        elif re.match(r"^-X[A-Za-z]+$", w):
            method = w[2:].upper()
        elif w in {"-d", "--data", "--data-raw", "--json"} and method == "GET":
            method = "POST"
    urls = [w for w in words if "api.github.com" in w]
    if method in WRITE_METHODS and any(PROTECTION_PATH.search(u.split("api.github.com", 1)[1].split("?")[0]) for u in urls):
        return [("guard.protection-change", f"curl {method} to branch protection or rulesets")]
    return []


def check_command(command: str, cwd: str | None = None, depth: int = 0) -> list[tuple[str, str]]:
    hits = []
    for seg in segments(command):
        words = strip_prefix(seg)
        if not words:
            continue
        exe = os.path.basename(words[0])
        if exe in SHELLS and depth < 3:
            for j, w in enumerate(words[1:], start=1):
                if re.match(r"^-[a-zA-Z]*c$", w) and j + 1 < len(words):
                    hits += check_command(words[j + 1], cwd, depth + 1)
                    break
        elif exe == "git":
            hits += check_git(words, cwd)
        elif exe == "gh":
            hits += check_gh(words)
        elif exe == "curl":
            hits += check_curl(words)
    return hits


def proposed_texts(payload: dict) -> tuple[str, str, str] | None:
    """(path, text now, text after the edit) for a Write, Edit or MultiEdit call, or None.

    None means the call cannot be rebuilt (unreadable file, old_string absent); the tool reports
    that failure itself, so the guard stays out of the way.
    """
    tool, data = payload.get("tool_name"), payload.get("tool_input") or {}
    path = data.get("file_path")
    if not path:
        return None
    try:
        before = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        before = ""
    except (OSError, UnicodeDecodeError):
        return None
    if tool == "Write":
        return path, before, str(data.get("content", ""))
    after = before
    for edit in (data.get("edits") or []) if tool == "MultiEdit" else [data]:
        old, new = str(edit.get("old_string", "")), str(edit.get("new_string", ""))
        if not old or old not in after:
            return None
        after = after.replace(old, new) if edit.get("replace_all") else after.replace(old, new, 1)
    return path, before, after


# ---------------------------------------------------------------- warn or refuse

def user_config() -> Path:
    root = os.environ.get("PO_HARNESS_HOME")
    if root:
        return Path(root) / "config" / "harness.toml"
    base = os.environ.get("APPDATA") if os.name == "nt" else os.environ.get("XDG_CONFIG_HOME")
    return Path(base or Path.home() / ".config") / "prompt-orchestrator" / "harness.toml"


def refuses(spot: str | None) -> bool:
    """Whether a wording finding refuses the action. The default warns. `[prose] guard = "block"` in the
    user's harness.toml turns refusal on, and a repo `.harness.toml` may turn refusal on for that repo."""
    try:
        import tomllib
    except ImportError:  # Python below 3.11 has no TOML reader, so the guard warns
        return False
    here = Path(spot or ".").resolve()
    repo = next((folder / ".harness.toml" for folder in (here, *here.parents) if (folder / ".harness.toml").is_file()), None)
    for path in (user_config(), repo):
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8")) if path else {}
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            continue
        section = data.get("prose")
        if isinstance(section, dict) and section.get("guard") == "block":
            return True
    return False


def warn(event: str, label: str, details: list[str]) -> int:
    """A note for the agent. The action goes ahead."""
    shown = "; ".join(details[:3]) + (f"; and {len(details) - 3} more" if len(details) > 3 else "")
    text = f"{label} (warning): {len(details)} wording violation(s), not refused. {shown}."
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))
    return 0


def block_message(label: str, findings, path: str = "") -> str:
    shown = [f"  line {f.line} [{f.checker}] {f.message}" for f in findings[:MAX_SHOWN]]
    more = f"\n  ... and {len(findings) - MAX_SHOWN} more" if len(findings) > MAX_SHOWN else ""
    where = f" in {path}" if path else ""
    return (f"{label}: blocked. {len(findings)} wording violation(s){where}:\n" + "\n".join(shown) + more
            + "\nFollow prose-and-wording (hard rules and Addendum A). Only prose.quantifier takes a waiver:"
            + " put `prose-allow` on a line that states a universal rule."
            + " Quote text in a block quote or an inline code span when the text must stay verbatim.")


def guard_edit(payload: dict) -> int:
    rebuilt = proposed_texts(payload)
    if rebuilt is None:
        return 0
    path, before, after = rebuilt
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import check  # noqa: E402

        added = check.added_findings(path, before, after)
    except Exception as exc:  # noqa: BLE001
        print(f"ci-enforcement guard: prose check failed to run ({exc!r}); edit allowed, fix the checker.",
              file=sys.stderr)
        return 1
    if not added:
        return 0
    if not refuses(os.path.dirname(path)):
        return warn("PreToolUse", "guard.prose-edit", [f"line {f.line} [{f.checker}] in {path}" for f in added])
    print(block_message("guard.prose-edit", added, path) + " Rewrite the added text, then repeat the edit.",
          file=sys.stderr)
    return 2


# ---------------------------------------------------------------- text sent through commands

HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n(.*?)\n[ \t]*\2(?=\s|\)|$)", re.DOTALL)
GH_SUBS, GH_VERBS = {"pr", "issue", "release"}, {"create", "edit", "comment", "review", "merge", "close", "reopen"}
FORGE_EXES = {"fj", "tea", "glab"}
GIT_MESSAGE = ({"-m", "--message"}, {"-F", "--file"})
FJ_VALUE_FLAGS = {"--body", "-b", "--body-file", "--base", "--head", "--repo", "-R", "--assignee", "--label", "--milestone",
                  "--title", "--message", "-m"}
FORGE_MESSAGE = ({"--title", "-t", "--body", "-b", "--notes", "--message", "-m", "--description", "-d"},
                 {"--body-file", "-F", "--notes-file"})


def git_subcommand(words: list[str]) -> str:
    i = 1
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in GIT_GLOBAL_WITH_VALUE else 1
    return words[i] if i < len(words) else ""


def message_spec(exe: str, words: list[str]):
    if exe == "git":
        return GIT_MESSAGE if git_subcommand(words) in {"commit", "tag", "merge"} else None
    if exe == "gh":
        return FORGE_MESSAGE if len(words) > 2 and words[1] in GH_SUBS and words[2] in GH_VERBS else None
    if exe in FORGE_EXES:
        return FORGE_MESSAGE if any(w in {"pr", "mr", "issue", "release"} for w in words[1:3]) else None
    return None


def message_texts(command: str, cwd: str | None = None, depth: int = 0) -> list[str]:
    """Text that a git, gh, fj, tea or glab command sends as a commit, tag, PR, issue or release message."""
    texts: list[str] = []
    matched = False
    for seg in segments(command):
        words = strip_prefix(seg)
        if not words:
            continue
        exe = os.path.basename(words[0])
        if exe in SHELLS and depth < 3:
            for j, w in enumerate(words[1:], start=1):
                if re.match(r"^-[a-zA-Z]*c$", w) and j + 1 < len(words):
                    texts += message_texts(words[j + 1], cwd, depth + 1)
                    break
            continue
        spec = message_spec(exe, words)
        if spec is None:
            continue
        matched = True
        inline, files = spec
        if exe == "fj" and words[1:3] == ["pr", "create"]:
            skip = False
            for w in words[3:]:  # `fj pr create TITLE`: the title is the first positional word
                if skip:
                    skip = False
                elif w in FJ_VALUE_FLAGS:
                    skip = True
                elif not w.startswith("-"):
                    texts.append(w)
                    break
        i = 1
        while i < len(words):
            w, value, is_file = words[i], None, False
            if w in inline and i + 1 < len(words):
                value, i = words[i + 1], i + 1
            elif w in files and i + 1 < len(words):
                value, is_file, i = words[i + 1], True, i + 1
            elif w.startswith("--") and "=" in w:
                name, _, rest = w.partition("=")
                value, is_file = (rest, False) if name in inline else (rest, True) if name in files else (None, False)
            elif exe == "git" and re.match(r"^-[a-zA-Z]*m$", w) and i + 1 < len(words):
                value, i = words[i + 1], i + 1
            i += 1
            if value is None:
                continue
            if is_file:
                try:
                    texts.append((Path(cwd or ".") / value).read_text(encoding="utf-8") if value != "-" else "")
                except OSError:
                    pass
            elif "<<" not in value:
                texts.append(value)
    if matched:
        texts += [m.group(3) for m in HEREDOC.finditer(command)]
    return [t for t in texts if t.strip()]


def guard_message(command: str, cwd: str | None) -> int:
    texts = message_texts(command, cwd)
    if not texts:
        return 0
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import check  # noqa: E402

        found = [f for text in texts for f in check.prose_findings("message.md", text) if f.checker in check.EDIT_GATES]
    except Exception as exc:  # noqa: BLE001
        print(f"ci-enforcement guard: message check failed to run ({exc!r}); command allowed, fix the checker.",
              file=sys.stderr)
        return 1
    if not found:
        return 0
    if not refuses(cwd):
        return warn("PreToolUse", "guard.prose-message", [f"line {f.line} [{f.checker}]" for f in found])
    print(block_message("guard.prose-message", found) + " Rewrite the commit, tag or PR text, then repeat the command.",
          file=sys.stderr)
    return 2


# ---------------------------------------------------------------- files written through Bash

STATE = Path(os.environ.get("PROSE_GUARD_STATE") or os.path.join(tempfile.gettempdir(), f"prose-guard-{os.getuid()}"))
REWRITES = re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?(?:checkout|switch|merge|pull|rebase|reset|stash|cherry-pick|restore|"
                      r"revert|am|clone|apply|worktree\s+add)\b")
READ_ONLY = re.compile(r"^\s*(?:ls|cat|echo|pwd|head|tail|wc|grep|rg|find|stat|file|which|diff|git\s+(?:status|diff|log|show|"
                       r"fetch|branch|rev-parse|worktree|remote|config|ls-files|describe|merge-base|blame)|gh)\b")
WRITES = re.compile(r">|\btee\b|\bsed\s+-i|\bmv\b|\bcp\b|\bpatch\b|\bcurl\b|\bwget\b")
MAX_FILES, MAX_BYTES = 300, 512 * 1024


def watches(command: str) -> bool:
    if REWRITES.search(command):
        return False
    return not (READ_ONLY.match(command) and not WRITES.search(command))


def bash_key(payload: dict) -> str:
    raw = payload.get("tool_use_id") or (str(payload.get("session_id")) + str((payload.get("tool_input") or {}).get("command")))
    return hashlib.sha1(str(raw).encode()).hexdigest()


def run_git(root: str, *argv: str) -> str:
    out = subprocess.run(["git", "-C", root, *argv], capture_output=True, text=True, timeout=20)
    return out.stdout if out.returncode == 0 else ""


def dirty_files(root: str, check) -> list[str]:
    names = [n for n in run_git(root, "ls-files", "-m", "-o", "--exclude-standard", "-z").split("\0") if n]
    keep = []
    for name in names:
        path = Path(root) / name
        if check.scannable(name) and path.is_file() and path.stat().st_size <= MAX_BYTES:
            keep.append(name)
    return keep[:MAX_FILES]


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


CD_TARGET = re.compile(r"\bcd\s+(?:--\s+)?(['\"]?)([^\s;&|'\"]+)\1")
ABS_PATH = re.compile(r"(?<![\w.])(/[\w.@%+~=,-]+(?:/[\w.@%+~=,-]+)*)")
MAX_ROOTS = 4


def command_roots(command: str, cwd: str | None) -> list[str]:
    """Git repositories a command may write into: the working directory, `cd` targets and absolute paths."""
    base = Path(cwd or ".")
    spots = [base] + [(base / os.path.expanduser(m.group(2))) for m in CD_TARGET.finditer(command)]
    spots += [Path(m.group(1)).parent for m in ABS_PATH.finditer(command)]
    roots: list[str] = []
    for spot in spots:
        while not spot.is_dir() and spot != spot.parent:
            spot = spot.parent
        top = run_git(str(spot), "rev-parse", "--show-toplevel").strip() if spot.is_dir() else ""
        if top and top not in roots:
            roots.append(top)
    return roots[:MAX_ROOTS]


def snapshot_before(payload: dict) -> None:
    command = str((payload.get("tool_input") or {}).get("command", ""))
    if not watches(command):
        return
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import check  # noqa: E402

    roots = {root: {name: read_text(Path(root) / name) for name in dirty_files(root, check)}
             for root in command_roots(command, payload.get("cwd"))}
    if roots:
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / f"{bash_key(payload)}.json").write_text(json.dumps({"roots": roots}), encoding="utf-8")


def guard_bash_after(payload: dict) -> int:
    marker = STATE / f"{bash_key(payload)}.json"
    if not marker.is_file():
        return 0
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import check  # noqa: E402

        state = json.loads(marker.read_text(encoding="utf-8"))
        marker.unlink(missing_ok=True)
        added = []
        for root, before in state["roots"].items():
            for name in sorted(set(before) | set(dirty_files(root, check))):
                now = read_text(Path(root) / name)
                then = before[name] if name in before else run_git(root, "show", f"HEAD:{name}")
                if now != then:
                    added += [(f"{root}/{name}", f) for f in check.added_findings(name, then, now, markers=False)]
    except Exception as exc:  # noqa: BLE001
        print(f"ci-enforcement guard: Bash write check failed to run ({exc!r}); fix the checker.", file=sys.stderr)
        return 1
    if not added:
        return 0
    if not refuses(payload.get("cwd")):
        return warn("PostToolUse", "guard.prose-bash-write", [f"{name}:{f.line} [{f.checker}]" for name, f in added])
    lines = [f"  {name}:{f.line} [{f.checker}] {f.message}" for name, f in added[:MAX_SHOWN]]
    print("guard.prose-bash-write: this command left wording violations in files:\n" + "\n".join(lines)
          + "\nRewrite the added text with the Edit tool to follow prose-and-wording (hard rules and Addendum A).",
          file=sys.stderr)
    return 2


# ---------------------------------------------------------------- chat replies

MIN_REPLY_WORDS = 6


def gate_findings(check, text: str) -> list[tuple[int, str, str]]:
    return [(f.line, f.checker, f.message) for f in check.prose_findings("reply.md", text) if f.checker in check.EDIT_GATES]


def guard_display(payload: dict) -> int:
    """MessageDisplay hook: show a reply with wording findings as a validated rewrite.

    The hook cannot block a reply. It replaces the shown text only; the transcript and the main model keep the
    original, so no extra turn runs and no context grows. A failed rewrite shows the original text.
    """
    original = text = str(payload.get("delta") or "")
    if os.environ.get("CLAUDE_PROSE_REWRITE"):
        return 0
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import agreement  # noqa: E402

    text = agreement.cut(text)  # the user banned the phrase, so no rewrite model decides about it
    if text != original:
        text = text if text.strip() else "Noted."
        print(json.dumps({"displayContent": text}))
        return 0
    if len(text.split()) < MIN_REPLY_WORDS:
        return 0
    started = time.time()
    try:
        import check  # noqa: E402
        import rewrite  # noqa: E402

        shown, outcome = rewrite.rewrite_blocks(text, lambda t: gate_findings(check, t))
    except Exception as exc:  # noqa: BLE001
        print(f"ci-enforcement guard: display rewrite failed to run ({exc!r}); original text shown.", file=sys.stderr)
        return 0
    if outcome != "clean":
        STATE.mkdir(parents=True, exist_ok=True)
        with (STATE / "display.log").open("a", encoding="utf-8") as log:
            log.write(json.dumps({"t": round(started), "seconds": round(time.time() - started, 1), "words": len(text.split()),
                                  "outcome": outcome}) + "\n")
    if shown:
        mark = os.environ.get("PROSE_DISPLAY_MARK", "")
        print(json.dumps({"displayContent": shown + (f"\n\n{mark}" if mark else "")}))
    return 0


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0
    event, tool = payload.get("hook_event_name") or "PreToolUse", payload.get("tool_name")
    if event == "MessageDisplay":
        return guard_display(payload)
    if event == "PostToolUse":
        return guard_bash_after(payload) if tool == "Bash" else 0
    if tool in EDIT_TOOLS:
        return guard_edit(payload)
    if tool != "Bash":
        return 0
    command = str((payload.get("tool_input") or {}).get("command", ""))
    hits = check_command(command, payload.get("cwd"))
    if not hits:
        code = guard_message(command, payload.get("cwd"))
        if code == 0:
            try:
                snapshot_before(payload)
            except Exception as exc:  # noqa: BLE001
                print(f"ci-enforcement guard: snapshot failed ({exc!r}); Bash writes are unchecked.", file=sys.stderr)
        return code
    lines = [f"{gid}: {what} ({GUARDS[gid]})" for gid, what in dict.fromkeys(hits)]
    print("ci-enforcement guard: blocked. " + "; ".join(lines)
          + ". Ask the user; do not work around the gate.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
