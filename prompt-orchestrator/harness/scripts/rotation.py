"""Context rotation: the hooks notice the context size and tell the session to rotate. Nothing else.

The session rotates the way an orchestrator does by hand. The session writes the brief and starts the
next session with `start_session`. No hook denies, rewrites or checks that start, and the old chat
stays as it is. A window size no hook reported is assumed from the model.
"""
from __future__ import annotations

import json
import os

import harness_lib as h
import ledger

CEILING_PCT = 75
HAIKU_WINDOW, DEFAULT_WINDOW = 200_000, 1_000_000  # assumed when no hook, cache or budget names one
REPEAT_STEP = 5  # percentage points between two notices past the rotation point
TAIL_SIZES = (512 * 1024, 4 * 1024 * 1024, 16 * 1024 * 1024)
HOW = ("Rotate now, without asking. Hand over the way an orchestrator does by hand. First, write a handover file in "
       "your shared notes folder, or in the ignored folder of the project. Put in the file the user's state, the "
       "standing orders and permissions, the live state, the current plan, the work queue, the running sessions "
       "with their ids, the open items, the timers to create again, what worked, what failed and the work method. "
       "Second, call mcp__ccd_session__start_session with initiation \"user_asked\", context \"fresh\", "
       "use_worktree false and the next name (\"Orchestrator 16\" follows \"Orchestrator 15\"). The brief names "
       "the new session, tells the new session to read the handover file first, and gives your session id. Third, "
       "call detach_session with the new session id, and delete your own timers. Keep this chat. If the app "
       "refuses the start because no user message started this turn, keep working and start the successor on the "
       "next message from the user. If you already started the successor, ignore this notice.")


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


def window_size(ctx: ledger.Ctx, data: dict, cfg: dict, model: str = "") -> int:
    """Hook input, else the size cached from a hook or the status line, else the user's budget, else
    the smallest window the model is sold with."""
    size = (data.get("context_window") or {}).get("context_window_size")
    if isinstance(size, int) and size > 0:
        ctx.session["window"] = size
        return size
    named = f"{model} {data.get('model') or ''}".lower()
    return int(ctx.session.get("window") or cfg["budget_tokens"]
               or (HAIKU_WINDOW if "haiku" in named else DEFAULT_WINDOW))


def enabled(ctx: ledger.Ctx, cwd) -> bool:
    """Notices run unless switched off, or the gates are off and the user chose to drop rotation too."""
    if not h.table("rotation", cwd)["enabled"]:
        return False
    return h.table("bypass", cwd)["off_keeps_rotation"] or not ledger.gates_skipped(ctx, cwd)


# ---------------------------------------------------------------- the notice

def levels(cfg: dict) -> tuple[list, float]:
    """Warning percentages and the rotation point."""
    point = cfg["block_pct"] if cfg["block_pct"] > 0 else h.GOVERNANCE["rotation"]["block_pct"]
    point = min(point, CEILING_PCT)
    return sorted({w for w in cfg["warn_pcts"] if isinstance(w, (int, float)) and 0 < w < point}), point


def notice(ctx: ledger.Ctx, data: dict, cfg: dict, where: str) -> str:
    """The text for one hook (`tool`, `prompt` or `stop`), or empty. A warning prints once. Past the
    rotation point each hook speaks once, and again after REPEAT_STEP more points."""
    tokens, model = context_usage(data.get("transcript_path") or ctx.session.get("transcript"))
    if not tokens:
        return ""
    window = window_size(ctx, data, cfg, model)
    pct = 100 * tokens / window
    warns, point = levels(cfg)
    rot = ctx.rot
    if pct < (warns[0] if warns else point):
        rot.clear()
        return ""
    size = f"context {pct:.0f}% of {window} tokens"
    if pct >= point:
        last = rot.get(where)
        if last is not None and pct < last + REPEAT_STEP:
            return ""
        rot[where] = pct
        return f"[harness rotation: {size}, past the rotation point of {point:.0f}%. {HOW}]"
    due = [w for w in warns if pct >= w and w not in rot.get("warned", [])]
    if where == "stop" or not due:
        return ""
    rot["warned"] = rot.get("warned", []) + due
    return f"[harness rotation: {size}. At {point:.0f}% this session rotates. Finish the current step.]"
