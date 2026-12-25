#!/usr/bin/env python3
"""Stop and SubagentStop hook: push an unfinished rotation and get the decision table into the chat.

On Stop it blocks at most twice per turn for a rotation and once for unreported decisions, then
yields and shows the table as a system message. On SubagentStop it reads the intent-clarifier's
verdict and nothing else.
"""
from __future__ import annotations

import json
import re

import harness_lib as h
import intent
import ledger
import rotation

QUOTE_RE = re.compile(r"\"([^\"\n]{8,400})\"|\u201c([^\u201d\n]{8,400})\u201d")


def note_assumption(ctx: ledger.Ctx, reply: str) -> None:
    """An audit row for an announced assumption. It never blocks."""
    words = h.own_words(reply)
    match = intent.ASSUMPTION_RE.search(words)
    if match:
        snippet = " ".join(words[match.start():match.start() + 100].split())
        ledger.add_decision(ctx, f"assumption in a reply: {snippet}", 2, source="assumption",
                            key=f"assume:{snippet}")


def named(row_id: str, reply: str) -> bool:
    return bool(re.search(rf"\b{re.escape(row_id)}\b", reply))


def audit(ctx: ledger.Ctx, data: dict) -> tuple[str, str]:
    """(block reason, system message). Both empty when there is nothing to report."""
    reply = str(data.get("last_assistant_message") or "")
    if ledger.afk_active(ctx.scope):
        return "", ""
    pending = [r for r in ledger.decisions(ctx) if not r.get("reported")]
    if rotation.handed_over(ctx):  # the successor reports its own rows and the ones it inherited
        pending = [r for r in pending if r.get("session") == ctx.sid]
    waiting = ctx.session.pop("audit_blocked", [])
    path = ctx.folder() / "decisions.jsonl"
    active = bool(data.get("stop_hook_active"))
    if active and waiting:
        asked = [r for r in pending if r["id"] in waiting]
        ledger.mark_reported(ctx, set(waiting))
        if all(named(r["id"], reply) for r in asked[:ledger.TABLE_ROWS]):
            return "", ""
        return "", ledger.decision_table(asked, path)
    if not any(r.get("source") != "assumption" for r in pending):
        return "", ""
    every = {r["id"] for r in pending}
    if all(named(r["id"], reply) for r in pending[:ledger.TABLE_ROWS]):
        ledger.mark_reported(ctx, every)
        return "", ""
    table = ledger.decision_table(pending, path)
    if active:
        ledger.mark_reported(ctx, every)
        return "", table
    ctx.session["audit_blocked"] = sorted(every)
    return ("harness audit: report the autonomous decisions of this turn. Append this table to your reply "
            f"verbatim, then stop.\n\n{table}"), ""


def clarifier(ctx: ledger.Ctx, data: dict) -> None:
    """A `clear` verdict counts only when its quotes are words the user typed."""
    if str(data.get("agent_type") or "").split(":")[-1] != "intent-clarifier" or not ledger.afk_active(ctx.scope):
        return
    reply = str(data.get("last_assistant_message") or "")
    verdict = re.search(r"VERDICT:\W*(clear|unclear)\b", reply, re.I)
    quotes = [" ".join((a or b).lower().split()) for a, b in QUOTE_RE.findall(reply)]
    said = " ".join(" ".join(ctx.scope.get("prompts", [])).lower().split())
    contract = ctx.scope.get("contract")
    if verdict and verdict.group(1).lower() == "clear" and contract and quotes and all(q in said for q in quotes):
        contract["clarified"] = True
        ledger.add_decision(ctx, f"intent-clarifier read the scope as clear from: \"{quotes[0][:80]}\"", 2,
                            source="clarifier", undo="tell me the scope is different")
        return
    ledger.park(ctx, f"Intent is unclear: {(contract or {}).get('restate') or 'no contract recorded'}",
                key="clarifier")


def decide(ctx: ledger.Ctx, data: dict) -> dict:
    if not ctx.ldir and h.grace(ctx.session, data.get("transcript_path")):
        return {}
    if data.get("hook_event_name") == "SubagentStop" or data.get("agent_id"):
        clarifier(ctx, data)
        return {}
    ctx.session["transcript"] = data.get("transcript_path")
    ctx.session["background"] = [str(t.get("description") or t.get("prompt") or t.get("type") or t)
                                 if isinstance(t, dict) else str(t)
                                 for t in [*(data.get("background_tasks") or []), *(data.get("session_crons") or [])]]
    cwd = data.get("cwd")
    cfg = h.table("rotation", cwd)
    push = rotation.stop_block(ctx, data, cfg) if cfg["enabled"] else ""
    reason, message = "", ""
    if h.table("risk", cwd)["mode"] != "off" or h.table("intent", cwd)["mode"] != "off":
        note_assumption(ctx, str(data.get("last_assistant_message") or ""))
        reason, message = audit(ctx, data)
    out = {}
    if push or reason:
        out = {"decision": "block", "reason": "\n\n".join(part for part in (push, reason) if part)}
    if message:
        out["systemMessage"] = message
    return out


def main() -> int:
    if h.gates_off():
        return 0
    data = h.read_stdin_json()
    sid = data.get("session_id")
    if not sid:
        return 0
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        out = decide(ctx, data)
        ctx.save()
    if out:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    h.hook_safe(main)
