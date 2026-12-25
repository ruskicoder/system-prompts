"""Context rotation: the sensor, the thresholds, the lineage folder, the handover and the takeover.

Warnings print once at `warn_pcts`. At `block_pct` the gate denies tools other than the ones that
write the handover, clear this session and wake it (`wake.py`). The user's upper mode raises both. No
setting, defer or mode moves a block above CEILING_PCT. A window size no hook reported is assumed from
the model. Nothing here asks for or relies on compaction.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

import focus
import harness_lib as h
import ledger
import risk
import wake

CEILING_PCT = 75
HAIKU_WINDOW, DEFAULT_WINDOW = 200_000, 1_000_000  # assumed when no hook, cache or budget names one
CHARTER_MAX = 6000
SNAPSHOT_MAX_AGE = 30 * 60
INJECT_MAX = 9000
STOP_CONTINUATIONS = 2
MESSAGE_TOOLS = ("SendMessage", "mcp__ccd_session_mgmt__send_message")
SAVING = frozenset({"commit", "git", "push"})
VERIFY_ATTEMPTS = 3
TAIL_SIZES = (512 * 1024, 4 * 1024 * 1024, 16 * 1024 * 1024)
MARK_OPEN, MARK_CLOSE = "<!-- harness:mechanical -->", "<!-- /harness:mechanical -->"
HANDOVER_SECTIONS = ("Mechanical", "In flight", "Waiting on the user", "Claims", "Verify first")
PLACEHOLDER_RE = re.compile(r"(?m)^\s*(?:(?:[-*]|\d+[.)])\s*)?TODO\b")
ITEM_RE = re.compile(r"(?m)^\s*(?:\d+[.)]|[-*])\s+\S")
WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")

CHARTER_STUB = """# Charter: {role}

## Role
{role}

## Method
TODO how the work is done

## Process
TODO the steps and gates in use

## Standing instructions
TODO dated instructions from the user, or none

## Read first
- none
"""

HANDOVER_STUB = """# Handover {seq:03} of lineage {lineage}

## Mechanical
{block}

## In flight
TODO

## Waiting on the user
TODO

## Claims
TODO one bullet per claim. End a checked claim with `Verified by <command and result>.` and an unchecked
one with `Carried from <where>.`, or write none

## Verify first
TODO numbered checks the successor runs before other work, at least one per carried claim, or none
"""


# ---------------------------------------------------------------- sensor

def tail_lines(path, size: int) -> tuple[list[str], bool]:
    """The last `size` bytes as whole lines, and whether that was the whole file."""
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        end = handle.tell()
        start = max(0, end - size)
        handle.seek(start)
        data = handle.read(end - start)
    lines = data.decode("utf-8", "replace").split("\n")
    return (lines[1:] if start else lines), start == 0


def entries(lines):
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            yield entry


def context_usage(transcript) -> tuple[int | None, str]:
    """Input plus cache tokens of the last main-chain reply since the last compaction, and its model."""
    for size in TAIL_SIZES:
        try:
            lines, whole = tail_lines(transcript, size)
        except (OSError, TypeError):
            break
        for entry in entries(lines):
            if entry.get("type") == "system" and entry.get("subtype") == "compact_boundary":
                return None, ""
            if entry.get("isSidechain") or entry.get("type") != "assistant":
                continue
            message = entry.get("message") or {}
            usage = message.get("usage") or {}
            total = sum(int(usage.get(k) or 0) for k in
                        ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            if total > 0:
                return total, str(message.get("model") or "")
        if whole:
            break
    return None, ""


def context_tokens(transcript) -> int | None:
    return context_usage(transcript)[0]


def tool_failed(transcript, tool_use_id: str) -> bool:
    try:
        lines, _ = tail_lines(transcript, TAIL_SIZES[0])
    except (OSError, TypeError):
        return False
    for entry in entries(lines):
        content = (entry.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("tool_use_id") == tool_use_id and block.get("is_error"):
                return True
    return False


def window_size(ctx: ledger.Ctx, data: dict, cfg: dict, model: str = "") -> int:
    """Hook input, else the size cached from a hook or the status line, else the user's budget, else
    the smallest window the model is sold with."""
    size = (data.get("context_window") or {}).get("context_window_size")
    if isinstance(size, int) and size > 0:
        ctx.session["window"] = size
        if ctx.ldir:
            ctx.lineage["window"] = size
        return size
    named = f"{model} {data.get('model') or ''}".lower()
    return int(ctx.session.get("window") or cfg["budget_tokens"]
               or (HAIKU_WINDOW if "haiku" in named else DEFAULT_WINDOW))


# ---------------------------------------------------------------- thresholds

def levels(cfg: dict, scope: dict, rot: dict, lineage: bool) -> tuple[list, float]:
    """Warning percentages and the block percentage that apply to this session now."""
    upper = bool(scope.get("upper"))
    warns = cfg["upper_warn_pcts" if upper else "warn_pcts"]
    key = "upper_block_pct" if upper else "block_pct"
    block = cfg[key] if cfg[key] > 0 else h.GOVERNANCE["rotation"][key]
    block += max(0, rot.get("defers", 0)) * max(0, cfg["defer_pct"])
    if rot.get("off") or (cfg["block_sessions"] == "lineage" and not lineage):
        block = CEILING_PCT
    block = min(block, CEILING_PCT)
    warns = [] if rot.get("off") else sorted({w for w in warns if isinstance(w, (int, float)) and 0 < w < block})
    return warns, 0 if rot.get("now") else block


def state(ctx: ledger.Ctx, data: dict, cfg: dict) -> dict:
    tokens, model = context_usage(data.get("transcript_path") or ctx.session.get("transcript"))
    window = window_size(ctx, data, cfg, model)
    pct = 100 * tokens / window if tokens else None
    warns, block = levels(cfg, ctx.scope, ctx.rot, ctx.has_role)
    return {"tokens": tokens, "window": window, "pct": pct, "warns": warns, "block": block,
            "blocked": bool(ctx.rot.get("now")) or (pct is not None and pct >= block)}


def handed_over(ctx: ledger.Ctx) -> bool:
    return bool(ctx.ldir) and ctx.lineage.get("holder") not in (None, ctx.sid)


def upper_line(cfg: dict) -> str:
    warns = " and ".join(str(w) for w in cfg["upper_warn_pcts"])
    return (f"[harness rotation: upper mode on. Warnings at {warns}, block at "
            f"{min(cfg['upper_block_pct'], CEILING_PCT)} percent.]")


def warn_line(ctx: ledger.Ctx, st: dict) -> str:
    """One line per threshold, once. Silent below the first warning."""
    rot = ctx.rot
    if st["pct"] is None:
        return ""
    if not st["warns"] or st["pct"] < st["warns"][0]:
        rot.pop("warned", None)
        return ""
    due = [w for w in st["warns"] if st["pct"] >= w and w not in rot.get("warned", [])]
    if not due or st["blocked"]:
        return ""
    rot["warned"] = rot.get("warned", []) + due
    return (f"[harness rotation: context {st['pct']:.0f}% of {st['window']} tokens. At {st['block']:.0f}% the gate "
            "blocks other work and rotates this session. Finish the current step.]")


def enabled(ctx: ledger.Ctx, cwd) -> bool:
    """Rotation runs unless switched off, or the gates are off and the user chose to drop rotation too.
    The waker run is never rotated."""
    if ctx.session.get("waker_run") or not h.table("rotation", cwd)["enabled"]:
        return False
    return h.table("bypass", cwd)["off_keeps_rotation"] or not ledger.gates_skipped(ctx, cwd)


# ---------------------------------------------------------------- commands and steps

def python_exe() -> str:
    exe = Path(sys.executable or ("py" if os.name == "nt" else "python3")).as_posix()
    return shlex.quote(exe)


def ctl_path() -> Path:
    return h.HARNESS_HOME / "scripts" / "harnessctl.py"


def ctl() -> str:
    return f"{python_exe()} {shlex.quote(ctl_path().as_posix())}"


def is_rotate_command(command: str) -> bool:
    """Exactly one `harnessctl.py rotate ...` call of this harness, with no shell operators."""
    text = re.sub(r"\s*2>&1\s*\Z", "", command.strip())
    if re.search(r"[;&|<>`\n]|\$\(", text):
        return False
    try:
        words = shlex.split(text)
    except ValueError:
        return False
    if not words or not re.fullmatch(r"(?:python[\d.]*|py)(?:\.exe)?", os.path.basename(words[0])):
        return False
    rest = words[1:]
    while rest[:1] in (["-B"], ["-I"]):
        rest = rest[1:]
    return len(rest) > 1 and rest[1] == "rotate" and os.path.realpath(rest[0]) == os.path.realpath(ctl_path())


def takeover_line(lineage: str) -> str:
    return f"harness takeover: {lineage}"


def has_takeover_line(text: str, lineage: str) -> bool:
    return bool(re.search(rf"(?m)^[ \t`]*{re.escape(takeover_line(lineage))}[ \t`]*$", text or ""))


def steps(ctx: ledger.Ctx) -> str:
    folder = ctx.ldir.as_posix() if ctx.ldir else "the folder snapshot prints"
    line = takeover_line(ctx.lineage["id"]) if ctx.ldir else "the takeover line snapshot prints"
    task = wake.waker_task(ctl())
    return (f"Rotate now. Run each command alone, exactly as written, with no pipe or redirect.\n"
            f"1. {ctl()} rotate snapshot --session {ctx.sid}\n"
            f"2. Read charter.md and the handover file in {folder} with the Read tool, then fill their TODO parts "
            "with Write or Edit. Write short sentences that name the subject, and keep a colon for the end of a "
            "line. The clear stops loops, so list the loops to restart under In flight.\n"
            f"3. {ctl()} rotate check --session {ctx.sid}\n"
            f"4. Call {wake.SELF_TOOL} with session_id \"self\" (ToolSearch loads the tools of steps 4 to 6). Then "
            f"run {ctl()} rotate wake --app-session <the local_ sessionId> --session {ctx.sid}\n"
            f"5. Call {wake.RUN_TOOL} with taskId \"{task['taskId']}\". If that task does not exist, call "
            f"{wake.CREATE_TOOL} with exactly this input, then run the task. If a run is already in progress, wait a "
            f"minute and run again.\n{json.dumps(task)}\n"
            f"6. Call {wake.CLEAR_TOOL} with session_id \"self\" and end your turn at once. The waker sends the "
            "cleared session its handover.\n"
            "Where the clear_session or scheduled-task tools are missing (CLI) or refuse the call, end your reply "
            f"with `{line}` on its own line instead, so the user can paste the line into a new session.")


def blocked_reason(ctx: ledger.Ctx, st: dict | None) -> str:
    if handed_over(ctx):
        head = "harness rotation: this session handed over and is retired. The successor owns the work."
    elif st and st["pct"] is not None:
        head = f"harness rotation: context {st['pct']:.0f}% reached the {st['block']:.0f}% block."
    else:
        head = "harness rotation: rotation was requested for this session."
    return (f"{head} Reads, commit and push, messages, the charter and handover writes, `harnessctl.py rotate` and "
            f"the rotation calls below still run.\n{steps(ctx)}")


def saves_or_reads(tool: str, tool_input: dict, cwd) -> bool:
    """A read, or (for Bash) staging, committing and pushing what exists."""
    verdict = risk.evaluate(tool, tool_input, cwd)
    if verdict.tier == 0:
        return True
    return tool == "Bash" and not verdict.writes and bool(verdict.classes) and verdict.classes <= SAVING


def allowed_when_blocked(tool: str, tool_input: dict, ctx: ledger.Ctx, cfg: dict, cwd) -> bool:
    """At the block and after a handover: the handover itself, reads and the report. At the block a
    session can also commit and push, so a builder is not stranded."""
    if tool in MESSAGE_TOOLS:
        return True
    if tool in WRITE_TOOLS:
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if not (path and ctx.ldir):
            return False
        real = Path(os.path.realpath(path))
        return real.parent == Path(os.path.realpath(ctx.ldir)) and bool(risk.LINEAGE_FILES.match(real.name))
    if tool == "Bash" and is_rotate_command(str(tool_input.get("command", ""))):
        return True
    if tool in cfg["handover_tools"]:
        return True
    if handed_over(ctx):  # the successor owns the work now
        verdict = risk.evaluate(tool, tool_input, cwd)
        return verdict.tier == 0
    return saves_or_reads(tool, tool_input, cwd)


def outstanding(transcript) -> list[str]:
    """Background commands and subagents the clear would kill, from the whole transcript."""
    running: dict = {}
    try:
        handle = open(transcript, encoding="utf-8", errors="replace")
    except (OSError, TypeError):
        return []
    with handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("isSidechain"):
                continue
            content = (entry.get("message") or {}).get("content")
            for text in (content, entry.get("content"), (entry.get("attachment") or {}).get("prompt")):
                if isinstance(text, str) and text.lstrip().startswith("<task-notification>"):
                    for block in text.split("<task-notification>"):
                        done = re.search(r"<task-id>([^<]+)</task-id>", block)
                        if done and "<status>" in block:
                            running.pop(done.group(1), None)
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("name") in ("TaskStop", "KillShell"):
                    given = block.get("input") or {}
                    running.pop(given.get("task_id") or given.get("shell_id"), None)
            result = entry.get("toolUseResult")
            if isinstance(result, dict):
                if result.get("backgroundTaskId"):
                    running[result["backgroundTaskId"]] = f"command {result['backgroundTaskId']}"
                elif result.get("status") == "async_launched":
                    task = result.get("agentId") or result.get("taskId")
                    running[task] = f"subagent {result.get('description') or task} ({task})"
    return list(running.values())


def waiting_on(work: list[str]) -> str:
    return (f"Wait for {', '.join(work[:5])}, because the clear would kill the work. End your turn and wait for the "
            "notice, or stop the work with TaskStop.")


def record_wake(ctx: ledger.Ctx, app_session: str) -> str:
    """Record the wake entry of this session's clear. Returns why it cannot be recorded, else ""."""
    if not ctx.ldir or ctx.lineage.get("holder") != ctx.sid:
        return "Run rotate snapshot first. Only the holder of a lineage can be woken."
    problems = check(ctx)
    if problems:
        return "The handover is not ready: " + "; ".join(problems)
    work = outstanding(ctx.session.get("transcript"))
    if work:
        return waiting_on(work)
    record = wake.app_record(app_session)
    if not record or record.get("cliSessionId") not in (None, ctx.sid):
        return (f"The desktop app has no record of this session under '{app_session}'. Pass the sessionId that "
                f"get_session \"self\" returns, or end your reply with `{takeover_line(ctx.lineage['id'])}`.")
    wake.add(ctx.sid, ctx.lineage["id"], ctx.ldir, ctx.lineage["seq"], app_session)
    return ""


def step_problem(ctx: ledger.Ctx, step: str) -> str:
    """Why a rotation call is early. The waker starts after the entry, and the clear after the waker."""
    if step not in ("run", "clear"):
        return ""
    entry = wake.pending_for(ctx.sid)
    if not entry or entry["seq"] != ctx.lineage.get("seq"):
        return "Record the wake first with rotate wake (step 4)."
    if step == "run":
        return ""
    started = ctx.rot.get("waker", {}).get("ts", 0)
    if started < entry["ts"] or time.time() - started > wake.WAIT:
        return "Run the waker first (step 5), or nothing wakes this session."
    work = outstanding(ctx.session.get("transcript"))
    return waiting_on(work) if work else ""


def note_step(ctx: ledger.Ctx, step: str, tool_use_id: str) -> None:
    if step in ("run", "clear"):
        ctx.rot["waker" if step == "run" else "clearing"] = {"id": tool_use_id, "ts": time.time()}


def forget_failed(ctx: ledger.Ctx, transcript) -> None:
    """A refused waker run or clear did not happen."""
    for key in ("waker", "clearing"):
        call = ctx.rot.get(key)
        if call and tool_failed(transcript, call["id"]):
            del ctx.rot[key]


# ---------------------------------------------------------------- lineage

def new_lineage(ctx: ledger.Ctx, role: str, cwd=None, auto: bool = False) -> str:
    base = ledger.lineage_base(cwd)
    stem, number = ledger.slug(role), 1
    while True:
        name = stem if number == 1 else f"{stem}-{number}"
        try:
            (base / name).mkdir(parents=True)
            break
        except FileExistsError:
            number += 1
    folder = base / name
    (folder / "charter.md").write_text(CHARTER_STUB.format(role=role), encoding="utf-8")
    ctx.join(folder, {"id": name, "role": role, "auto": auto, "seq": 1, "holder": ctx.sid, "holders": [ctx.sid]})
    return name


def handover_path(ctx: ledger.Ctx, seq: int) -> Path:
    return ctx.ldir / f"{seq:03}-handover.md"


def sections(text: str) -> dict:
    parts = re.split(r"(?m)^## +(.+?)[ \t]*$", text)
    return {parts[i]: parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def git_state(cwd, ignore=None) -> dict:
    root = h.git_root(cwd)
    if not root:
        return {"branch": None, "head": None, "dirty": [], "worktrees": []}
    status = (risk.git(root, "status", "--porcelain") or "").splitlines()
    if ignore and risk.under(Path(os.path.realpath(ignore)), root):
        rel = Path(os.path.realpath(ignore)).relative_to(os.path.realpath(root)).parts[0]
        status = [line for line in status if not line[3:].startswith(rel)]
    return {"branch": (risk.git(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip() or None,
            "head": (risk.git(root, "rev-parse", "HEAD") or "").strip() or None,
            "dirty": status,
            "worktrees": (risk.git(root, "worktree", "list") or "").splitlines()}


def scan_transcript(path) -> dict:
    """Whole-file read for the snapshot command. Hooks use the bounded tail instead."""
    prompts, files, pending, timers, compactions = [], [], {}, [], 0
    try:
        handle = open(path, encoding="utf-8", errors="replace")
    except (OSError, TypeError):
        handle = None
    with handle or open(os.devnull, encoding="utf-8") as lines:
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            if entry.get("type") == "system" and entry.get("subtype") == "compact_boundary":
                compactions += 1
            if entry.get("isSidechain"):
                continue
            content = (entry.get("message") or {}).get("content")
            blocks = content if isinstance(content, list) else []
            if entry.get("type") == "assistant":
                for block in blocks:
                    if block.get("type") != "tool_use":
                        continue
                    name, given = block.get("name", ""), block.get("input") or {}
                    if name in WRITE_TOOLS and given.get("file_path"):
                        files = [f for f in files if f != given["file_path"]] + [given["file_path"]]
                    if name in ("Agent", "Task"):
                        pending[block.get("id")] = str(given.get("description", name))
                    if name in risk.TIMER_TOOLS or "scheduled-tasks" in name:
                        timers.append(f"{name}: {str(given.get('reason') or given.get('description') or '')[:80]}")
            elif entry.get("type") == "user":
                for block in blocks:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        pending.pop(block.get("tool_use_id"), None)
                if entry.get("isMeta") or entry.get("isCompactSummary"):
                    continue
                text = content if isinstance(content, str) else "\n".join(
                    b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
                if text.strip() and not text.lstrip().startswith("<"):
                    prompts = (prompts + [text])[-10:]
    return {"prompts": prompts, "files": files[-50:], "spawns": list(pending.values())[-20:],
            "timers": timers[-20:], "compactions": compactions}


def bullet(items, limit: int = 50) -> str:
    items = [str(i) for i in items]
    if not items:
        return "  none"
    more = [f"  and {len(items) - limit} more"] if len(items) > limit else []
    return "\n".join([f"  {item}" for item in items[:limit]] + more)


def mechanical(ctx: ledger.Ctx, repo: dict, scan: dict, tokens, window, charter_sha: str) -> str:
    scope = ctx.scope
    used = f"{tokens} of {window}" if tokens else "unknown"
    afk = scope.get("afk")
    away = f"until {dt.datetime.fromtimestamp(afk['until']):%H:%M}" if ledger.afk_active(scope) else "off"
    decided = [f"{r['id']} T{r['tier']} {r['decision']}" for r in ledger.decisions(ctx) if not r.get("reported")]
    waiting = [f"{r['id']} [{r['state']}] {r['question']}" for r in ledger.parked(ctx) if r.get("state") != "answered"]
    background = [str(t)[:120] for t in ctx.session.get("background", [])]
    contract = scope.get("contract") or {}
    lines = [
        f"- session: {ctx.sid}", f"- sequence: {ctx.lineage['seq']}", *focus.snapshot_lines(scope),
        f"- context tokens: {used}",
        f"- compactions: {scan['compactions']}", f"- charter sha256: {charter_sha}",
        f"- branch: {repo['branch']}", f"- HEAD: {repo['head']}", "- dirty files:", bullet(repo["dirty"]),
        "- worktrees:", bullet(repo["worktrees"], 20), "- outstanding spawns and timers:",
        bullet(scan["spawns"] + scan["timers"] + background, 20), "- files touched:", bullet(scan["files"]),
        f"- upper mode: {'on' if scope.get('upper') else 'off'}", f"- AFK: {away}",
        f"- gates: {scope.get('bypass') or 'by project'}",
        f"- intent contract: {contract.get('restate') or 'none'}"
        + (f" ({'confirmed' if contract.get('confirmed') else 'not confirmed'})" if contract else ""),
        "- open decisions:", bullet(decided, 30), "- parked items:", bullet(waiting, 30),
        "", "Last user prompts, oldest first:"]
    for number, prompt in enumerate(scan["prompts"], 1):
        cut = prompt[:1500] + (" [cut]" if len(prompt) > 1500 else "")
        lines.append(f"{number}. " + cut.replace("\n", "\n   ").replace("## ", "# "))
    return "\n".join(lines)


def snapshot(ctx: ledger.Ctx) -> Path:
    cwd = ctx.session.get("cwd") or os.getcwd()
    if not ctx.ldir:
        new_lineage(ctx, f"session {ctx.sid[:8]}", cwd, auto=True)
    if ctx.lineage.get("holder") != ctx.sid:
        raise ValueError(f"session {ctx.sid} is not the holder of lineage {ctx.lineage['id']}")
    charter = ctx.ldir / "charter.md"
    if not charter.is_file():
        charter.write_text(CHARTER_STUB.format(role=ctx.lineage.get("role", "session")), encoding="utf-8")
    cfg = h.table("rotation", cwd)
    repo = git_state(cwd, ctx.ldir)
    scan = scan_transcript(ctx.session.get("transcript"))
    sha = digest(read_text(charter))
    tokens, model = context_usage(ctx.session.get("transcript"))
    block = (f"{MARK_OPEN}\n"
             + mechanical(ctx, repo, scan, tokens, window_size(ctx, {}, cfg, model), sha)
             + f"\n{MARK_CLOSE}")
    seq = ctx.lineage["seq"]
    path = handover_path(ctx, seq)
    text = read_text(path)
    if MARK_OPEN in text and MARK_CLOSE in text:
        text = text[:text.index(MARK_OPEN)] + block + text[text.index(MARK_CLOSE) + len(MARK_CLOSE):]
    elif text:
        text = f"## Mechanical\n{block}\n\n{text}"
    else:
        text = HANDOVER_STUB.format(seq=seq, lineage=ctx.lineage["id"], block=block)
    path.write_text(text, encoding="utf-8")
    ctx.lineage["snapshot"] = {**repo, "seq": seq, "ts": time.time(), "charter_sha": sha, "cwd": str(cwd)}
    return path


def read_first(charter: str, cwd) -> list[Path]:
    body = sections(charter).get("Read first", "")
    names = re.findall(r"(?m)^\s*(?:[-*]|\d+[.)])\s+`?([^`\n]+?)`?\s*$", body)
    return [risk.resolve(n, Path(cwd)) for n in names if n.strip().lower() != "none"]


def claim_problems(body: str) -> tuple[list[str], int]:
    """A claim ends in `Verified by <evidence>.` or `Carried from <source>.`, so it reads as prose."""
    problems, carried = [], 0
    for line in re.findall(r"(?m)^\s*(?:[-*]|\d+[.)])\s+(.+)$", body):
        plain = line.replace("*", "").strip()
        if re.search(r"\bcarried from\b|\Acarried\b", plain, re.I):
            carried += 1
            if not re.search(r"\bcarried from\s+\S|source:\s*\S", plain, re.I):
                problems.append(f"carried claim without source: {plain[:60]}")
        elif re.search(r"\bverified\b", plain, re.I):
            if not re.search(r"\bverified (?:by|with|in)\s+\S|evidence:\s*\S", plain, re.I):
                problems.append(f"verified claim without evidence: {plain[:60]}")
        elif plain.lower().rstrip(".") != "none":
            problems.append(f"claim is neither verified nor carried: {plain[:60]}")
    return problems, carried


def check(ctx: ledger.Ctx) -> list[str]:
    """Defects of the handover this session is writing. Empty means it can be handed over."""
    snap = ctx.lineage.get("snapshot") if ctx.ldir else None
    if not snap or snap.get("seq") != ctx.lineage.get("seq"):
        return ["run rotate snapshot first"]
    problems = []
    text = read_text(handover_path(ctx, ctx.lineage["seq"]))
    parts = sections(text)
    for name in HANDOVER_SECTIONS:
        if not parts.get(name):
            problems.append(f"section '{name}' is missing or empty")
        elif name != "Mechanical" and PLACEHOLDER_RE.search(parts[name]):
            problems.append(f"section '{name}' still holds a placeholder")
    if MARK_OPEN not in text or MARK_CLOSE not in text:
        problems.append("the mechanical block was removed: run snapshot again")
    if time.time() - snap.get("ts", 0) > SNAPSHOT_MAX_AGE:
        problems.append("snapshot is older than 30 minutes: run snapshot again")
    cwd = snap.get("cwd") or os.getcwd()
    if git_state(cwd)["head"] != snap.get("head"):
        problems.append("HEAD moved since the snapshot: run snapshot again")
    charter = read_text(ctx.ldir / "charter.md")
    if digest(charter) != snap.get("charter_sha"):
        problems.append("charter changed since the snapshot: run snapshot again")
    if not charter or PLACEHOLDER_RE.search(charter):
        problems.append("charter.md still holds a placeholder")
    if len(charter) > CHARTER_MAX:
        problems.append(f"charter.md is over {CHARTER_MAX} characters")
    problems += [f"Read first path does not exist: {p}" for p in read_first(charter, cwd) if not p.exists()]
    found, carried = claim_problems(parts.get("Claims", ""))
    problems += found
    steps_given = len(ITEM_RE.findall(parts.get("Verify first", "")))
    if steps_given < carried:
        problems.append(f"{carried} carried claim(s) but {steps_given} verify step(s)")
    return problems


# ---------------------------------------------------------------- takeover and verify

def receipt_path(ctx: ledger.Ctx) -> Path:
    return ctx.ldir / f"{ctx.rot['verifying']:03}-receipt.md"


def injection(ctx: ledger.Ctx) -> str:
    """Charter verbatim, the verify steps, then as much of the mechanical block as fits."""
    charter = read_text(ctx.ldir / "charter.md")
    seq = ctx.rot.get("verifying")
    head = f"[harness rotation: lineage {ctx.lineage['id']}."
    if ctx.rot.get("stage") != "verifying" or not seq:
        return f"{head} Charter re-injected.]\n\n{charter}"[:INJECT_MAX]
    path = handover_path(ctx, seq)
    parts = sections(read_text(path))
    head += (f" Takeover of handover {seq:03}. Stage verifying: spawn, write, message, timer and session-start "
             f"tools are denied. Read {path.as_posix()} and each Read first path with the Read tool, run the Verify "
             f"first steps, write one numbered result per step to {receipt_path(ctx).as_posix()} with the Write "
             f"tool, then run "
             f"{ctl()} rotate verify --session {ctx.sid}]")
    text = "\n\n".join([head, "# Charter (verbatim)\n\n" + charter,
                        "## Verify first\n\n" + parts.get("Verify first", "none")])
    block = parts.get("Mechanical", "").replace(MARK_OPEN, "").replace(MARK_CLOSE, "").strip()
    room = INJECT_MAX - len(text) - 120
    if room > 0 and block:
        cut = block if len(block) <= room else block[:room] + "\n[cut; the handover file holds the rest]"
        text += "\n\n## Mechanical\n\n" + cut
    return text[:INJECT_MAX]


def takeover(ctx: ledger.Ctx, lineage: str, data: dict, cfg: dict) -> str:
    refused = f"[harness rotation: takeover of '{lineage}' refused:"
    folder = ledger.lineage_base(data.get("cwd")) / lineage
    current = h.read_json(folder / ledger.STATE_FILE, {}) or {}
    if not current:
        return f"{refused} no such lineage here.]"
    if current.get("holder") == ctx.sid:
        return f"[harness rotation: this session already holds lineage {lineage}.]"
    seq = current.get("seq", 1)
    if (current.get("snapshot") or {}).get("seq") != seq or not (folder / f"{seq:03}-handover.md").is_file():
        reason = "already claimed by another session." if (folder / f"claim-{seq - 1:03}").exists() \
            else "no handover is waiting."
        return f"{refused} {reason}]"
    tokens, model = context_usage(data.get("transcript_path"))
    if current.get("window"):
        ctx.session.setdefault("window", int(current["window"]))
    tokens = tokens or 0
    first_warn = min(cfg["warn_pcts"] or [CEILING_PCT])
    if tokens >= window_size(ctx, data, cfg, model) * first_warn / 100:
        return f"{refused} this session already holds {tokens} tokens of context, so it is a fork.]"
    try:
        handle = os.open(folder / f"claim-{seq:03}", os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return f"{refused} already claimed by another session.]"
    with os.fdopen(handle, "w", encoding="utf-8") as claim:
        claim.write(ctx.sid)
    predecessor = current.get("snapshot")
    current.update(holder=ctx.sid, holders=current.get("holders", []) + [ctx.sid], seq=seq + 1)
    ctx.session.pop("scope", None)
    ctx.join(folder, current)
    ctx.rot.update(stage="verifying", verifying=seq, reads=[], verify_failures=0, predecessor=predecessor)
    text = injection(ctx)
    return f"{upper_line(cfg)}\n{text}" if ctx.scope.get("upper") else text


def verify(ctx: ledger.Ctx) -> tuple[bool, list[str]]:
    """Whether the gate opens, and the lines to print."""
    rot = ctx.rot
    if rot.get("stage") != "verifying":
        return True, ["nothing to verify"]
    snap = rot.get("predecessor") or {}
    cwd = snap.get("cwd") or ctx.session.get("cwd") or os.getcwd()
    path = handover_path(ctx, rot["verifying"])
    charter = read_text(ctx.ldir / "charter.md")
    reads = set(rot.get("reads", []))
    problems = [f"not read yet: {p}" for p in [risk.resolve(str(path), Path(cwd)), *read_first(charter, cwd)]
                if str(p) not in reads]
    wanted = len(ITEM_RE.findall(sections(read_text(path)).get("Verify first", "")))
    given = len(ITEM_RE.findall(read_text(receipt_path(ctx))))
    if given < wanted:
        problems.append(f"{receipt_path(ctx).name} holds {given} result(s) for {wanted} verify step(s)")
    now = git_state(cwd, ctx.ldir)
    drift = [f"drift: {name} was {snap.get(name)} and is {now[name]}" for name in ("branch", "head", "dirty")
             if now[name] != snap.get(name)]
    if digest(charter) != snap.get("charter_sha"):
        drift.append("drift: charter.md changed since the handover")
    drift = drift or ["no mechanical drift"]
    if not problems:
        rot.pop("stage")
        return True, ["verify passed, the gate is open", *drift]
    rot["verify_failures"] = rot.get("verify_failures", 0) + 1
    if rot["verify_failures"] >= VERIFY_ATTEMPTS:
        rot.pop("stage")
        return True, [f"verify failed {VERIFY_ATTEMPTS} times. The gate opens. Tell the user what is unverified.",
                      *problems, *drift]
    return False, [f"verify failed ({rot['verify_failures']}/{VERIFY_ATTEMPTS})", *problems, *drift]


# ---------------------------------------------------------------- stop

def stop_block(ctx: ledger.Ctx, data: dict, cfg: dict) -> str:
    """The autorotate push: a reason to continue, at most twice per turn, or empty to let the turn end.
    It ends the turn after the clear call, and while background work is outstanding."""
    rot = ctx.rot
    forget_failed(ctx, data.get("transcript_path"))
    if rot.get("yielded") or rot.get("clearing") or handed_over(ctx):
        return ""
    st = state(ctx, data, cfg)
    running = [t for t in data.get("background_tasks") or []
               if not (isinstance(t, dict) and t.get("status") in ("completed", "failed", "killed", "stopped"))]
    if not st["blocked"] or running:
        return ""
    reply = str(data.get("last_assistant_message") or "")
    if ctx.ldir and has_takeover_line(reply, ctx.lineage["id"]) and not check(ctx):
        rot["yielded"] = True
        return ""
    if not data.get("stop_hook_active"):
        rot["continuations"] = 0
    if rot.get("continuations", 0) >= STOP_CONTINUATIONS:
        return ""
    rot["continuations"] = rot.get("continuations", 0) + 1
    return blocked_reason(ctx, st)
