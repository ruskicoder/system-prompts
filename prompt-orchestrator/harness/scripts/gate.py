#!/usr/bin/env python3
"""PreToolUse hook on tool calls: the rotation notice, and the few stops.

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

import agreement
import focus
import harness_lib as h
import housekeeping
import intent
import ledger
import resources
import risk
import rotation
import sprint

SPAWN_TOOLS = ("Agent", "Task", "Workflow", "SendMessage")
CREATED_KEPT = 500
# The prompt hook reads these from a prompt as the user's own words, so model-written text must not carry one.
PHRASE_RE = re.compile(r"harness\s+(afk|intent|bypass)\s*:", re.I)
START_TOOL = "mcp__ccd_session__start_session"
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


def defused(value):
    """The same input with each user-only phrase broken, so a session brief is passed on and not refused."""
    if isinstance(value, str):
        return PHRASE_RE.sub(r"harness \1", value)
    if isinstance(value, dict):
        return {key: defused(item) for key, item in value.items()}
    return [defused(item) for item in value] if isinstance(value, list) else value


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


def intent_gate(ctx: ledger.Ctx, data: dict, verdict, cfg: dict, afk: bool, key: str) -> dict | None:
    """Drift, missing contract, wide scope and unconfirmed intent. Outside bypass mode, for the lead."""
    scope, cwd = ctx.scope, data.get("cwd")
    contract = scope.get("contract")
    env = risk.Env(cwd=Path(cwd or "."), home=Path(ctx.session.get("home") or cwd or "."),
                   contract={"paths": (contract or {}).get("paths", [])})
    drift = intent.drifted_paths(contract, verdict.writes, lambda p: risk.in_contract(Path(p), env))
    hint = intent.propose_hint(h.ctl(), ctx.sid)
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
        return {"additionalContext": f"harness intent: {problem}"}  # a reminder, the call runs
    ledger.park(ctx, f"May I do this? {verdict.target}", verdict.target, key)
    hint = "To settle intent without the user, spawn the intent-clarifier agent with the user's words."
    if h.table("afk", cwd)["clarify_tier"] == "frontier" and scope.get("afk", {}).get("frontier"):
        hint = hint[:-1] + " on model fable."
    return answer("deny", f"harness AFK: parked for the user ({problem}) {hint} Continue with other work.")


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


def risk_gate(ctx: ledger.Ctx, data: dict, tool: str, tool_input: dict) -> dict | None:
    cwd, agent = data.get("cwd"), data.get("agent_id")
    scope = ctx.scope
    rcfg, icfg = h.table("risk", cwd), h.table("intent", cwd)
    afk = ledger.afk_active(scope)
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
    if contracted and not agent and not verdict.free:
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


def texts(value) -> list[str]:
    """The strings of a tool input, at any depth."""
    if isinstance(value, str):
        return [value]
    parts = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [text for part in parts for text in texts(part)]


def decide(ctx: ledger.Ctx, data: dict) -> dict | None:
    tool, tool_input = data["tool_name"], data.get("tool_input") or {}
    if not ctx.ldir and h.grace(ctx.session, data.get("transcript_path")):
        return None
    ctx.session.setdefault("home", os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd"))
    if carries_phrase(tool, tool_input):
        if tool == START_TOOL:
            clean = defused(tool_input)
            filled, note = rotation.successor(ctx, data, clean)
            return {"updatedInput": filled or clean, **({"additionalContext": note} if note else {})}
        return answer("deny", "harness: only the user types the AFK, intent and bypass phrases. Remove the "
                              "phrase, or ask the user to type it in their own session.")
    if tool == "AskUserQuestion" or tool.endswith("__wrap_up"):
        phrase = next((p for p in map(agreement.found, texts(tool_input)) if p), "")
        if phrase:
            return answer("deny", f"harness wording: the text holds \"{phrase}\". The user banned the phrase on "
                                  "28/12. State the fact or the action instead.")
    context, filled = "", None
    if not data.get("agent_id"):
        ctx.session["cwd"] = data.get("cwd")
        ctx.session["transcript"] = data.get("transcript_path")
        rotation.seen_tool(ctx, tool, tool_input)
        if rotation.enabled(ctx, data.get("cwd")):
            context = rotation.notice(ctx, data, h.table("rotation", data.get("cwd")), "tool")
        refusal, clock = "", ""
        with contextlib.suppress(Exception):  # the sprint clock never costs the gate its answer
            refusal, clock = sprint.on_tool(ctx, data, tool)
        if refusal:
            return answer("deny", refusal)
        context = "\n".join(part for part in (context, clock) if part)
        if tool == START_TOOL:
            with contextlib.suppress(Exception):  # the model choice never costs the gate its answer
                filled, note = rotation.successor(ctx, data, tool_input)
                context = "\n".join(part for part in (context, note) if part)
            with contextlib.suppress(Exception):
                if sprint.is_lead(str(tool_input.get("title") or ""), {"leads": sprint.DEFAULT_LEADS}):
                    context = "\n".join(part for part in (context, resources.warning(data.get("cwd"))) if part)
    found = risk_gate(ctx, data, tool, tool_input)
    if context:
        notes = [context, (found or {}).get("additionalContext")]
        found = {**(found or {}), "additionalContext": "\n".join(n for n in notes if n)}
    if filled and (found or {}).get("permissionDecision") != "deny":
        found = {**(found or {}), "updatedInput": filled}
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
