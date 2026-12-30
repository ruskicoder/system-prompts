"""The plan of the day as data: time slots in the ledger, on the board, at the turn end and in one status text.

A planner writes one Markdown table with the columns Time, Who, Item, Proof, Drop rule, Needs the user.

    harnessctl.py plan load FILE --day 2026-12-30      copy the rows word for word, or refuse and name the bad row
    harnessctl.py plan status                          the status text the Stop hook shows
    harnessctl.py plan done L-14 --proof "words"       words of a tool result or a session report after the load
    harnessctl.py plan drop L-14 [--quote W] | move L-14 --at TIME --quote W | add --time T --who W --item I --quote W
    harnessctl.py plan accept --quote W | keep 181     the user's yes for user rows; an order that changes no slot

A slot is an item of the kind `slot` in items.jsonl. A change is a row of the kind `slot-event`, so a slot keeps
its number. The hooks act for the session line that loaded the plan, and stay silent without a plan.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import time

import harness_lib as h
import history
import ledger
from focus import clip

COLUMNS = ("time", "who", "item", "proof", "drop rule", "needs the user")
EMPTY = ("", "-", "none", "no", "n/a", "not applicable")
CLOCK = r"([01]?\d|2[0-3]):([0-5]\d)"
SPAN = re.compile(rf"^{CLOCK}(?:\s*(?:to|-|\u2013)\s*{CLOCK})?$")
CELL = re.compile(r"(?<!\\)\|")
POINT_MINUTES = 30  # length of a slot that names one time only
WAIT_MINUTES, STATUS_MINUTES = 15, 30
HALF_DAY = 12 * 60
SHOWN, STATUS_ROWS = 3, 5  # rows per state on the board and in the status
CLOSED = ("done", "dropped", "replaced")


# ---------------------------------------------------------------- the table

def cells(line: str) -> list[str]:
    return [part.strip().replace("\\|", "|") for part in CELL.split(line.strip().strip("|"))]


def table(text: str) -> list[tuple[int, str]]:
    """The body lines of the plan table with their line numbers. Empty without a table with the six columns."""
    out, inside = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if not line.lstrip().startswith("|"):
            if inside:
                break
            continue
        if inside:
            if not re.fullmatch(r"[|:\-\s]+", line.strip()):
                out.append((number, line))
        elif tuple(c.lower() for c in cells(line)) == COLUMNS:
            inside = True
    return out


def digest(lines: list[tuple[int, str]]) -> str:
    return hashlib.sha1("\n".join(line for _, line in lines).encode("utf-8", "replace")).hexdigest()


def span(text: str) -> tuple[int, int] | None:
    """Start minute of the day and length in minutes. Merged times such as "22:20, 00:10" are no span."""
    found = SPAN.match(text.strip())
    if not found:
        return None
    first, second = found.group(1, 2), found.group(3, 4)
    start = int(first[0]) * 60 + int(first[1])
    if second[0] is None:
        return start, POINT_MINUTES
    return start, (int(second[0]) * 60 + int(second[1]) - start) % (24 * 60)


def moment(day: dt.date, minute: int) -> float:
    day += dt.timedelta(days=minute // 1440)
    return dt.datetime.combine(day, dt.time(minute % 1440 // 60, minute % 60)).timestamp()


def made(when: list, given: dict, source) -> dict | str:
    """One slot from the cells of a row, or the reason the row is refused."""
    if not given["who"] or not given["item"]:
        return "Who and Item need a text"
    needs = "" if given["needs"].lower() in EMPTY else given["needs"]
    user = bool(needs) or bool(re.search(r"\buser\b", given["who"], re.I))
    if user and not needs:
        return 'the row gives work to the user, and "Needs the user" holds no reason'
    return {"start": when[0], "end": when[1], "who": given["who"], "text": given["item"], "proof": given["proof"],
            "drop": given["drop"], "needs": needs, "user": user, "refs": [source]}


def parse(path, day: dt.date) -> tuple[list[dict], str, str]:
    """(slots, digest, refusal). A start more than half a day before the row above belongs to the next day."""
    lines = table(path.read_text(encoding="utf-8", errors="replace"))
    if not lines:
        return [], "", "no table with the columns Time, Who, Item, Proof, Drop rule, Needs the user"
    out, last, later = [], None, 0
    for number, line in lines:
        row = cells(line)
        where = f"line {number}, row \"{clip(row[0], 30)}\""
        if len(row) != len(COLUMNS):
            return [], "", f"{where}: {len(row)} cells, the table has {len(COLUMNS)} columns"
        found = span(row[0])
        if not found or not found[1]:
            return [], "", f'{where}: the time must be one start and one end, like "21:10 to 21:45", or one time'
        if last is not None and last - found[0] > HALF_DAY:
            later += 1440
        last = found[0]
        start = moment(day, later + found[0])
        slot = made([start, start + found[1] * 60], dict(zip(("time", "who", "item", "proof", "drop", "needs"), row)),
                    {"file": str(path), "line": number})
        if isinstance(slot, str):
            return [], "", f"{where}: {slot}"
        out.append(slot)
    return out, digest(lines), ""


# ---------------------------------------------------------------- the slots in the ledger

def here_of(data: dict):
    import book
    return book.folder(data)


def state(here) -> dict:
    """{"load", "slots", "events"}: the plan in force, or an empty load."""
    import book
    found = {"load": {}, "slots": {}, "events": []}
    for row in book.items(here):
        if row.get("kind") == "slot":
            found["slots"][row["id"]] = dict(row, state="open", said="", planned=row["start"])
        elif row.get("kind") == "slot-event":
            found["events"].append(row)
            slot = found["slots"].get(row.get("slot"))
            if row["do"] == "load":
                found["load"] = row
            elif slot and row["do"] == "move":
                slot.update(start=row["start"], end=row["end"])
            elif slot and row["do"] == "accept":
                slot["accepted"] = True
            elif slot and row["do"] in CLOSED:
                slot.update(state=row["do"], said=row.get("said", ""))
    return found


def open_slots(plan: dict) -> list[dict]:
    return sorted((s for s in plan["slots"].values() if s["state"] == "open"), key=lambda s: (s["start"], s["end"]))


def stage(slot: dict, now: float) -> str:
    return "LATE" if slot["end"] <= now else "NOW" if slot["start"] <= now else "NEXT"


def line_name(data: dict) -> str:
    return history.line_of(history.title_of(data.get("transcript_path"), str(data.get("session_id"))))


def write(here, rows: list[dict]) -> None:
    import book
    book.private(here / "items.jsonl", "".join(json.dumps(r) + "\n" for r in rows), "a")


@contextlib.contextmanager
def held(data: dict):
    """The ledger folder under the lock the other ledger writers take."""
    import book
    here = book.ready(data)
    with h.lock(f"book-{h.safe_name(str(here))[-80:]}", timeout=8.0, stale=60.0):
        yield here


def event(data: dict, do: str, slot: str = "", **more) -> dict:
    return {"id": f"{slot or 'plan'} {do}", "kind": "slot-event", "do": do, "slot": slot, "at": time.time(),
            "sid": data.get("session_id"), "text": "", "why": "", "status": "", "replaces": "", "refs": [], **more}


def as_item(data: dict, number: int, slot: dict) -> dict:
    return {"id": f"L-{number}", "kind": "slot", "at": time.time(), "sid": data.get("session_id"), "why": "",
            "status": "", "replaces": "", **slot}


def quoted(data: dict, quote: str, after: float = 0.0) -> dict | None:
    """The newest typed message or dialog answer that holds the words."""
    quote = " ".join(quote.split())
    rows = history.load(history.keep(data))
    said = [r for r in rows if r["kind"] in ("you", "answer") and r["at"] >= after and quote and quote in r["text"]]
    return said[-1] if said else None


NOT_TYPED = "the user never typed those words{}; quote a message or a dialog answer exactly"


# ---------------------------------------------------------------- the commands

def load(data: dict, name: str, day: str) -> str:
    try:
        date = dt.date.fromisoformat(day)
    except ValueError:
        return 'refused: --day needs a date like "2026-12-30"'
    path = h.Path(os.path.abspath(name))
    if not path.is_file():
        return f"refused: no file {path}"
    slots, mark, refusal = parse(path, date)
    if refusal:
        return f"refused, nothing loaded: {refusal}"
    with held(data) as here:
        plan = state(here)
        # A row that is in force already keeps its number, its state and its move.
        known = {(s["planned"], s["who"], s["text"], s["proof"], s["drop"], s["needs"]): s
                 for s in plan["slots"].values() if s["state"] != "replaced"}
        number, rows, kept = len(plan["slots"]), [], set()
        for slot in slots:
            old = known.get((slot["start"], slot["who"], slot["text"], slot["proof"], slot["drop"], slot["needs"]))
            if old:
                kept.add(old["id"])
                continue
            number += 1
            rows.append(as_item(data, number, slot))
        gone = [s for s in open_slots(plan) if s["id"] not in kept]
        rows += [event(data, "replaced", s["id"]) for s in gone]
        rows.append(event(data, "load", file=str(path), digest=mark, line=line_name(data)))
        write(here, rows)
    out = f"plan: loaded {len(slots)} rows, {len(slots) - len(kept)} new, from {path}"
    if gone:
        out += "\nreplaced, these slots were open: " + "; ".join(f"{s['id']} {clip(s['text'], 60)}" for s in gone)
    return out


def proven(data: dict, slot: dict, proof: str) -> bool:
    """`orders.proven`, without the results of calls that print the plan itself."""
    import orders
    rows = history.load(history.keep(data))
    if any(r["kind"] == "report" and r["at"] > slot["at"] and proof in r["text"] for r in rows):
        return True
    own = (json.dumps(proof)[1:-1], "plan done", "plan load", "plan status", "LEDGER.md", "items.jsonl",
           *(os.path.basename(r["file"]) for r in slot["refs"] if "file" in r))
    return any(proof in result and not any(part in call for part in own)
               for result, call in orders.evidence(data.get("transcript_path"), slot["at"]))


def change(data: dict, do: str, number: str, proof: str = "", at: str = "", quote: str = "") -> str:
    """Close or move one slot."""
    import orders
    slot = state(here_of(data))["slots"].get(number)
    if not slot:
        return f"refused: no slot {number}"
    if slot["state"] != "open":
        return f"refused: {number} is already {slot['state']}"
    said, more = " ".join((proof if do == "done" else quote).split()), {}
    if do == "done":
        if len(said) < orders.MIN_PROOF:
            return f"refused: --proof needs {orders.MIN_PROOF} characters or more, copied from the evidence"
        if not proven(data, slot, said):
            return "refused: no tool result or session report after the plan load holds those words"
    elif do == "move" or said:
        source = quoted(data, said)
        if not source:
            return "refused: " + NOT_TYPED.format("")
        more["refs"] = [{"row": source["n"]}]
    if do == "move":
        times = target(at, slot, time.time())
        if not times:
            return 'refused: --at needs a time like "21:45", "21:45 to 22:15" or "2026-12-31 08:30"'
        more.update(start=times[0], end=times[1])
    with held(data) as here:
        write(here, [event(data, {"drop": "dropped"}.get(do, do), number, said=said, **more)])
    return f"plan: {number} {do}" + (f" to {when(more)}" if do == "move" else "")


def target(at: str, slot: dict | None, now: float) -> tuple[float, float] | None:
    """The new start and end. A bare time is the next one ahead, counted from half an hour ago."""
    length = slot["end"] - slot["start"] if slot else POINT_MINUTES * 60
    day, _, rest = at.strip().partition(" ")
    try:
        date = dt.date.fromisoformat(day)
    except ValueError:
        date, rest = None, at
    found = span(rest)
    if not found or not found[1]:
        return None
    if rest.count(":") > 1:
        length = found[1] * 60
    if date is None:
        date = dt.date.fromtimestamp(now)
        if moment(date, found[0]) < now - 1800:
            date += dt.timedelta(days=1)
    start = moment(date, found[0])
    return start, start + length


def add(data: dict, given: dict, quote: str) -> str:
    """One new slot, for a later order of the user."""
    source = quoted(data, quote)
    if not source:
        return "refused: " + NOT_TYPED.format("")
    times = target(given.pop("time"), None, time.time())
    if not times:
        return 'refused: --time needs a time like "21:10 to 21:45"'
    slot = made(list(times), given, {"row": source["n"]})
    if isinstance(slot, str):
        return f"refused: {slot}"
    with held(data) as here:
        plan = state(here)
        if not plan["load"]:
            return "refused: no plan is loaded"
        number = len(plan["slots"]) + 1
        write(here, [as_item(data, number, slot), event(data, "add", f"L-{number}", said=" ".join(quote.split()))])
    return f"plan: L-{number} added, {when(slot)}"


def accept(data: dict, quote: str) -> str:
    """The user's yes for the rows that give work to the user."""
    plan = state(here_of(data))
    waiting = [s for s in open_slots(plan) if s["user"] and not s.get("accepted")]
    if not waiting:
        return "refused: no user row waits for a yes"
    source = quoted(data, quote, after=max(s["at"] for s in waiting))
    if not source:
        return "refused: " + NOT_TYPED.format(" after the plan load")
    with held(data) as here:
        write(here, [event(data, "accept", s["id"], refs=[{"row": source["n"]}]) for s in waiting])
    return f"plan: accepted {', '.join(s['id'] for s in waiting)}"


def keep(data: dict, number: int) -> str:
    """The session read an order and changes no slot."""
    import orders
    if not any(o["id"] == number for o in orders.read(data.get("cwd"), data.get("transcript_path"))["orders"]):
        return f"refused: no order #{number}"
    with held(data) as here:
        write(here, [event(data, "keep", order=number)])
    return f"plan: order #{number} changes no slot"


# ---------------------------------------------------------------- the texts

def clock(at: float) -> str:
    return dt.datetime.fromtimestamp(at).strftime("%H:%M")


def when(slot: dict) -> str:
    return f"{clock(slot['start'])} to {clock(slot['end'])}"


def split(plan: dict, now: float) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"LATE": [], "NOW": [], "NEXT": []}
    for slot in open_slots(plan):
        out[stage(slot, now)].append(slot)
    return out


def owner(slot: dict) -> str:
    """The Who cell, with the user named when the row needs the user."""
    return slot["who"] + ("" if not slot["user"] or re.search(r"\buser\b", slot["who"], re.I) else ", user")


def changed_file(plan: dict) -> bool:
    try:
        return digest(table(h.Path(plan["load"]["file"]).read_text(encoding="utf-8", errors="replace"))) \
            != plan["load"]["digest"]
    except OSError:
        return True


def board(here, now: float) -> str:
    """The open slots around the clock in one line, or nothing without a plan."""
    plan = state(here)
    if not plan["load"]:
        return ""
    found, out = split(plan, now), []
    for slot in found["LATE"][:SHOWN]:
        out.append(f"LATE {slot['id']} {clock(slot['start'])} {clip(slot['text'], 50)}")
    for slot in found["NOW"][:SHOWN]:
        proof = f" proof \"{clip(slot['proof'], 30)}\"" if slot["proof"] else ""
        out.append(f"NOW {slot['id']} {when(slot)} {clip(slot['text'], 60)} ({clip(owner(slot), 30)}){proof}")
    more = sum(max(0, len(found[key]) - SHOWN) for key in ("LATE", "NOW"))
    if more:
        out.append(f"{more} more in the Plan part of LEDGER.md")
    for slot in found["NEXT"][:1]:
        out.append(f"NEXT {slot['id']} {clock(slot['start'])} {clip(slot['text'], 40)}")
    if changed_file(plan):
        out.append("plan file changed, load again")
    return "plan: " + (" | ".join(out) or "no open slot")


def ledger_lines(here, places: dict, now: float | None = None) -> list[str]:
    """The Plan part of LEDGER.md: each open slot with its cells and its source."""
    import book
    now, out = now or time.time(), []
    for slot in open_slots(state(here)):
        parts = [f"- **{slot['id']}** {stage(slot, now)} {book.stamp(slot['start'])} to {clock(slot['end'])} "
                 f"{clip(slot['text'], book.LINE)}", clip(owner(slot), 60)]
        parts += [f"{name}: {clip(slot[key], 80)}" for key, name in
                  (("proof", "proof"), ("drop", "drop rule"), ("needs", "needs the user")) if slot[key]]
        out.append(" | ".join(parts) + " " + " ".join(book.link(r, here, places) for r in slot["refs"]))
    return out


def shown_path(here):
    return here / "plan-state.json"


def status(here, now: float | None = None) -> str:
    """The status text, built from the slots alone."""
    now = now or time.time()
    plan = state(here)
    if not plan["load"]:
        return ""
    found, out = split(plan, now), [f"Plan {dt.datetime.fromtimestamp(now).strftime('%d/%m %H:%M')}"]
    for slot in found["LATE"][:STATUS_ROWS]:
        out.append(f"LATE {slot['id']} {clock(slot['start'])} {clip(slot['text'], 80)} | {clip(owner(slot), 40)} | "
                   f"{int((now - slot['end']) // 60)} min over")
    for slot in found["NOW"][:STATUS_ROWS]:
        out.append(f"NOW  {slot['id']} {when(slot)} {clip(slot['text'], 80)} | {clip(owner(slot), 40)}")
    more = sum(max(0, len(found[key]) - STATUS_ROWS) for key in ("LATE", "NOW"))
    if more:
        out.append(f"{more} more late or running")
    for slot in found["NEXT"][:1]:
        out.append(f"NEXT {slot['id']} {clock(slot['start'])} {clip(slot['text'], 80)} | {clip(owner(slot), 40)}")
    needed = [s for s in found["LATE"] + found["NOW"] if s["user"]]
    if needed:
        out.append("Needs you: " + ", ".join(f"{s['id']} (\"{clip(s['needs'], 60)}\")" for s in needed))
    since = (h.read_json(shown_path(here), {}) or {}).get("shown_at", 0)
    news = [e for e in plan["events"] if e["at"] > since and e["do"] in ("done", "dropped", "move", "add")]
    if news:
        said = ", ".join(f"{e['slot']} {'moved' if e['do'] == 'move' else e['do']}"
                         + (f" (\"{clip(e['said'], 40)}\")" if e.get("said") else "") for e in news[-6:])
        out.append(f"Changed since {clock(since or plan['load']['at'])}: {said}")
    return "\n".join(out)


# ---------------------------------------------------------------- the turn end

def mine(data: dict) -> bool:
    """Whether this session leads the plan: the line that loaded it, with the ledger read and a tool used since.
    A waiting standby, a session that stood down and a session the user stopped do not."""
    here = here_of(data)
    if not (here / "items.jsonl").is_file():
        return False
    plan = state(here)
    if not plan["load"] or line_name(data) != plan["load"].get("line"):
        return False
    session = ledger.Ctx(str(data.get("session_id"))).session
    book, sprint = session.get("book", {}), session.get("sprint", {})
    return bool(book.get("read") and book.get("worked")) and not (sprint.get("stood_down") or sprint.get("paused"))


def due(data: dict, plan: dict, now: float) -> list[tuple[str, str]]:
    """What the session has to settle, as (key, text). A key is asked once."""
    import orders
    ctl, sid, out = f"{h.ctl()} plan", str(data.get("session_id")), []
    rows = history.load(history.record_path(data.get("cwd"), data.get("transcript_path")))
    typed = [r["at"] for r in rows if r["sid"] == sid and r["kind"] in ("you", "answer")]
    for slot in open_slots(plan):
        name = slot["id"]
        if slot["end"] <= now:
            out.append((f"end {name} {slot['end']:.0f}", f"{name} ended {clock(slot['end'])} with no proof."))
        elif slot["user"] and now - slot["start"] >= WAIT_MINUTES * 60 and not any(at >= slot["start"] for at in typed):
            out.append((f"wait {name} {slot['start']:.0f}",
                        f"{name} waits for the user since {clock(slot['start'])}. The user typed nothing here since "
                        f"then. Reason on file: \"{clip(slot['needs'], 120)}\". Give the step to a lead when a lead "
                        "can do the step. Otherwise put one question in the next-step box."))
    unasked = [s for s in open_slots(plan) if s["user"] and not s.get("accepted")]
    if unasked:
        listed = "; ".join(f"{s['id']} {clip(s['text'], 60)} (\"{clip(s['needs'], 60)}\")" for s in unasked[:8])
        out.append((f"accept {' '.join(s['id'] for s in unasked)}",
                    f"{len(unasked)} {'row gives' if len(unasked) == 1 else 'rows give'} work to the user without the "
                    f"user's yes: {listed}. Show the rows with reasons in one question, then run `{ctl} accept "
                    "--quote \"<words>\"`."))
    settled = {e.get("order") for e in plan["events"] if e["do"] == "keep"}
    words = [e["said"] for e in plan["events"] if e["do"] in ("move", "add", "dropped") and e.get("said")]
    for order in orders.read(data.get("cwd"), data.get("transcript_path"))["orders"]:
        if order["sid"] != sid or order["at"] <= plan["load"]["at"] or order["id"] in settled \
                or order["status"] not in ("open", "rule", "deadline", "filed") \
                or any(w in order.get("message", order["text"]) for w in words):
            continue
        out.append((f"order {order['id']}",
                    f"order #{order['id']} came after the plan load: \"{clip(order['text'], 80)}\". Run `{ctl} move`, "
                    f"`drop` or `add` with --quote for each slot the order changes, or `{ctl} keep {order['id']}`. The "
                    "user's later words win."))
    return out


def check(data: dict, now: float | None = None) -> str:
    """The reason to refuse the turn end, or nothing. Each text comes once."""
    now = now or time.time()
    if not mine(data):
        return ""
    with held(data) as here:
        plan, path = state(here), shown_path(here)
        held_state = h.read_json(path, {}) or {}
        asked = held_state.setdefault("asked", [])
        fresh = [(key, text) for key, text in due(data, plan, now) if key not in asked]
        if fresh:
            asked += [key for key, _ in fresh]
            h.write_json(path, held_state)
    ended = [text for key, text in fresh if key.startswith("end ")]
    parts = [text for key, text in fresh if not key.startswith("end ")]
    if ended:  # many slots can end while the session sleeps, so the commands come once
        parts.insert(0, f"{' '.join(ended)} Run `{h.ctl()} plan done <slot> --proof \"<words of a tool result or lead "
                        "report>\"`, `plan drop <slot>`, or `plan move <slot> --at <time> --quote \"<the user's "
                        "words>\"`.")
    return "\n".join(f"harness plan: {part}" for part in parts)


def report(data: dict, now: float | None = None) -> str:
    """The status for the user after a slot changed state or 30 minutes, or nothing."""
    import book
    now = now or time.time()
    if not mine(data):
        return ""
    with held(data) as here:
        plan, path = state(here), shown_path(here)
        held_state = h.read_json(path, {}) or {}
        faults = sum(1 for i in book.items(here) if i["kind"] == "problem")
        mark = json.dumps([[s["id"], s["start"], stage(s, now)] for s in open_slots(plan)] + [faults])
        early = now - held_state.get("shown_at", 0) < STATUS_MINUTES * 60
        if held_state.get("mark") == mark and (early or not open_slots(plan)):
            return ""
        text = status(here, now)
        held_state.update(mark=mark, shown_at=now)
        h.write_json(path, held_state)
    return text
