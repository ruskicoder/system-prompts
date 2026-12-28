"""Order ledger: a request the user types is an open order until it is closed with proof.
Complaints and stray keys open no order.

The orders come from the rows of the project record that the app marks as typed. A session closes an order
with `harnessctl.py order`, and the Stop hook checks the proof against the transcript before the close counts.

    done N --proof "words from a tool result or a session report after the order"
    answered N      the order holds a question mark
    talk N          the order has 8 words or fewer and asks for nothing
    dropped N --proof "words the user typed later that cancel the order"

    orders.py show  SessionStart and UserPromptSubmit hook: the open and the settled orders
    orders.py check Stop hook: verify the claims, refuse the turn end once for untouched orders
    orders.py wake  Stop hook with asyncRewake: wake the idle manager while orders are open
"""
from __future__ import annotations

import json
import re
import sys
import time

import harness_lib as h
import history
import ledger
import rotation

VERBS = ("done", "answered", "talk", "dropped")
TALK_WORDS, MIN_PROOF, SHOW_OPEN, SHOW_SETTLED, TEXT = 8, 8, 25, 20, 220
WAKE_MINUTES, MAX_WAKES = 10, 3
URL_RE = re.compile(r"https?://\S+")
VERBS_OF_WORK = ("add|apply|archive|ask|audit|build|cancel|change|check|clean|close|commit|compare|continue|create|"
                 "delete|deploy|design|disable|do|download|draft|enable|explain|find|finish|fix|give|go|hand|"
                 "implement|improve|install|investigate|keep|list|look|make|merge|message|move|open|pause|plan|push|"
                 "put|read|reinstall|release|remove|rename|report|research|restart|restore|resume|revert|review|"
                 "rotate|run|scan|search|send|set|show|start|stop|summarize|take|tell|test|turn|update|upload|use|"
                 "verify|vet|wait|write")
ACTION_RE = re.compile(r"(?:^|[.!?;:,\n]\s*|\b(?:please|pls|and|then|now|just|also|you must|you should|can you|"
                       rf"could you|you to)\s+)(?:{VERBS_OF_WORK}|have a look)\b", re.I)
WANT_RE = re.compile(r"\b(?:i (?:want|need|expect|demand)|you (?:need to|have to)|make sure|fail(?:s|ed)?|broken|"
                     r"error|crash(?:es|ed)?|bug|problem|issue|not working|does(?:n't| not) work)\b", re.I)


def is_order(text: str) -> bool:
    """Whether the message asks for something: a question, a work verb that opens a clause, a wish or a fault.
    Complaints and stray keys stay in the record and open no order."""
    words = URL_RE.sub(". ", h.own_words(text))
    return "?" in words or bool(ACTION_RE.search(words) or WANT_RE.search(words))


def path_of(cwd, transcript=None):
    return history.record_path(cwd, transcript).with_suffix(".orders.json")


def read(cwd, transcript=None) -> dict:
    return h.read_json(path_of(cwd, transcript), None) or {"since": 0, "next": 1, "orders": []}


def locked(cwd, transcript=None):
    return h.lock(f"orders-{path_of(cwd, transcript).stem}", timeout=8.0, stale=60.0)


def sync(data: dict, now: float | None = None) -> dict:
    """Open an order for each typed request the ledger does not hold. Rows older than the ledger stay out."""
    cwd, transcript = data.get("cwd"), data.get("transcript_path")
    rows = history.load(history.keep(data))
    if not any(r.get("kind") == "report" for r in rows):  # one session works alone: no ledger
        return read(cwd, transcript)
    with locked(cwd, transcript):
        book = read(cwd, transcript)
        if not book["since"]:
            book["since"] = (now or time.time()) - 3600
        held = {(o["at"], o["text"]) for o in book["orders"]}
        for made in rows:
            if made["kind"] == "you" and made["at"] >= book["since"] and (made["at"], made["text"]) not in held \
                    and is_order(made["text"]):
                book["orders"].append({"id": book["next"], "at": made["at"], "sid": made["sid"], "text": made["text"],
                                       "status": "open", "proof": "", "claim": None, "nagged": False})
                book["next"] += 1
        h.write_json(path_of(cwd, transcript), book)
    return book


def one_line(order: dict) -> str:
    text = order["text"] if len(order["text"]) <= TEXT else order["text"][:TEXT] + "..."
    proof = f" (proof: {order['proof'][:80]})" if order["proof"] else ""
    return f"#{order['id']} {order['status']} | {text}{proof}"


def listing(book: dict) -> str:
    open_ = [o for o in book["orders"] if o["status"] == "open"]
    settled = [o for o in book["orders"] if o["status"] != "open"][-SHOW_SETTLED:]
    if not open_ and not settled:
        return ""
    ctl = f"{h.ctl()} order"
    lines = [f"[harness orders: what the user typed, tracked by the hooks. Do the open orders. Close one only with "
             f"`{ctl} done N --proof \"<words of a tool result or session report made after the order>\"`, or "
             f"`answered N`, `talk N`, `dropped N --proof \"<the user's later words>\"`. A settled order stays "
             f"settled: do not ask about one, list it as open or offer it again.]"]
    lines += [one_line(o) for o in open_[-SHOW_OPEN:]]
    if len(open_) > SHOW_OPEN:
        lines.append(f"{len(open_) - SHOW_OPEN} older open orders: `{ctl} list`")
    lines += [one_line(o) for o in settled]
    return "\n".join(lines)[:9500]


# ---------------------------------------------------------------- closing and proof

def claim(cwd, number: int, verb: str, proof: str, sid: str, transcript=None) -> str:
    """Note a session's claim. The Stop hook of that session checks it."""
    with locked(cwd, transcript):
        book = read(cwd, transcript)
        order = next((o for o in book["orders"] if o["id"] == number), None)
        if not order:
            return f"no order #{number}"
        if order["status"] != "open":
            return f"order #{number} is already {order['status']}"
        proof = " ".join(proof.split())
        if verb == "answered" and "?" not in order["text"]:
            return f"order #{number} holds no question; use done with proof"
        if verb == "talk" and len(order["text"].split()) > TALK_WORDS:
            return f"order #{number} is longer than {TALK_WORDS} words; use done, answered or dropped"
        if verb in ("done", "dropped") and len(proof) < MIN_PROOF:
            return f"--proof needs {MIN_PROOF} characters or more, copied from the evidence"
        if verb in ("answered", "talk"):
            order["status"] = verb
        else:
            order["claim"] = {"verb": verb, "proof": proof, "sid": sid, "at": time.time()}
        h.write_json(path_of(cwd, transcript), book)
    return f"order #{number}: {verb}" + (" noted, the proof is checked when the turn ends" if order["claim"] else "")


def evidence(transcript, after: float):
    """Text of the tool results after `after`, without the results of calls that carried the text themselves."""
    calls = {}
    try:
        lines, _ = rotation.tail_lines(transcript, 16 * 1024 * 1024)
    except (OSError, TypeError):
        return
    for line in lines:
        if '"tool_use' not in line and '"tool_result"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        content = (entry.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                calls[block.get("id")] = " ".join(json.dumps(block.get("input") or {}).replace("\\n", " ").split())
            elif block.get("type") == "tool_result" and not block.get("is_error") \
                    and history.stamp(entry.get("timestamp")) >= after:
                yield " ".join(history.plain(block.get("content")).split()), calls.get(block.get("tool_use_id"), "")


def proven(order: dict, made: dict, data: dict) -> bool:
    proof = made["proof"]
    rows = history.load(history.record_path(data.get("cwd"), data.get("transcript_path")))
    if made["verb"] == "dropped":
        return any(r["kind"] in ("you", "answer") and r["at"] > order["at"] and proof in r["text"] for r in rows)
    if any(r["kind"] == "report" and r["at"] > order["at"] and proof in r["text"] for r in rows):
        return True
    quoted = json.dumps(proof)[1:-1]
    return any(proof in result and quoted not in call and "order done" not in call
               for result, call in evidence(data.get("transcript_path"), order["at"]))


def check(data: dict) -> str:
    """Settle this session's claims. Returns the reason to refuse the turn end, or nothing."""
    sid, cwd = data.get("session_id"), data.get("cwd")
    sync(data)
    transcript = data.get("transcript_path")
    refused, untouched = [], []
    with locked(cwd, transcript):
        book = read(cwd, transcript)
        for order in book["orders"]:
            made = order.get("claim")
            if order["status"] == "open" and made and made["sid"] == sid:
                order["claim"] = None
                if proven(order, made, data):
                    order.update(status=made["verb"], proof=made["proof"])
                else:
                    refused.append(f"#{order['id']}")
            if order["status"] == "open" and order["sid"] == sid and not order["nagged"]:
                order["nagged"] = True
                untouched.append(one_line(order))
        h.write_json(path_of(cwd, transcript), book)
    if data.get("stop_hook_active") or not (refused or untouched):
        return ""
    reason = "harness orders: "
    if refused:
        reason += (f"the proof of {', '.join(refused)} was not found after the order, so the order stays open. "
                   "Do the work and copy the proof from its real output, or say that the order is open. ")
    if untouched:
        reason += ("These orders of the user are open:\n" + "\n".join(untouched[-8:]) + "\nDo each now, close it "
                   f"with `{h.ctl()} order`, or tell the user it stays open. Claim nothing as done without that.")
    return reason


# ---------------------------------------------------------------- the watchdog

def wake(data: dict, sleep=time.sleep) -> str:
    """Wake the session the user last typed to, when it sits idle with open orders. A sprint has its own wake."""
    import ask
    import sprint
    sid, cwd = data.get("session_id"), data.get("cwd")
    if not sid or data.get("agent_id") or sprint.settings(cwd):
        return ""

    def waiting():
        transcript = data.get("transcript_path")
        rows = history.load(history.record_path(cwd, transcript))
        typed = [r for r in rows if r.get("kind") == "you"]
        if not typed or typed[-1]["sid"] != sid or ask.stopped(typed[-1]["text"]) or ask.quiet(typed[-1]["text"]):
            return []
        if ledger.Ctx(sid).session.get("sprint", {}).get("stood_down"):
            return []
        return [o for o in read(cwd, transcript)["orders"] if o["status"] == "open"]

    if not waiting():
        return ""
    token, start = time.time_ns(), time.time()
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        ctx.session.setdefault("orders", {})["token"] = token
        ctx.save()
    sleep(WAKE_MINUTES * 60)
    if sprint.busy_since(data.get("transcript_path"), start):
        return ""
    open_ = waiting()
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        state = ctx.session.get("orders", {})
        last = open_[-1]["id"] if open_ else 0
        count = state.get("wakes", 0) if state.get("for") == last else 0
        if not open_ or state.get("token") != token or count >= MAX_WAKES:
            return ""
        state.update(wakes=count + 1, **{"for": last})
        ctx.save()
    return (f"harness orders wake: idle for {WAKE_MINUTES} minutes with {len(open_)} open orders of the user.\n"
            + "\n".join(one_line(o) for o in open_[-8:]) + "\nWork on the next one that waits on nothing. If all of "
            f"them wait on the user or on another session, say so in one line and end the turn. After a handover, "
            f"run `{h.ctl()} sprint stand-down --session {sid}`.")


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if h.gates_off() or action not in ("show", "check", "wake"):
        return 0
    data = h.read_stdin_json()
    if not data.get("session_id") or data.get("agent_id"):
        return 0
    if action == "show":
        text = listing(sync(data))
        if text:
            print(text)
    elif action == "check":
        reason = check(data)
        if reason:
            print(json.dumps({"decision": "block", "reason": reason}))
    else:
        message = wake(data)
        if message:
            print(message, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    h.hook_safe(main)
