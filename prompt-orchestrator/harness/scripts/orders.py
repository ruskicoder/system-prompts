"""Demand list: a typed message stays listed until the session marks it, and a demand stays open until proof.

The messages come from the ledger rows that the app marks as typed. The working session marks each one by
exact words from the message: no keyword decides what a message is, and no rewritten text enters the list.

    mark demand|rule|question|deadline|none "words from the message"
    rule N     a listed demand that is a standing order with no end: the words go to the ledger rules
    done N --proof "words from a tool result or a session report after the message"
    dropped N --proof "words the user typed later that cancel the demand"

    orders.py show  SessionStart and UserPromptSubmit hook: keep the list, show it with a typed message
    orders.py check Stop hook: verify claims, ask for missing marks, compare the ledger with the transcript
    orders.py wake  Stop hook with asyncRewake: wake the idle manager while demands are open
"""
from __future__ import annotations

import glob
import json
import sys
import time

import harness_lib as h
import history
import ledger
import rotation

VERBS = ("done", "dropped")
MARKS = ("demand", "rule", "question", "deadline", "none")
MIN_PROOF, MIN_QUOTE, ASKS, SHOW_OPEN, SHOW_SETTLED, TEXT = 8, 8, 3, 25, 20, 220
WAKE_MINUTES, MAX_WAKES = 10, 3
OLD_UNMARKED = 24 * 3600


def path_of(cwd, transcript=None):
    return history.beside(cwd, transcript, ".orders.json")


def read(cwd, transcript=None) -> dict:
    return h.read_json(path_of(cwd, transcript), None) or {"since": 0, "next": 1, "orders": []}


def locked(cwd, transcript=None):
    return h.lock(f"orders-{path_of(cwd, transcript).stem}", timeout=8.0, stale=60.0)


def key(at: float, text: str) -> tuple:
    return round(at), text[:200]


def entry(book: dict, at: float, sid: str, message: str, text: str, status: str, **more) -> dict:
    made = {"id": book["next"], "at": at, "sid": sid, "message": message, "text": text, "status": status,
            "proof": "", "claim": None, "nagged": False, "asks": 0, **more}
    book["orders"].append(made)
    book["next"] += 1
    return made


def bring_over(book: dict, cwd, transcript) -> None:
    """Open orders of the lists written before the ledger, once per project. The old files are only read."""
    mine, target = history.project(cwd, transcript), path_of(cwd, transcript)
    old = []
    for name in sorted(glob.glob(str(h.state_dir() / "history" / "*.orders.json"))):
        if name != str(target):
            old += (h.read_json(h.Path(name), {}) or {}).get("orders", [])
    held = {key(o["at"], o.get("message", o["text"])) for o in book["orders"]}
    held |= {key(o["at"], o["text"]) for o in old if o["status"] != "open"}  # settled stays settled
    for made in sorted(old, key=lambda o: o["at"]):
        if made["status"] != "open" or key(made["at"], made["text"]) in held:
            continue
        where = history.transcript_of(made["sid"])
        if where and history.folder_of(where) == mine:
            held.add(key(made["at"], made["text"]))
            entry(book, made["at"], made["sid"], made["text"], made["text"], "unmarked", was=made["id"])


def sync(data: dict, now: float | None = None) -> dict:
    """Open an unmarked entry for each typed message the list does not hold. Older messages stay out."""
    cwd, transcript = data.get("cwd"), data.get("transcript_path")
    rows = history.load(history.keep(data))
    if not any(r.get("kind") == "report" for r in rows):  # one session works alone: no list
        return read(cwd, transcript)
    with locked(cwd, transcript):
        book = read(cwd, transcript)
        if not book["since"]:
            book["since"] = (now or time.time()) - 3600
        if not book.get("brought"):
            bring_over(book, cwd, transcript)
            book["brought"] = True
        if not book.get("answers"):  # dialog answers count from the first run of this version, older ones stay out
            book["answers"] = (now or time.time()) - 3600
        for old in book["orders"]:  # old messages nobody marked leave the open list, the record keeps the words
            if old["status"] == "unmarked" and old["at"] < (now or time.time()) - OLD_UNMARKED:
                old["status"] = "old"
        held = {key(o["at"], o.get("message", o["text"])) for o in book["orders"]}
        for made in rows:
            since = {"you": book["since"], "answer": max(book["since"], book["answers"])}.get(made["kind"])
            if since is not None and made["at"] >= since and key(made["at"], made["text"]) not in held:
                held.add(key(made["at"], made["text"]))
                entry(book, made["at"], made["sid"], made["text"], made["text"], "unmarked")
        h.write_json(path_of(cwd, transcript), book)
    return book


def one_line(order: dict) -> str:
    text = order["text"] if len(order["text"]) <= TEXT else order["text"][:TEXT] + "..."
    proof = f" (proof: {order['proof'][:80]})" if order["proof"] else ""
    was = f" (was #{order['was']})" if order.get("was") else ""
    return f"#{order['id']} {order['status']}{was} | {text}{proof}"


def how_to_mark() -> str:
    return (f"Mark with `{h.ctl()} order mark demand \"<exact words of the message>\"` (one call per request), "
            "`mark question \"<words>\"`, `mark deadline \"<words>\"` for a date or a full force order (then add "
            f"`{h.ctl()} ledger add schedule \"<what>\" --at \"YYYY-MM-DD HH:MM\" --quote \"<words>\"`, with "
            "--full-force for full force), `mark rule \"<words>\"` for a standing order with no end, or "
            "`mark none \"<words>\"` when the message asks for nothing. A listed demand that is a standing order "
            f"becomes a rule with `{h.ctl()} order rule N`.")


def listing(book: dict, typed: bool = False) -> str:
    open_ = [o for o in book["orders"] if o["status"] in ("open", "unmarked")]
    settled = [o for o in book["orders"] if o["status"] in VERBS + ("answered",)][-SHOW_SETTLED:]
    lines = []
    if typed:
        lines.append(f"[harness demands: mark the message the user typed in this turn before you finish. "
                     f"{how_to_mark()}]")
    if open_ or settled:
        ctl = f"{h.ctl()} order"
        lines.append(f"[harness demands: do the open ones. Close one only with `{ctl} done N --proof \"<words of a "
                     f"tool result or session report made after the message>\"` or `dropped N --proof \"<the "
                     f"user's later words>\"`. A settled one stays settled: do not ask about one, list it as open "
                     f"or offer it again.]")
        lines += [one_line(o) for o in open_[-SHOW_OPEN:]]
        if len(open_) > SHOW_OPEN:
            lines.append(f"{len(open_) - SHOW_OPEN} older ones: `{ctl} list`")
        lines += [one_line(o) for o in settled]
    return "\n".join(lines)[:9500]


def prompt_text(sid: str, book: dict, typed: bool) -> str:
    """The whole list once per session. Later, one short line for a typed message, and the demands that other
    sessions changed. `order list` prints the list on demand."""
    current = {str(o["id"]): o["status"] for o in book["orders"]}
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        state = ctx.session.setdefault("orders", {})
        seen, state["seen"] = state.get("seen"), current
        ctx.save()
    if seen is None:
        return listing(book, typed)
    lines = []
    if typed:
        lines.append(f"[harness demands: mark this message with `{h.ctl()} order mark {'|'.join(MARKS)} "
                     "\"<its exact words>\"`.]")
    changed = [o for o in book["orders"] if o["sid"] != sid and o["status"] in ("open", "rule") + VERBS
               and seen.get(str(o["id"])) != o["status"]]
    if changed:
        lines += ["[harness demands: changed by another session.]", *(one_line(o) for o in changed[-SHOW_OPEN:])]
    return "\n".join(lines)


def forget(sid: str) -> None:
    """After a compaction the list left the context, so the next message brings the whole list again."""
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        ctx.session.get("orders", {}).pop("seen", None)
        ctx.save()


def mark(data: dict, kind: str, quote: str) -> str:
    """Label a typed message by exact words from it. No other text enters the list."""
    cwd, transcript, sid = data.get("cwd"), data.get("transcript_path"), data.get("session_id")
    quote = " ".join(quote.split())
    sync(data)
    with locked(cwd, transcript):
        book = read(cwd, transcript)
        has = [o for o in book["orders"] if quote and quote in o.get("message", o["text"])]
        has = [o for o in has if len(quote) >= MIN_QUOTE or quote == o.get("message", o["text"])]
        if not has:
            return (f"no typed message holds those words; quote the message exactly, {MIN_QUOTE} characters "
                    "or more")
        # this session's unmarked message first, then the newest
        best = max(has, key=lambda o: (o["sid"] == sid and o["status"] == "unmarked", o["sid"] == sid, o["at"]))
        message = best.get("message", best["text"])
        same = [o for o in book["orders"] if o.get("message", o["text"]) == message and o["at"] == best["at"]]
        waiting = next((o for o in same if o["status"] == "unmarked"), None)
        if kind in ("demand", "rule"):
            repeat = next((o for o in same if o is not waiting and o["text"] == quote), None)
            if repeat and kind == "demand":
                return f"order #{repeat['id']} already holds those words"
            made = repeat or waiting or entry(book, best["at"], best["sid"], message, quote, "open")
            if made["status"] in ("unmarked", "open"):
                made.update(text=quote, status="open", sid=sid)
        elif waiting:
            made = waiting
            made.update(status=kind, sid=sid)
        else:
            return f"order #{best['id']} is already marked"
        h.write_json(path_of(cwd, transcript), book)
    return as_rule(data, made["id"]) if kind == "rule" else f"order #{made['id']}: {kind}"


def as_rule(data: dict, number: int) -> str:
    """Move a listed message to the ledger's rules. A rule never finishes, so the open list holds no rule."""
    import book as ledger_book
    cwd, transcript, sid = data.get("cwd"), data.get("transcript_path"), data.get("session_id")
    order = next((o for o in read(cwd, transcript)["orders"] if o["id"] == number), None)
    if not order:
        return f"no order #{number}"
    if order["status"] not in ("open", "unmarked"):
        return f"order #{number} is already {order['status']}"
    said = ledger_book.add_item(data, "rule", "", quote=order["text"])
    if not said.startswith("R-"):
        return f"order #{number} stays listed: {said}"
    with locked(cwd, transcript):
        book = read(cwd, transcript)
        for held in book["orders"]:
            if held["id"] == number:
                held.update(status="rule", sid=sid, proof=said, claim=None)
        h.write_json(path_of(cwd, transcript), book)
    return f"order #{number}: rule {said}"


# ---------------------------------------------------------------- closing and proof

def claim(cwd, number: int, verb: str, proof: str, sid: str, transcript=None) -> str:
    """Note a session's claim. The Stop hook of that session checks it."""
    with locked(cwd, transcript):
        book = read(cwd, transcript)
        order = next((o for o in book["orders"] if o["id"] == number), None)
        if not order:
            return f"no order #{number}"
        if order["status"] not in ("open", "unmarked"):
            return f"order #{number} is already {order['status']}"
        proof = " ".join(proof.split())
        if len(proof) < MIN_PROOF:
            return f"--proof needs {MIN_PROOF} characters or more, copied from the evidence"
        order["claim"] = {"verb": verb, "proof": proof, "sid": sid, "at": time.time()}
        h.write_json(path_of(cwd, transcript), book)
    return f"order #{number}: {verb} noted, the proof is checked when the turn ends"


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


def filed(data: dict, order: dict) -> bool:
    """Whether a schedule line quotes a message marked as a deadline."""
    import book
    return any(i["kind"] == "schedule" and any("row" in r for r in i["refs"]) and i["at"] >= order["at"]
               for i in book.items(book.folder(data)))


def check(data: dict) -> str:
    """Settle this session's claims and marks. Returns the reason to refuse the turn end, or nothing."""
    sid, cwd = data.get("session_id"), data.get("cwd")
    sync(data)
    transcript = data.get("transcript_path")
    refused, untouched, unmarked, undated = [], [], [], []
    with locked(cwd, transcript):
        book = read(cwd, transcript)
        for order in book["orders"]:
            made = order.get("claim")
            if order["status"] in ("open", "unmarked") and made and made["sid"] == sid:
                order["claim"] = None
                if proven(order, made, data):
                    order.update(status=made["verb"], proof=made["proof"])
                else:
                    refused.append(f"#{order['id']}")
            if order["sid"] != sid:
                continue
            if order["status"] == "question":
                order["status"] = "answered"  # the turn ends with the reply
            elif order["status"] == "deadline":
                if filed(data, order):
                    order["status"] = "filed"
                elif order.get("asks", 0) < ASKS:
                    order["asks"] = order.get("asks", 0) + 1
                    undated.append(one_line(order))
            elif order["status"] == "unmarked" and order.get("asks", 0) < ASKS:
                order["asks"] = order.get("asks", 0) + 1
                unmarked.append(one_line(order))
            elif order["status"] == "open" and not order["nagged"]:
                order["nagged"] = True
                untouched.append(one_line(order))
        h.write_json(path_of(cwd, transcript), book)
    if data.get("stop_hook_active"):
        refused, untouched = [], []
    if not (refused or untouched or unmarked or undated):
        return ""
    reason = "harness demands: "
    if undated:
        reason += ("these deadlines of the user have no schedule line:\n" + "\n".join(undated[-4:])
                   + f"\nAdd each with `{h.ctl()} ledger add schedule` and --quote of the same words. ")
    if unmarked:
        reason += "these messages of the user have no mark:\n" + "\n".join(unmarked[-8:]) + f"\n{how_to_mark()} "
    if refused:
        reason += (f"the proof of {', '.join(refused)} was not found after the message, so it stays open. "
                   "Do the work and copy the proof from its real output, or say that the demand is open. ")
    if untouched:
        reason += ("These demands of the user are open:\n" + "\n".join(untouched[-8:]) + "\nDo each now, close it "
                   f"with `{h.ctl()} order`, or tell the user it stays open. Claim nothing as done without that.")
    return reason


# ---------------------------------------------------------------- the watchdog

def idle_orders(data: dict) -> list[dict]:
    """The open orders of a session the user last typed to. None for a session that was stopped or stood down."""
    import ask
    sid, cwd, transcript = data.get("session_id"), data.get("cwd"), data.get("transcript_path")
    rows = history.load(history.record_path(cwd, transcript))
    typed = [r for r in rows if r.get("kind") == "you"]
    if not typed or typed[-1]["sid"] != sid or ask.stopped(typed[-1]["text"]) or ask.quiet(typed[-1]["text"]):
        return []
    if ledger.Ctx(sid).session.get("sprint", {}).get("stood_down"):
        return []
    return [o for o in read(cwd, transcript)["orders"] if o["status"] == "open"]


def wake(data: dict, sleep=time.sleep) -> str:
    """Wake the session the user last typed to, when it sits idle with open orders. A sprint has its own wake."""
    armed = arm(data)
    if not armed:
        return ""
    sleep(armed["seconds"])
    return decide(data, armed)


def arm(data: dict) -> dict:
    """The mark of one wait, or nothing when the session needs no wake. A newer wait replaces the mark."""
    import sprint
    sid = data.get("session_id")
    if not sid or data.get("agent_id") or sprint.settings(data.get("cwd")) or not idle_orders(data):
        return {}
    armed = {"token": time.time_ns(), "start": time.time(), "seconds": WAKE_MINUTES * 60}
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        ctx.session.setdefault("orders", {})["token"] = armed["token"]
        ctx.save()
    return armed


def decide(data: dict, armed: dict) -> str:
    """The wake message after the wait, or nothing."""
    import sprint
    sid, token = data.get("session_id"), armed["token"]
    if sprint.busy_since(data.get("transcript_path"), armed["start"]):
        return ""
    open_ = idle_orders(data)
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
    if h.gates_off() or action not in ("show", "check", "wake", "arm", "decide"):
        return 0
    if action in ("wake", "arm", "decide"):
        return ledger.light_wait(action, __file__, "orders", arm, decide)
    data = h.read_stdin_json()
    if not data.get("session_id") or data.get("agent_id"):
        return 0
    if action == "show":
        book = sync(data)  # the ledger hooks give the list at a session start
        if data.get("source") in ("compact", "clear"):
            forget(data["session_id"])
        if data.get("hook_event_name") == "UserPromptSubmit" and book["since"]:
            text = prompt_text(data["session_id"], book, rotation.typed(str(data.get("prompt", ""))))
            if text:
                print(text)
    elif action == "check":
        reason = check(data)
        said = {"decision": "block", "reason": reason} if reason else {}
        since = read(data.get("cwd"), data.get("transcript_path"))["since"]
        warning = history.audit(data, since) if since else ""
        if warning:
            said["systemMessage"] = warning
        if said:
            print(json.dumps(said))
    return 0


if __name__ == "__main__":
    h.hook_safe(main)
