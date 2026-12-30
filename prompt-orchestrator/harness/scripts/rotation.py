"""Context rotation: the hooks notice the context size and tell the session to rotate. Nothing else.

The session rotates the way an orchestrator does by hand. The session writes the brief and starts the
next session with `start_session`. No hook denies or checks that start, and the old chat stays as it is.
One field is filled in: the model the user chose for orchestrators. A window size no hook reported is
assumed from the model.
"""
from __future__ import annotations

import contextlib
import json
import os
import re

import harness_lib as h
import ledger

CEILING_PCT = 75
HAIKU_WINDOW, DEFAULT_WINDOW = 200_000, 1_000_000  # assumed when no hook, cache or budget names one
REPEAT_STEP = 5  # percentage points between two notices past the rotation point
STANDBY_PCT = 30  # from here a coordinating session is told to keep an idle successor ready
LEAD_PCT = 50  # from here a team lead gets a waiting successor on the user's next message
TAIL_SIZES = (512 * 1024, 4 * 1024 * 1024, 16 * 1024 * 1024)
HOW = ("Rotate now, without asking. Hand over the way an orchestrator does by hand. First, write a handover file in "
       "your shared notes folder, or in the ignored folder of the project. Put in the file the live state, the running "
       "sessions with their ids and the timers to create again, 8 KB at most. The successor reads ignore/ledger/LEDGER.md "
       "for the user's rules, the open demands, the plan and the decisions, so add a missing line to the ledger and do "
       "not copy the ledger. In a project without that ledger, the file also holds the user's state, the standing "
       "orders and permissions, the plan, the work queue, the open items, what worked and what failed. Second, get the "
       "successor. If an idle successor of yours is waiting, send the successor the handover path and your session id "
       "with SendMessage, which works on every kind of turn. Without a waiting successor, "
       "call mcp__ccd_session__start_session with initiation \"user_asked\", context \"fresh\", use_worktree false "
       "and the next name (\"Orchestrator 16\" follows \"Orchestrator 15\"). The brief names the new session, "
       "tells the new session to read the ledger and the handover file and no other file first, and gives your session "
       "id. Third, call "
       "detach_session with the new session id, and delete your own timers. An orchestrator also sends each team lead "
       "it started the new session id and then calls detach_session on that lead, because the app wakes this chat at "
       "each turn end of a lead that is still linked. Keep this chat. The app refuses a start "
       "on a turn the user did not type. After a refusal, a session with a parent sends the parent the handover path "
       "and asks for a successor. A session without a parent keeps working and starts the successor on the next "
       "message from the user. If you already started the successor, ignore this notice.")
STANDBY = ("[harness rotation: the app starts a session only on a turn the user typed. If the user typed this message "
           "and no idle successor of yours is waiting, start one now. Call mcp__ccd_session__start_session with "
           "initiation \"user_asked\", context \"fresh\" and use_worktree false. The title is the next name under your "
           "own naming convention (\"Orchestrator 16\" follows \"Orchestrator 15\"). The brief tells the successor to "
           "reply ready, end the turn and take over when your handover message arrives. Then call detach_session on "
           "the successor and write its id in your notes. At rotation, send the successor the handover with "
           "SendMessage.]")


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

def seen_tool(ctx: ledger.Ctx, tool: str, tool_input: dict) -> None:
    """Remember a session that starts sessions or messages them, an orchestrator or a lead, and what it detached.
    The app's own record keeps the starter after a detach."""
    target = str(tool_input.get("to") or tool_input.get("session_id") or "")
    if tool == "mcp__ccd_session_mgmt__detach_session" and target not in ctx.session.setdefault("detached", []):
        ctx.session["detached"].append(target)
    if tool == "mcp__ccd_session__start_session" or (
            tool in ("SendMessage", "mcp__ccd_session_mgmt__send_message") and target.startswith("local_")):
        ctx.session["coordinates"] = True


ORCHESTRATOR_RE = re.compile(r"\borchestrator\s*\d+", re.I)


def orchestrator_model(ctx: ledger.Ctx, cwd) -> str:
    """The model for orchestrators: the user's setting, else the plan profile's. Empty means no choice."""
    chosen = h.table("rotation", cwd)["orchestrator_model"]
    if chosen != "profile":
        return chosen
    return str(h.resolve_profile("claude", cwd, ctx.session)[0].get("orchestrator_model", ""))


def successor(ctx: ledger.Ctx, data: dict, tool_input: dict) -> tuple[dict | None, str]:
    """(new input, note) for a start of an orchestrator. The app ignores a model above the starter's own at a
    start, so a lower starter also gets the order to switch the new session."""
    model = orchestrator_model(ctx, data.get("cwd"))
    if not model or data.get("agent_id") or not ORCHESTRATOR_RE.search(str(tool_input.get("title") or "")):
        return None, ""
    filled = None if tool_input.get("context") == "fork" else {**tool_input, "model": model}
    own = context_usage(data.get("transcript_path") or ctx.session.get("transcript"))[1]
    if own.startswith(model):
        return filled, ""
    return filled, (f"[harness model: the user chose {model} for orchestrators, and the app ignores a model above "
                    "your own at a start. After this start, call mcp__ccd_session_mgmt__set_session_model with the "
                    f"new session id and the model {model}.]")


def typed(prompt: str) -> bool:
    """Whether a prompt can be the user's own words. A session message, a finish note or a task note is not.
    A timer prompt has no wrapper and passes, so STANDBY tells the model to check."""
    if "<cross-session-message" in prompt or "<task-notification" in prompt:
        return False
    return bool(h.own_words(prompt).strip())

def lead_standbys(data: dict, cfg: dict) -> str:
    """For an orchestrator on a typed message: the team leads near rotation that have no waiting successor.
    A lead gets no typed turn of its own, and the app starts a session on no other turn."""
    import history
    import resources
    import sprint
    if "orchestrator" not in sprint.title_of(data.get("transcript_path")).lower():
        return ""
    found = sprint.settings(data.get("cwd")) or {"leads": sprint.DEFAULT_LEADS}
    spares = {resources.line_of(r.get("title", "")) for r in history.app_sessions() if resources.waiting_standby(r)}
    near = []
    for lead in sprint.team(data, found):
        tokens, model = context_usage(lead["transcript"])
        if not tokens or resources.line_of(lead["title"]) in spares:
            continue
        pct = 100 * tokens / window_size(ledger.Ctx(lead["sid"]), {}, cfg, model)
        if pct >= LEAD_PCT:
            near.append(f"{lead['title']} ({pct:.0f}%)")
    if not near:
        return ""
    return (f"[harness rotation: these team leads are past {LEAD_PCT}% of their window and have no waiting "
            f"successor: {'; '.join(near)}. The user typed this message, so start one for each now with "
            "start_session, titled with the lead's next name and \"(standby)\". The brief says to reply ready and "
            "wait for the handover. Then tell each lead the successor's id.]")


def levels(cfg: dict) -> tuple[list, float]:
    """Warning percentages and the rotation point."""
    point = cfg["block_pct"] if cfg["block_pct"] > 0 else h.GOVERNANCE["rotation"]["block_pct"]
    point = min(point, CEILING_PCT)
    return sorted({w for w in cfg["warn_pcts"] if isinstance(w, (int, float)) and 0 < w < point}), point


def notice(ctx: ledger.Ctx, data: dict, cfg: dict, where: str) -> str:
    """The text for one hook (`tool`, `prompt` or `stop`), or empty. A warning prints once. Past the
    rotation point each hook speaks once, and again after REPEAT_STEP more points. In a session that works with
    other sessions, typed messages count apart, so an automated turn does not use up the user's notice."""
    tokens, model = context_usage(data.get("transcript_path") or ctx.session.get("transcript"))
    if not tokens:
        return ""
    window = window_size(ctx, data, cfg, model)
    pct = 100 * tokens / window
    warns, point = levels(cfg)
    rot = ctx.rot
    lead = where == "prompt" and ctx.session.get("coordinates") and typed(str(data.get("prompt") or ""))
    size = f"context {pct:.0f}% of {window} tokens"
    if pct >= point:
        hook = "typed" if lead else where
        last = rot.get(hook)
        if last is not None and pct < last + REPEAT_STEP:
            return ""
        rot[hook] = pct
        return f"[harness rotation: {size}, past the rotation point of {point:.0f}%. {HOW}]"
    standby = STANDBY if lead and pct >= STANDBY_PCT and ledger.news(ctx.session, "standby", STANDBY) else ""
    if lead:
        with contextlib.suppress(Exception):  # the team list never costs the session its own notice
            near = lead_standbys(data, cfg)
            if near and ledger.news(ctx.session, "lead standbys", re.sub(r"\d+%", "", near)):
                standby = "\n".join(part for part in (standby, near) if part)
    if pct < (warns[0] if warns else point):
        rot.clear()
        return standby
    due = [w for w in warns if pct >= w and w not in rot.get("warned", [])]
    if where == "stop" or not due:
        return standby
    rot["warned"] = rot.get("warned", []) + due
    warning = f"[harness rotation: {size}. At {point:.0f}% this session rotates. Finish the current step.]"
    return "\n".join(line for line in (warning, standby) if line)
