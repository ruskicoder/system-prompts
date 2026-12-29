"""Focus keeper: remember the open work, so an interrupting question does not lose the thread.

The record lives in the scope (the lineage state for a role session).
The gate feeds it from the plan and task tools, the prompt hook reminds the model of it, and the
Stop hook pushes once when a status answer ends the turn with a step still in progress.
"""
from __future__ import annotations

import re

import harness_lib as h

RULE = "Answer the message first, then continue this work, unless the user changes or stops the work."
LIMIT = 599
STATUS_RE = re.compile(
    r"\b(?:status|progress|how far|where (?:are|were) (?:we|you)|how(?:'s| is| are) (?:it|this|that|things|we)\b"
    r"|what(?:'s| is| are)? (?:you )?(?:doing|working on|left|remaining)|are (?:you|we) (?:done|finished|still)"
    r"|done yet|any (?:update|news)|update me|eta|still (?:working|running|on it))\b", re.I)
ORDER_RE = re.compile(r"\A\s*(?:please\s+)?(?:add|fix|make|change|create|write|remove|build|implement|rename|move|"
                      r"delete|refactor|run|test|show)\b", re.I)
STOP_RE = re.compile(r"(?:\A|[.!?;,\n]\s*)(?:ok(?:ay)?\s+|please\s+|pls\s+|now\s+)?(?:stop|cancel|abort)\b"
                     r"(?!\s*(?:sign|button|word))|\b(?:please|you can|let's) (?:stop|cancel|abort)\b", re.I)
NEW_TASK_RE = re.compile(r"\b(?:new task|forget (?:that|it|this)|never ?mind|drop (?:that|it|this)|change of plan"
                         r"|scrap that|switch to)\b", re.I)
STATES = {"completed": "completed", "done": "completed", "in_progress": "in_progress"}


def clip(text, size: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[:size - 3] + "..."


def step(value) -> dict:
    given = value if isinstance(value, dict) else {"content": value}
    title = given.get("content") or given.get("subject") or given.get("title") or ""
    return {"title": clip(title, 200), "status": STATES.get(str(given.get("status")), "pending")}


# ---------------------------------------------------------------- what the gate sees

def set_plan(record: dict, sid: str, plan: list, new_task: bool) -> None:
    if new_task or record.get("owner") != sid or "task" not in record:
        record["task"] = record.get("ask", "")
    if new_task:
        record["started"] = []
    record.update(plan=plan, owner=sid)


def update_plan(record: dict, sid: str, given: dict) -> None:
    """The desktop plan tool: a full `items` list, or `done`, `start` and `advance` on 1-based positions."""
    if isinstance(given.get("items"), list):
        set_plan(record, sid, [step(i) for i in given["items"]], given.get("scope") in ("new_task", "first_task"))
    plan = record.get("plan", [])

    def mark(position, status):
        if isinstance(position, int) and 0 < position <= len(plan):
            plan[position - 1]["status"] = status
            plan[position - 1].pop("ticked", None)

    for position in given.get("done") or []:
        mark(position, "completed")
    mark(given.get("start"), "in_progress")
    if given.get("advance"):
        for item in [i for i in plan if i["status"] == "in_progress" or i.get("ticked") == "in_progress"]:
            item["status"] = "completed"
            item.pop("ticked", None)
        following = next((i for i in plan if i["status"] == "pending"), None)
        if following:
            following["status"] = "in_progress"


def record(scope: dict, sid: str, tool: str, given: dict) -> None:
    """Take the plan, task or started session out of one tool call."""
    wraps = tool.endswith("__wrap_up")
    if not (tool in ("TodoWrite", "TaskCreate", "TaskUpdate") or wraps
            or tool.endswith(("__update_plan", "start_session"))):
        return
    kept = scope.setdefault("focus", {})
    if wraps:  # the desktop app ticks off the whole list here, unless the work waits on the user
        if not given.get("blocked"):
            for item in kept.get("plan", []):
                if item["status"] != "completed":  # a sprint still counts a step the session never marked done
                    item.update(ticked=item["status"], status="completed")
    elif tool == "TodoWrite":
        set_plan(kept, sid, [step(t) for t in given.get("todos") or []], False)
    elif tool == "TaskCreate":
        if kept.get("owner") != sid:  # task ids count per session
            set_plan(kept, sid, [], False)
        plan = kept["plan"]
        kept["next_id"] = len(plan) + 1 if not plan else kept.get("next_id", len(plan)) + 1
        plan.append({**step(given), "id": str(kept["next_id"])})
    elif tool == "TaskUpdate":
        for item in [i for i in kept.get("plan", []) if i.get("id") == str(given.get("taskId"))]:
            if given.get("status") == "deleted":
                kept["plan"].remove(item)
                continue
            if given.get("status"):
                item["status"] = STATES.get(str(given["status"]), "pending")
                item.pop("ticked", None)
            if given.get("subject"):
                item["title"] = clip(given["subject"], 200)
    elif tool.endswith("__update_plan"):
        update_plan(kept, sid, given)
    else:
        kept["started"] = (kept.get("started", []) + [clip(given.get("title") or "session", 60)])[-5:]


# ---------------------------------------------------------------- reading the record

def open_work(scope: dict, background=()) -> dict | None:
    """The task, the step in progress, the steps left and what is outstanding, or None when nothing is open."""
    kept = scope.get("focus", {})
    contract = scope.get("contract") or {}
    confirmed = contract.get("confirmed") and contract.get("ts") != kept.get("muted")
    plan = kept.get("plan", [])
    left = [i for i in plan if i["status"] != "completed"]
    outstanding = [*(str(b) for b in background), *(f"session {t}" for t in kept.get("started", []))]
    if not (left or outstanding or (confirmed and not plan)):
        return None
    current = next((i for i in left if i["status"] == "in_progress"), None)
    return {"task": (contract.get("restate") if confirmed else kept.get("task") or kept.get("ask")) or "the current plan",
            "current": current["title"] if current else "",
            "left": [i["title"] for i in left if i is not current], "outstanding": outstanding}


def reminder(work: dict) -> str:
    body = (f"Task: {clip(work['task'], 120)}. In progress: {clip(work['current'], 90) or 'none'}. "
            f"Remaining: {clip('; '.join(work['left']), 130) or 'none'}.")
    if work["outstanding"]:
        body += f" Outstanding: {clip('; '.join(work['outstanding']), 70)}."
    head = "[harness focus: "
    return f"{head}{body[:LIMIT - len(head) - len(RULE) - 2]} {RULE}]"


# ---------------------------------------------------------------- the two hooks

def is_status_question(words: str) -> bool:
    return bool(len(words) <= 200 and STATUS_RE.search(words) and not ORDER_RE.search(words)
                and ("?" in words or len(words) <= 40))


def commanded(pattern: re.Pattern, words: str) -> bool:
    match = pattern.search(words)
    return bool(match) and not h.NEGATION_RE.search(words[max(0, match.start() - 40):match.start()].lower())


def clear(scope: dict) -> None:
    scope["focus"] = {"muted": (scope.get("contract") or {}).get("ts")}


def on_prompt(scope: dict, turn: dict, words: str, background=(), affirmative: bool = False) -> str:
    """Note what kind of prompt this is, and return the reminder to add to it."""
    turn.update(status=False, nudged=False)
    if not words:
        return ""
    if commanded(STOP_RE, words):
        clear(scope)
        return ""
    if commanded(NEW_TASK_RE, words):
        clear(scope)
        scope["focus"]["ask"] = clip(words, 300)
        return ""
    turn["status"] = is_status_question(words)
    work = open_work(scope, background)
    if not turn["status"] and not affirmative:
        scope.setdefault("focus", {})["ask"] = clip(words, 300)
    return reminder(work) if work else ""


def stop_reason(scope: dict, turn: dict, data: dict) -> str:
    """One push per prompt: after a status answer, with a step in progress and nothing else going on."""
    if not turn.get("status") or turn.get("nudged") or data.get("stop_hook_active"):
        return ""
    if data.get("background_tasks") or data.get("session_crons"):
        return ""
    work = open_work(scope)
    if not work or not work["current"] or "?" in h.own_words(str(data.get("last_assistant_message") or "")):
        return ""
    turn["nudged"] = True
    return (f"harness focus: the user asked for status and the step '{clip(work['current'], 120)}' is still in "
            "progress. Resume that step now. If the work is done or has to pause, say so in one line.")
