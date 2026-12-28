#!/usr/bin/env python3
"""PreToolUse hook on Agent/Task: the frontier tier runs only after the user's Fable command.

Denies a spawn of a critical agent, or any spawn on the Fable model, unless the current session
recorded a Fable command. Also denies Fable on a profile without included Fable unless the user
said the credits phrase. Allowed frontier spawns are counted for the weekly estimate.
One exception: the read-only `intent-clarifier` during AFK that the user armed with the word
`frontier`, under the quota limits of `clarifier_problem`.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import harness_lib as h
import ledger

CLARIFIER = "intent-clarifier"


def agent_file_model(name: str) -> str:
    path = Path.home() / ".claude" / "agents" / f"{name}.md"
    try:
        head = path.read_text(encoding="utf-8").split("---", 2)[1]
    except (OSError, IndexError):
        return ""
    match = re.search(r"^model:\s*(\S+)", head, re.M)
    return match.group(1) if match else ""


def deny(reason: str) -> int:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                             "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}))
    return 0


def clarifier_problem(ctx, profile: dict, cwd) -> str:
    """Why a frontier clarifier may not run now, or empty."""
    cfg = h.table("afk", cwd)
    afk = ctx.scope.get("afk") or {}
    if not cfg["clarify_frontier"]:
        return "[afk] clarify_frontier is off in the user config"
    if not profile.get("fable", {}).get("included"):
        return f"profile {profile.get('name')} has no included Fable"
    if not (ledger.afk_active(ctx.scope) and afk.get("frontier")):
        return "the user did not set AFK with the word frontier"
    quota = h.read_quota("claude")
    mode = h.compute_mode(quota, profile["modes"])
    if mode["stale"]:
        return "the quota reading is stale"
    used = (quota.get("fable") or {}).get("used", mode["weekly"])
    if used is None or used >= profile["modes"]["fable_warn"] or mode["mode"] in ("Conserve", "Critical", "Lean", "Dormant"):
        return "the quota is too tight"
    if afk.get("clarify_runs", 0) >= cfg["clarify_max_runs"]:
        return f"the limit of {cfg['clarify_max_runs']} clarifier runs for this AFK window is used up"
    return ""


def main() -> int:
    data = h.read_stdin_json()
    if data.get("tool_name") not in ("Agent", "Task"):
        return 0
    tool_input = data.get("tool_input") or {}
    agent = str(tool_input.get("subagent_type") or "").split(":")[-1]
    model = str(tool_input.get("model") or "") or agent_file_model(agent)
    if h.gates_off():
        return 0
    critical_agent = agent in h.CRITICAL_AGENTS
    fable_model = "fable" in model.lower()
    if not (critical_agent or fable_model):
        return 0
    session = h.load_session(data.get("session_id") or "")
    if agent == CLARIFIER and not session.get("fable_authorized_at") and not h.gates_off():
        with h.lock(data.get("session_id") or ""):
            ctx = ledger.Ctx(data.get("session_id") or "")
            profile, _ = h.resolve_profile("claude", data.get("cwd"), ctx.session)
            problem = clarifier_problem(ctx, profile, data.get("cwd"))
            if problem:
                return deny(f"Frontier clarifier refused: {problem}. Spawn intent-clarifier without a model override.")
            ctx.scope["afk"]["clarify_runs"] = ctx.scope["afk"].get("clarify_runs", 0) + 1
            ctx.save()
        h.record_fable_run()
        return 0
    if not session.get("fable_authorized_at"):
        return deny("Frontier tier (critical agents, Fable) runs only on the user's explicit command "
                    "in this session, such as 'spin up Fable'. Suggest it to the user in one line and wait.")
    profile, _ = h.resolve_profile("claude", data.get("cwd"), session)
    if fable_model and not profile.get("fable", {}).get("included") and not session.get("fable_credits"):
        frontier = profile.get("tiers", {}).get("frontier") or "opus"
        return deny(f"Profile {profile.get('name')} has no included Fable. Re-spawn with model "
                    f"'{frontier}', or ask the user to say '{profile['fable'].get('credits_phrase', 'Fable with credits')}'.")
    h.record_fable_run()
    return 0


if __name__ == "__main__":
    h.hook_safe(main)
