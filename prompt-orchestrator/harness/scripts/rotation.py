"""Context rotation: the sensor, the thresholds, the lineage folder, the handover and the takeover.

Warnings print once at `warn_pcts`. At `block_pct` the hooks push the session to rotate. No tool is
denied, no start is refused and the old chat stays usable. The harness adds the takeover line, the
handover and the next name to the successor start. A window size no hook reported is assumed from the
model.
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
import successor

CEILING_PCT = 75
HAIKU_WINDOW, DEFAULT_WINDOW = 200_000, 1_000_000  # assumed when no hook, cache or budget names one
CHARTER_MAX = 6000
SNAPSHOT_MAX_AGE = 30 * 60
INJECT_MAX = 9000
STOP_CONTINUATIONS = 2
PUSH_STEP = 5  # percentage points between two reminders past the block
ELSEWHERE_KEYS = ("host", "cwd", "environment", "preset", "repository")
SUCCESSOR_TITLE_RE = re.compile(r"orchestrat|successor|rotat|\blead\b", re.I)
HELPER_TITLE_RE = re.compile(r"\s*(?:builder|worker|reviewer|review)\b", re.I)
TAIL_SIZES = (512 * 1024, 4 * 1024 * 1024, 16 * 1024 * 1024)
MARK_OPEN, MARK_CLOSE = "<!-- harness:mechanical -->", "<!-- /harness:mechanical -->"
HANDOVER_SECTIONS = ("Mechanical", "Current plan", "What worked", "What failed", "In flight",
                     "Waiting on the user", "Claims", "Verify first")
PLACEHOLDER_RE = re.compile(r"(?m)^\s*(?:(?:[-*]|\d+[.)])\s*)?TODO\b")
ITEM_RE = re.compile(r"(?m)^\s*(?:\d+[.)]|[-*])\s+\S")
WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
SUCCESSOR_BACKGROUND = ("Context rotation under the harness rule. The takeover hook injects the charter and the "
                        "handover. Verify them before other work.")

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

## Current plan
TODO the goal, the plan and the next step

## What worked
TODO methods and commands that worked, or none

## What failed
TODO attempts that failed and the reason, or none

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
    if ctx.ldir and ctx.lineage.get("holder") not in (None, ctx.sid):
        return True
    return bool(ctx.rot.get("handed_over"))


def upper_line(cfg: dict) -> str:
    warns = " and ".join(str(w) for w in cfg["upper_warn_pcts"])
    return (f"[harness rotation: upper mode on. Warnings at {warns}, rotation at "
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
    return (f"[harness rotation: context {st['pct']:.0f}% of {st['window']} tokens. At {st['block']:.0f}% this "
            "session rotates. Finish the current step.]")


def enabled(ctx: ledger.Ctx, cwd) -> bool:
    """Rotation runs unless switched off, or the gates are off and the user chose to drop rotation too."""
    if not h.table("rotation", cwd)["enabled"]:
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


def fallback(ctx: ledger.Ctx) -> str:
    """What to call when the app refuses the direct start."""
    cwd = ctx.session.get("cwd")
    if successor.desktop() and successor.ready(cwd, ctx.session.get("permission_mode", "")):
        return (f"call {successor.RUN_TOOL} with taskId \"{successor.task_id(cwd)}\". The run is a new session "
                "that takes over with no click.")
    line = takeover_line(ctx.lineage["id"]) if ctx.ldir else "the takeover line snapshot prints"
    return f"end your reply with `{line}` on its own line."


def steps(ctx: ledger.Ctx) -> str:
    folder = ctx.ldir.as_posix() if ctx.ldir else "the folder snapshot prints"
    title = successor.next_title(successor.current_title(ctx.sid)) or "the next orchestrator name"
    return (f"Rotate now, without asking. The chat stays, so do not clear or archive this session.\n"
            f"1. {ctl()} rotate snapshot --session {ctx.sid}\n"
            f"2. Fill charter.md and the handover file in {folder} with the current plan, what worked, what "
            "failed, the user's orders and the work method. Write short sentences that name the subject, and keep "
            "a colon for the end of a line.\n"
            "3. Call mcp__ccd_session__start_session (load the tool with ToolSearch) with initiation "
            f"\"user_asked\", context \"fresh\", use_worktree false, title \"{title}\", prompt your own brief "
            f"and background \"{SUCCESSOR_BACKGROUND}\" The harness adds the takeover line and the handover.\n"
            "4. Call mcp__ccd_session_mgmt__detach_session with the new session id, so a stop of this chat leaves "
            "the successor running.\n"
            f"If the app refuses the start because no user message started this turn, {fallback(ctx)}")


def blocked_reason(ctx: ledger.Ctx, st: dict | None) -> str:
    if st and st["pct"] is not None and st["pct"] >= st["block"] > 0:
        head = f"harness rotation: context {st['pct']:.0f}% reached the {st['block']:.0f}% rotation point."
    else:
        head = "harness rotation: rotation was requested for this session."
    return f"{head}\n{steps(ctx)}"


def push_line(ctx: ledger.Ctx, st: dict) -> str:
    """The reminder between tool calls past the rotation point, repeated after PUSH_STEP more points."""
    pct, last = st["pct"] or 0, ctx.rot.get("pushed")
    if handed_over(ctx) or (last is not None and pct < last + PUSH_STEP):
        return ""
    ctx.rot["pushed"] = pct
    return f"[{blocked_reason(ctx, st)}]"


def is_successor_start(tool: str, tool_input: dict, cfg: dict, ctx: ledger.Ctx, due: bool) -> bool:
    """A start of the next orchestrator, known by the takeover line or by the title."""
    prompt = str(tool_input.get("prompt", ""))
    if tool not in cfg["takeover_gate_tools"] or tool_input.get("proposal_id") or not prompt:
        return False
    if any(tool_input.get(k) for k in ELSEWHERE_KEYS) or tool_input.get("context") == "fork" \
            or tool_input.get("target") not in (None, "local"):
        return False
    if "harness takeover:" in prompt:  # a line for another lineage is a takeover the user arranged
        return bool(ctx.ldir) and has_takeover_line(prompt, ctx.lineage["id"])
    title = str(tool_input.get("title", ""))
    if successor.follows(successor.current_title(ctx.sid), title):
        return True
    return due and bool(SUCCESSOR_TITLE_RE.search(title)) and not HELPER_TITLE_RE.match(title)


def starts_now(tool_input: dict) -> bool:
    """`user_asked` starts at once. A proposal waits for the user's click."""
    return tool_input.get("initiation") in (None, "user_asked")


def hand_over(ctx: ledger.Ctx) -> None:
    """Snapshot the lineage for a successor, creating the lineage or taking the lineage back."""
    if ctx.ldir:
        ctx.lineage["holder"] = ctx.sid
    snapshot(ctx)


def attach(ctx: ledger.Ctx, tool_input: dict) -> dict:
    """The start input with the takeover line and the next name. The model's brief is kept."""
    hand_over(ctx)
    given = dict(tool_input)
    if not has_takeover_line(str(given.get("prompt", "")), ctx.lineage["id"]):
        given["prompt"] = f"{takeover_line(ctx.lineage['id'])}\n\n{given.get('prompt', '')}"
    if ctx.lineage.get("title"):
        given["title"] = ctx.lineage["title"]
    return given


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
        f"- previous transcript: {ctx.session.get('transcript') or 'unknown'}",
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
    named = successor.next_title(successor.current_title(ctx.sid))
    ctx.lineage.pop("title", None)
    if named:
        ctx.lineage["title"] = named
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


# ---------------------------------------------------------------- takeover

def injection(ctx: ledger.Ctx) -> str:
    """Charter verbatim, the handover sections, then as much of the mechanical block as fits."""
    charter = read_text(ctx.ldir / "charter.md")
    seq = ctx.rot.get("taken")
    head = f"[harness rotation: lineage {ctx.lineage['id']}."
    if not seq:
        return f"{head} Charter re-injected.]\n\n{charter}"[:INJECT_MAX]
    path = handover_path(ctx, seq)
    parts = sections(read_text(path))
    if ctx.lineage.get("title"):
        head += f" Set this session's title to '{ctx.lineage['title']}' with set_session_title."
    head += (f" You take over from handover {seq:03} at {path.as_posix()}. Read the handover file and the Read "
             "first paths, check the carried claims, then continue the plan. The previous transcript named below "
             "holds the full history. Where another session started you, call detach_session with 'self'.]")
    body = "\n\n".join(f"## {name}\n\n{parts[name]}" for name in HANDOVER_SECTIONS[1:] if parts.get(name))
    block = parts.get("Mechanical", "").replace(MARK_OPEN, "").replace(MARK_CLOSE, "").strip()
    previous = re.search(r"(?m)^- previous transcript: .*$", block)
    text = "\n\n".join(p for p in (head, previous.group(0) if previous else "",
                                    "# Charter (verbatim)\n\n" + charter, body) if p)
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
    current.update(holder=ctx.sid, holders=current.get("holders", []) + [ctx.sid], seq=seq + 1)
    ctx.session.pop("scope", None)
    ctx.join(folder, current)
    ctx.rot["taken"] = seq
    text = injection(ctx)
    return f"{upper_line(cfg)}\n{text}" if ctx.scope.get("upper") else text


# ---------------------------------------------------------------- stop

def forget_failed_start(ctx: ledger.Ctx, transcript) -> None:
    rot = ctx.rot
    if rot.get("start_id") and tool_failed(transcript, rot["start_id"]):
        for key in ("start_id", "handed_over"):
            rot.pop(key, None)


def stop_block(ctx: ledger.Ctx, data: dict, cfg: dict) -> str:
    """The autorotate push: a reason to continue, at most twice per turn, or empty to let the turn end."""
    rot = ctx.rot
    forget_failed_start(ctx, data.get("transcript_path"))
    if rot.get("yielded") or handed_over(ctx):
        return ""
    st = state(ctx, data, cfg)
    if not st["blocked"]:
        return ""
    if ctx.ldir and has_takeover_line(str(data.get("last_assistant_message") or ""), ctx.lineage["id"]):
        rot["yielded"] = True
        return ""
    if not data.get("stop_hook_active"):
        rot["continuations"] = 0
    if rot.get("continuations", 0) >= STOP_CONTINUATIONS:
        return ""
    rot["continuations"] = rot.get("continuations", 0) + 1
    return blocked_reason(ctx, st)
