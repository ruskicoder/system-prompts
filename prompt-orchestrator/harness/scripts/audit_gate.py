#!/usr/bin/env python3
"""Stop and SubagentStop hook: give the rotation notice, show open questions as a dialog and get the
decision table into the chat.

On Stop it blocks once for a due rotation notice and once for unreported decisions, then
yields and shows the table as a system message. On SubagentStop it reads the intent-clarifier's
verdict and nothing else.
"""
from __future__ import annotations

import contextlib
import json
import re

import ask
import focus
import harness_lib as h
import intent
import ledger
import resources
import rotation
import sprint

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


def words_of(text: str) -> str:
    return " ".join(str(text).lower().split())


def names_scope(quote: str, contract: dict) -> bool:
    """Whether the quote names a path or a target of the contract."""
    for entry in [*contract.get("paths", []), *contract.get("targets", [])]:
        stem = re.split(r"[*?\[]", entry)[0].rstrip("/")
        for name in {stem, stem.rsplit("/", 1)[-1]}:
            if len(name) > 1 and re.search(rf"(?<![\w-]){re.escape(name.lower())}(?![\w-])", quote):
                return True
    return False


def clarifier(ctx: ledger.Ctx, data: dict) -> None:
    """A `clear` verdict counts only when each quote sits inside one message the user typed, and one
    quote names the contract's scope. A contract that needs a yes stays unconfirmed."""
    if str(data.get("agent_type") or "").split(":")[-1] != "intent-clarifier" or not ledger.afk_active(ctx.scope):
        return
    reply = str(data.get("last_assistant_message") or "")
    verdict = re.search(r"VERDICT:\W*(clear|unclear)\b", reply, re.I)
    quotes = [words_of(a or b) for a, b in QUOTE_RE.findall(reply)]
    said = [words_of(p) for p in ctx.scope.get("prompts", [])]
    contract = ctx.scope.get("contract")
    if (verdict and verdict.group(1).lower() == "clear" and contract and not contract.get("needs_yes") and quotes
            and all(any(q in message for message in said) for q in quotes)
            and any(names_scope(q, contract) for q in quotes)):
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
    push = rotation.notice(ctx, data, cfg, "stop") if rotation.enabled(ctx, cwd) else ""
    reason, message, question = "", "", ""
    away = ledger.afk_active(ctx.scope)
    sprinting, drive = False, ""
    with contextlib.suppress(Exception):  # the sprint check never costs the other reasons
        sprinting = bool(sprint.settings(cwd))
        if not push:
            drive = sprint.stop_reason(ctx, data)
    with contextlib.suppress(Exception):  # the dialog check never costs the other reasons
        if not push and not away and not sprinting:
            question = ask.stop_reason(data, cwd)
    if h.table("risk", cwd)["mode"] != "off" or h.table("intent", cwd)["mode"] != "off":
        note_assumption(ctx, str(data.get("last_assistant_message") or ""))
        # A table appended after a question buries it, and a sprint spends no turn on tables: the rows wait.
        if not question and not sprinting:
            reason, message = audit(ctx, data)
    nudge = ""
    with contextlib.suppress(Exception):  # the focus push never costs the other reasons
        if h.table("focus", cwd)["enabled"] and not push and not question and not drive:
            nudge = focus.stop_reason(ctx.scope, ctx.session.get("focus_turn", {}), data)
    held = ""
    with contextlib.suppress(Exception):  # the memory check never costs the other reasons
        held = resources.stop_reason(ctx, data)
        if "orchestrator" in sprint.title_of(data.get("transcript_path")).lower():
            held = "\n".join(part for part in (held, resources.orphan_note(ctx, data)) if part)
    out = {}
    if push or drive or reason or nudge or question or held:
        out = {"decision": "block",
               "reason": "\n\n".join(part for part in (push, drive, reason, held, nudge, question) if part)}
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
    with contextlib.suppress(Exception):  # stopping a finished session never costs this one its answer
        resources.sweep(data.get("cwd"), own=sid)
    return 0


if __name__ == "__main__":
    h.hook_safe(main)
