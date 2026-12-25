#!/usr/bin/env python3
"""PreToolUse hook on tool calls: rotation, and the few stops.

The agent gets the rights. Commits, pushes, merges, deploys, releases, host access, installs, service
restarts, messages and session starts run in each permission mode, for sessions and subagents.
The harness stops a short catastrophic list (catastrophe.py) and changes to its own state, config and
hook settings. Notable autonomous actions go into the decision table. The hook never widens the user's
permission rules, except for the harness's own housekeeping (housekeeping.py).
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import time
from pathlib import Path

import focus
import ask
import harness_lib as h
import housekeeping
import intent
import ledger
import risk
import rotation
import successor

SPAWN_TOOLS = ("Agent", "Task", "Workflow", "SendMessage")
CREATED_KEPT = 500
# The prompt hook reads these from a prompt as the user's own words, so model-written text must not carry one.
PHRASE_RE = re.compile(r"harness\s+(?:afk|rotate|intent|bypass)\s*:", re.I)
CLI_RE = re.compile(r"(?:^|[\s;&|(/\"'=])(?:claude|codex)(?=$|[\s\"';&|)<])")
CARRIER_TOOLS = (*SPAWN_TOOLS, "CronCreate", "ScheduleWakeup", "RemoteTrigger")
CARRIER_RE = re.compile(r"session|send|message|reply|task|schedul|answer|prompt|trigger")
# Actions that run without the intent contract. Intent is about what the work changes here.
FREE_ACTIONS = frozenset("commit git push merge deploy release remote-exec message spend session timer far "
                         "install service".split())
PROTECTED = "the harness's own state, config and hook settings are the user's to change"


def answer(decision: str, reason: str) -> dict:
    return {"permissionDecision": decision, "permissionDecisionReason": reason}


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from strings(item)


def carries_phrase(tool: str, tool_input: dict) -> bool:
    """Whether a call would put a user-only phrase into another prompt: a new session, a message, a timer."""
    command = tool_input.get("command")
    if isinstance(command, str):
        if not CLI_RE.search(command):
            return False
        texts = [command.replace('"', " ").replace("'", " ")]
    elif tool in CARRIER_TOOLS or (tool.startswith("mcp__") and CARRIER_RE.search(tool.split("__", 1)[1])):
        texts = strings(tool_input)
    else:
        return False
    return any(PHRASE_RE.search(h.own_words(text)) for text in texts)


def evaluate(ctx: ledger.Ctx, data: dict, tool: str, tool_input: dict, contract=None):
    cwd = data.get("cwd")
    rcfg = h.table("risk", cwd)
    return risk.evaluate(tool, tool_input, cwd, contract, home=ctx.session.get("home"),
                         created=ctx.session.get("created", []), lineage_dir=ctx.ldir,
                         lineage_base=ledger.lineage_base(cwd), unknown_tier=rcfg["unknown_bash_tier"],
                         rules=rcfg["rules"])


def verify_stage(ctx: ledger.Ctx, data: dict, tool: str, tool_input: dict) -> dict | None:
    """Between takeover and `rotate verify` the successor reads and checks. It edits and spawns after."""
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if tool == "Read" and path:
        real = str(risk.resolve(str(path), Path(data.get("cwd") or ".")))
        ctx.rot["reads"] = sorted({*ctx.rot.get("reads", []), real})
        return None
    if tool in rotation.WRITE_TOOLS and path and os.path.realpath(path) == os.path.realpath(rotation.receipt_path(ctx)):
        return None
    if tool not in (*rotation.WRITE_TOOLS, "Agent", "Task", "Workflow") \
            and not evaluate(ctx, data, tool, tool_input).writes:
        return None
    return answer("deny", "harness rotation: verify the handover before editing. Read the handover file and each Read "
                          f"first path, write the results to {rotation.receipt_path(ctx).as_posix()}, then run "
                          f"{rotation.ctl()} rotate verify --session {ctx.sid}")


def back_up(ctx: ledger.Ctx, verdict) -> None:
    """Copy the files a call is about to overwrite and git cannot bring back."""
    if not verdict.backup:
        return
    folder = h.state_dir() / "backups" / "files" / h.safe_name(ctx.sid)
    copies = []
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for source in verdict.backup:
            target = folder / f"{time.time_ns()}-{Path(source).name}"
            shutil.copyfile(source, target)
            os.chmod(target, 0o600)
            copies.append(target.as_posix())
    except OSError:
        verdict.note += " (no backup could be written)"
        return
    verdict.undo = "copy back from " + ", ".join(copies)


CLEAR_TOOL = "mcp__ccd_session_mgmt__clear_session"


def rotation_gate(ctx: ledger.Ctx, data: dict, tool: str, tool_input: dict, cfg: dict):
    """(answer or None, context line, whether the call is settled)."""
    rot = ctx.rot
    rotation.forget_failed_start(ctx, data.get("transcript_path"))
    st = rotation.state(ctx, data, cfg)
    if tool == CLEAR_TOOL and tool_input.get("session_id") == "self":
        return answer("deny", "harness: a session never clears its own chat. A rotation starts a successor session "
                      "and this chat stays for the user."), "", True
    if tool == successor.RUN_TOOL and tool_input.get("taskId") == successor.task_id(data.get("cwd")):
        problem = rotation.run_problem(ctx)
        if problem:
            return answer("deny", f"harness rotation: {problem}"), "", True
        successor.record(ctx.sid, ctx.lineage["id"], ctx.lineage["seq"], data.get("cwd"))
        rot.update(start_id=data.get("tool_use_id"), handed_over=True)
        rot.pop("proposed", None)
        return None, "", True
    if rotation.is_successor_start(tool, tool_input, cfg, ctx, st["blocked"] or rotation.handed_over(ctx)):
        problem = rotation.start_problem(ctx, tool_input)
        if problem:
            return answer("deny", f"harness rotation: {problem}"), "", True
        rot["start_id"] = data.get("tool_use_id")
        if rotation.starts_now(tool_input):
            rot["handed_over"] = True
        else:
            rot["proposed"] = True
            rot.pop("handed_over", None)
        if st["blocked"] and housekeeping.successor_start(ctx, tool_input):
            return answer("allow", "harness rotation: the successor start"), "", True
        return None, "", True
    if rotation.handed_over(ctx) or st["blocked"]:
        if rotation.allowed_when_blocked(tool, tool_input, ctx, cfg, data.get("cwd")):
            return None, "", False  # the stop list below still applies
        return answer("deny", rotation.blocked_reason(ctx, st)), "", True
    return None, rotation.warn_line(ctx, st), False


def intent_gate(ctx: ledger.Ctx, data: dict, verdict, cfg: dict, afk: bool, key: str) -> dict | None:
    """Drift, missing contract, wide scope and unconfirmed intent. Outside bypass mode, for the lead."""
    scope, cwd = ctx.scope, data.get("cwd")
    contract = scope.get("contract")
    env = risk.Env(cwd=Path(cwd or "."), home=Path(ctx.session.get("home") or cwd or "."),
                   contract={"paths": (contract or {}).get("paths", [])})
    drift = intent.drifted_paths(contract, verdict.writes, lambda p: risk.in_contract(Path(p), env))
    hint = intent.propose_hint(rotation.ctl(), ctx.sid)
    if drift:
        contract["drifted"] = True
        problem = (f"{drift[0]} is outside the proposed scope ({', '.join(contract['paths'])}). Show the user what "
                   f"you understood, ask whether this fits, then run: {hint}")
    elif verdict.tier < 2:
        return None
    elif not contract:
        problem = f"there is no intent contract yet. Restate the task to the user and record it first: {hint}"
    elif contract.get("needs_yes") and not contract.get("confirmed"):
        problem = ("the scope is empty, wide, widened or was rejected, so it needs the user's yes. Ask, then end "
                   "your turn.")
    elif afk and not (contract.get("confirmed") or contract.get("clarified")):
        problem = "the contract is not confirmed and the user is away."
    else:
        return None
    if cfg["mode"] != "enforce":
        ledger.add_decision(ctx, f"intent check: {problem[:100]}", verdict.tier, key=f"intent:{key}")
        return None
    if not afk:
        return answer("deny", f"harness intent: {problem}")
    ledger.park(ctx, f"May I do this? {verdict.target}", verdict.target, key)
    hint = "To settle intent without the user, spawn the intent-clarifier agent with the user's words."
    if h.table("afk", cwd)["clarify_tier"] == "frontier" and scope.get("afk", {}).get("frontier"):
        hint = hint[:-1] + " on model fable."
    return answer("deny", f"harness AFK: parked for the user ({problem}) {hint} Continue with other work and do not "
                          "ask now.")


def short(target: str, home) -> str:
    root = h.git_root(home) if home else None
    return target.replace(f"{os.path.realpath(root or home)}{os.sep}", "") if home else target


def refuse(ctx: ledger.Ctx, data: dict, verdict, stop: str, afk: bool, key: str) -> dict:
    """A catastrophic or protected call. The user is asked when present and permissions are on."""
    reason = f"harness stops this call: it {stop}. {verdict.line()}" if stop != PROTECTED \
        else f"harness stops this call: {stop}. {verdict.line()}"
    if afk:
        item = ledger.park(ctx, f"May I do this? {verdict.target}", verdict.target, key)
        return answer("deny", f"{reason} Parked as {item['id']} for the user. Continue with other work.")
    if data.get("permission_mode") == "bypassPermissions":
        return answer("deny", f"{reason} Do not retry it or work around it. Say what you need done and why, and "
                              "leave this step to the user.")
    return answer("ask", reason)


def risk_gate(ctx: ledger.Ctx, data: dict, tool: str, tool_input: dict, checking: bool = False) -> dict | None:
    cwd, agent = data.get("cwd"), data.get("agent_id")
    scope = ctx.scope
    rcfg, icfg = h.table("risk", cwd), h.table("intent", cwd)
    afk = ledger.afk_active(scope)
    if not agent and h.table("ask", cwd)["enabled"] and ask.permission_dialog(tool, tool_input):
        return answer("deny", ask.CONTINUE)
    if tool == "AskUserQuestion" and afk and not agent:
        return answer("deny", f"harness AFK: the user is away. Record the question with {rotation.ctl()} park "
                              f"--session {ctx.sid} --question \"...\" and continue.")
    if rcfg["mode"] == "off":
        return None
    quiet = ledger.gates_skipped(ctx, cwd)
    bypass = data.get("permission_mode") == "bypassPermissions"
    contracted = ctx.has_role and not quiet and icfg["mode"] != "off" and not scope.get("intent_off")
    verdict = evaluate(ctx, data, tool, tool_input, intent.view(scope.get("contract")) if contracted else None)
    if verdict.tier < 1:
        return None
    target = short(verdict.target, ctx.session.get("home"))
    key = f"{','.join(sorted(verdict.classes)) or 'write'}:{target}"
    stop = verdict.catastrophe or (PROTECTED if "harness" in verdict.classes else "")
    if stop and rcfg["mode"] != "log":
        return refuse(ctx, data, verdict, stop, afk, key)
    back_up(ctx, verdict)
    remember_created(ctx, verdict)
    if quiet:
        return None
    if contracted and not agent and not checking and not verdict.free:
        if bypass:  # permissions are off: note drift, deny nothing
            env = risk.Env(cwd=Path(cwd or "."), home=Path(ctx.session.get("home") or cwd or "."),
                           contract={"paths": (scope.get("contract") or {}).get("paths", [])})
            if intent.drifted_paths(scope.get("contract"), verdict.writes,
                                    lambda p: risk.in_contract(Path(p), env)):
                verdict.note += " (outside the recorded scope)"
        elif verdict.writes or not verdict.classes & FREE_ACTIONS:
            found = intent_gate(ctx, data, verdict, icfg, afk, key)
            if found:
                return found
    if risk.notable(verdict) or stop or "outside the recorded scope" in verdict.note:
        note = " (stop list, log mode)" if stop else ""
        ledger.add_decision(ctx, target + verdict.note + note, verdict.tier, factors=verdict.factors,
                            undo=verdict.undo, key=key, agent=agent)
    return None


def remember_created(ctx: ledger.Ctx, verdict) -> None:
    """Paths this session makes count as its own when it later rewrites or removes them."""
    new = [p for p in verdict.writes if not os.path.lexists(p)]
    if new:
        ctx.session["created"] = (ctx.session.get("created", []) + new)[-CREATED_KEPT:]


def decide(ctx: ledger.Ctx, data: dict) -> dict | None:
    tool, tool_input = data["tool_name"], data.get("tool_input") or {}
    if not ctx.ldir and h.grace(ctx.session, data.get("transcript_path")):
        return None
    ctx.session.setdefault("home", os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd"))
    if carries_phrase(tool, tool_input):
        return answer("deny", "harness: only the user types the AFK, rotate, intent and bypass phrases. Remove the "
                              "phrase, or ask the user to type it in their own session.")
    context, found, verifying = "", None, False
    if not data.get("agent_id"):
        ctx.session["cwd"] = data.get("cwd")
        ctx.session["transcript"] = data.get("transcript_path")
        cfg = h.table("rotation", data.get("cwd"))
        if rotation.enabled(ctx, data.get("cwd")):
            found, context, settled = rotation_gate(ctx, data, tool, tool_input, cfg)
            if settled:
                return found
        verifying = ctx.rot.get("stage") == "verifying"
        if verifying:
            found = verify_stage(ctx, data, tool, tool_input)
    if not found:
        found = risk_gate(ctx, data, tool, tool_input, checking=verifying)
    if context:
        found = {**(found or {}), "additionalContext": context}
    return found


def main() -> int:
    if h.gates_off():
        return 0
    data = h.read_stdin_json()
    sid = data.get("session_id")
    if not sid or not data.get("tool_name"):
        return 0
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        found = decide(ctx, data)
        governed = ctx.ldir or not h.grace(ctx.session, data.get("transcript_path"))
        if (governed and not data.get("agent_id") and not (found or {}).get("permissionDecision")
                and housekeeping.approves(ctx, data["tool_name"], data.get("tool_input") or {})):
            found = {**(found or {}), **answer("allow", "harness housekeeping")}
        if governed and not data.get("agent_id") and (found or {}).get("permissionDecision") != "deny":
            with contextlib.suppress(Exception):  # the focus record never costs the gate its answer
                if h.table("focus", data.get("cwd"))["enabled"]:
                    focus.record(ctx.scope, ctx.sid, data["tool_name"], data.get("tool_input") or {})
        ctx.save()
    if found:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **found}}))
    return 0


if __name__ == "__main__":
    h.hook_safe(main)
