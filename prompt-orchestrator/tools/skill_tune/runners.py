"""Slot runners: trigger adapter, behaviour runner and grader call (spec 2.2).

`po_root` is prompt-orchestrator/ inside the run's worktree. The runners start `claude`
by name from PATH, so tests put a fake on PATH and no real model process starts.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .candidate import front_matter
from .evalset import Item
from .procs import ProcessTable, RunnerError

CLAUDE = "claude"
TARGET_TOOLS = ("Skill", "Read", "Glob", "Grep", "Bash", "Write", "Edit")
GRADER_TOOLS = ("Read", "Glob", "Grep", "Write")
META_TOOLS = ("Read", "Edit", "Write", "Glob", "Grep")
# Path-scoped allow rules, relative to the scratch folder the worker starts in. A bare tool name would let
# the worker read any file the user can, evals included. The 2026-12-13 smoke run showed that (see the workflow).
META_ALLOWED = ("Read(./**)", "Glob(./**)", "Grep(./**)", "Edit(./edit/**)", "Write(./edit/**)")
PREFLIGHT_PROMPT = "Reply with the single word ok."
PREFLIGHT_TIMEOUT = 120
# The Meta role text. It ships with the tool, so it comes from this checkout, not the run's worktree.
META_AGENT = Path(__file__).resolve().parents[2] / "harness" / "agents" / "skill-tuner.md"
ALWAYS_ON = ("communication-tone", "prose-and-wording")
TRIGGER_TIMEOUT = 300
BEHAVIOUR_TIMEOUT = 900
GRADER_TIMEOUT = 600
META_TIMEOUT = 1800
EXCERPT_CHARS = 3000
FAILURE_CLASSES = ("rule-missing", "rule-not-applied", "rule-overreach", "form-violation", "runner-failure")
# Expectations a script decides instead of the grader. The prose gate decides em dashes.
EM_DASH_EXPECTATION = re.compile(r"Contains no em dash(?: in the revised (?:prose|text))?")


def run_trigger(procs: ProcessTable, po_root: Path, skill_dir: Path, item: Item, model: str,
                work: Path) -> bool:
    """One run of one query through skills/skill-creator/scripts/run_eval.py --isolated."""
    work.mkdir(parents=True, exist_ok=True)
    eval_set = work / "eval-set.json"
    eval_set.write_text(json.dumps([{"query": item.prompt, "should_trigger": item.should_trigger}]),
                        encoding="utf-8")
    cmd = [sys.executable, "-B", "-m", "scripts.run_eval", "--isolated",
           "--eval-set", str(eval_set), "--skill-path", str(skill_dir),
           "--runs-per-query", "1", "--num-workers", "1", "--model", model,
           "--min-available-mb", str(procs.floor_mb)]
    status = procs.run(cmd, po_root / "skills" / "skill-creator", work / "stdout.json",
                       work / "stderr.txt", TRIGGER_TIMEOUT, f"trigger {item.id}")
    errors = (work / "stderr.txt").read_text(encoding="utf-8", errors="replace")
    if status != 0 or "query failed" in errors:
        raise RunnerError(f"run_eval.py exit {status}: {errors.strip()[-300:]}")
    try:
        result = json.loads((work / "stdout.json").read_text(encoding="utf-8"))["results"][0]
    except (ValueError, KeyError, IndexError) as exc:
        raise RunnerError(f"run_eval.py output unreadable: {exc}") from None
    return result["triggers"] > 0


def read_events(path: Path) -> list[dict]:
    events = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def final_reply(events: list[dict]) -> str | None:
    for event in reversed(events):
        if event.get("type") == "result" and isinstance(event.get("result"), str):
            return event["result"]
    return None


def render_transcript(events: list[dict]) -> str:
    """Markdown view of a stream-json transcript, with long tool output cut."""
    out = []
    for event in events:
        kind = event.get("type")
        content = (event.get("message") or {}).get("content")
        if kind == "assistant" and isinstance(content, list):
            for part in content:
                if part.get("type") == "text":
                    out.append(f"**assistant**: {part.get('text', '')}")
                elif part.get("type") == "tool_use":
                    out.append(f"**tool {part.get('name')}**: `{json.dumps(part.get('input'))[:500]}`")
        elif kind == "user" and isinstance(content, list):
            for part in content:
                if part.get("type") == "tool_result":
                    text = part.get("content")
                    text = text if isinstance(text, str) else json.dumps(text)
                    out.append(f"**tool result**: {text[:1000]}")
        elif kind == "result":
            out.append(f"**final reply**:\n\n{event.get('result', '')}")
    return "\n\n".join(out) + "\n"


def copy_skill(src: Path, project: Path, name: str) -> None:
    shutil.copytree(src, project / ".claude" / "skills" / name)


def changed_outputs(project: Path, po_root: Path, item: Item) -> list[Path]:
    """Files the run created or changed, outside .claude/."""
    changed = []
    for path in sorted(project.rglob("*")):
        rel = path.relative_to(project)
        if not path.is_file() or rel.parts[0] == ".claude":
            continue
        source = po_root / rel
        if rel.as_posix() not in item.files or not source.is_file() or source.read_bytes() != path.read_bytes():
            changed.append(path)
    return changed


def em_dash_free(po_root: Path, paths: list[Path], work: Path) -> bool:
    """The repository's prose gate decides; any prose.em-dash finding means the unit is missed."""
    cmd = [sys.executable, "-B", "skills/ci-enforcement/check.py", "prose", *map(str, paths)]
    done = subprocess.run(cmd, cwd=po_root, capture_output=True, text=True, timeout=120)
    (work / "prose-check.txt").write_text(done.stdout + done.stderr, encoding="utf-8")
    if done.returncode not in (0, 1):
        raise RunnerError(f"prose check failed to run: {done.stderr.strip()[-300:]}")
    return "prose.em-dash" not in done.stdout


def grader_prompt(po_root: Path, expectations: list[str], grade_dir: Path) -> str:
    instructions = (po_root / "skills" / "skill-creator" / "agents" / "grader.md").read_text(encoding="utf-8")
    classes = ", ".join(FAILURE_CLASSES)
    return (
        f"{instructions}\n\n## Parameters for this grading\n\n"
        f"- expectations: {json.dumps(expectations, ensure_ascii=False)}\n"
        f"- transcript_path: {grade_dir / 'transcript.md'}\n"
        f"- outputs_dir: {grade_dir / 'outputs'}\n\n"
        f"Write grading.json to {grade_dir / 'grading.json'}.\n\n"
        "For each expectation with passed false, add a field failure_class with one of "
        f"{classes}. Decide the class from the transcript and the skill text in "
        f"{grade_dir / 'skill.md'}. rule-missing: the skill holds no rule that would produce the "
        "expected behaviour. rule-not-applied: the skill states the rule and the run did not follow "
        "it. rule-overreach: the run applied a rule where the case expected restraint. "
        "form-violation: the output broke a prose or format rule. runner-failure: the run failed for "
        "a reason outside the skill.\n"
    )


def grade(procs: ProcessTable, po_root: Path, expectations: list[str], transcript: str,
          outputs: list[Path], project: Path, skill_text: str, model: str, work: Path,
          label: str) -> list[dict]:
    """One grader call over the expectations a script cannot decide."""
    grade_dir = Path(tempfile.mkdtemp(prefix="skilltune-grade-"))
    try:
        (grade_dir / "transcript.md").write_text(transcript, encoding="utf-8")
        (grade_dir / "skill.md").write_text(skill_text, encoding="utf-8")
        for path in outputs:
            target = grade_dir / "outputs" / path.relative_to(project)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        (grade_dir / "outputs").mkdir(exist_ok=True)
        cmd = [CLAUDE, "-p", grader_prompt(po_root, expectations, grade_dir),
               "--output-format", "json", "--setting-sources", "project", "--model", model,
               "--tools", *GRADER_TOOLS, "--allowedTools", *GRADER_TOOLS]
        status = procs.run(cmd, grade_dir, work / "grader-stdout.json", work / "grader-stderr.txt",
                           GRADER_TIMEOUT, f"grader {label}")
        if status != 0:
            raise RunnerError(f"grader exit {status}")
        try:
            graded = json.loads((grade_dir / "grading.json").read_text(encoding="utf-8"))["expectations"]
        except (OSError, ValueError, KeyError) as exc:
            raise RunnerError(f"grading.json unreadable: {exc}") from None
        shutil.copy2(grade_dir / "grading.json", work / "grading.json")
    finally:
        shutil.rmtree(grade_dir, ignore_errors=True)
    if [str(g.get("text", "")).strip() for g in graded] != [e.strip() for e in expectations]:
        raise RunnerError("grading.json does not list the expectations in order")
    return graded


def run_behaviour(procs: ProcessTable, po_root: Path, skill_name: str, skill_dir: Path,
                  always_on: Path, item: Item, model: str, grader_model: str, work: Path) -> dict[str, dict]:
    """One target run in a throwaway project, then scripted checks and one grader call.

    Returns unit to {met, evidence, class}. Transcript, final reply and grading go to `work`.
    """
    work.mkdir(parents=True, exist_ok=True)
    project = Path(tempfile.mkdtemp(prefix="skilltune-target-"))
    try:
        copy_skill(skill_dir, project, skill_name)
        for name in ALWAYS_ON:
            copy_skill(always_on / name, project, name)
        for rel in item.files:
            target = project / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(po_root / rel, target)
        cmd = [CLAUDE, "-p", item.prompt, "--output-format", "stream-json", "--verbose",
               "--setting-sources", "project", "--model", model,
               "--tools", *TARGET_TOOLS, "--allowedTools", *TARGET_TOOLS]
        status = procs.run(cmd, project, work / "transcript.jsonl", work / "target-stderr.txt",
                           BEHAVIOUR_TIMEOUT, f"behaviour {item.id}")
        events = read_events(work / "transcript.jsonl")
        reply = final_reply(events)
        if status != 0 or reply is None:
            raise RunnerError(f"target exit {status}, final reply {'missing' if reply is None else 'present'}")
        transcript = render_transcript(events)
        (work / "transcript.md").write_text(transcript, encoding="utf-8")
        (work / "final.md").write_text(reply, encoding="utf-8")
        outputs = changed_outputs(project, po_root, item)

        units: dict[str, dict] = {}
        scripted = [i for i, e in enumerate(item.expectations) if EM_DASH_EXPECTATION.fullmatch(e.strip())]
        if scripted:
            clean = em_dash_free(po_root, [work / "final.md", *outputs], work)
            for i in scripted:
                units[item.units()[i]] = {"met": clean, "evidence": "scripted: prose gate em dash check",
                                          "class": None if clean else "form-violation"}
        graded_idx = [i for i in range(len(item.expectations)) if i not in scripted]
        if graded_idx:
            skill_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
            graded = grade(procs, po_root, [item.expectations[i] for i in graded_idx], transcript,
                           outputs, project, skill_text, grader_model, work, item.id)
            for i, result in zip(graded_idx, graded):
                met = result.get("passed") is True
                cls = result.get("failure_class")
                units[item.units()[i]] = {"met": met, "evidence": str(result.get("evidence", ""))[:500],
                                          "class": None if met else (cls if cls in FAILURE_CLASSES else None)}
        return units
    finally:
        shutil.rmtree(project, ignore_errors=True)


def excerpt(work: Path, chars: int = EXCERPT_CHARS) -> str:
    path = work / "transcript.md"
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace")
    return text if len(text) <= chars else "[...]\n" + text[-chars:]


def preflight(procs: ProcessTable, model: str, work: Path) -> None:
    """One tiny call before any slot. A signed-out or expired login makes `claude` fail at once, and
    run_eval.py reads that as "not triggered", which would score an outage as a skill failure."""
    work.mkdir(parents=True, exist_ok=True)
    cwd = Path(tempfile.mkdtemp(prefix="skilltune-preflight-"))
    try:
        status = procs.run([CLAUDE, "-p", PREFLIGHT_PROMPT, "--output-format", "json", "--model", model,
                            "--setting-sources", "", "--tools", ""], cwd, work / "stdout.json",
                           work / "stderr.txt", PREFLIGHT_TIMEOUT, "preflight")
    finally:
        shutil.rmtree(cwd, ignore_errors=True)
    try:
        result = json.loads((work / "stdout.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        result = {}
    if status != 0 or result.get("is_error") or "result" not in result:
        detail = str(result.get("result", "")).strip()[:200] or f"exit {status}, no readable reply"
        raise RunnerError(f"claude is not usable: {detail}")


def meta_command(prompt: str, model: str) -> list[str]:
    """The headless Meta worker: file tools only, no settings, no MCP server, no prompt to answer.

    Flags as documented in packs/skill-distill/skills/skill-distill/adapters/claude.sh: an empty
    setting source list loads no user, project or local settings, --strict-mcp-config without
    --mcp-config starts no MCP server, and dontAsk denies every call outside --allowedTools. The allow
    rules are scoped to the scratch folder: reads, searches and listings inside it, edits and writes only
    under edit/.
    """
    return [CLAUDE, "-p", prompt, "--output-format", "stream-json", "--verbose", "--model", model,
            "--setting-sources", "", "--strict-mcp-config", "--permission-mode", "dontAsk",
            "--tools", *META_TOOLS, "--allowedTools", *META_ALLOWED]


def meta_prompt(scratch: Path) -> str:
    parsed = front_matter(META_AGENT.read_text(encoding="utf-8"))
    role = parsed[1].strip() if parsed else ""
    return role + "\n\n" + (scratch / "brief" / "brief.md").read_text(encoding="utf-8")


def run_meta(procs: ProcessTable, scratch: Path, model: str, work: Path) -> str:
    """Start the Meta worker in the scratch folder and return its statement of intent."""
    work.mkdir(parents=True, exist_ok=True)
    status = procs.run(meta_command(meta_prompt(scratch), model), scratch, work / "transcript.jsonl",
                       work / "stderr.txt", META_TIMEOUT, f"meta {scratch.name}")
    reply = final_reply(read_events(work / "transcript.jsonl"))
    if status != 0 or reply is None:
        raise RunnerError(f"meta exit {status}, final reply {'missing' if reply is None else 'present'}")
    return reply
