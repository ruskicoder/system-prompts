"""The linked ledger in <project>/ignore/ledger/: a short file an orchestrator must read, and the full text
it links to.

    LEDGER.md          generated: capsule, the user's rules, open demands, threads, problems, decisions, next move
    turns/DATE.md      the full conversation of a day, one numbered line per row
    items.jsonl        the lines sessions added, append only; a new item replaces an old one
    plan-state.json    which plan texts were asked, and when the last status was shown (plan.py)

The layout follows the `recall` and `show-me-your-work` skills of cursor/plugins pstack (MIT, Lauren Tan).
Every item links to a row, a file line, a commit or a pull request that resolves.

    book.py brief      SessionStart hook: refresh the files and name the ledger to read
    book.py gate       PreToolUse hook: an orchestrator reads the whole ledger before any other tool
    book.py check      Stop hook: the read, a line for each dialog answer, commit or pull request, the plan slots
                       that need an answer, and the plan status shown to the user
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

import harness_lib as h
import history
import ledger
import rotation
import sprint

KINDS = {"summary": "S", "rule": "R", "thread": "T", "problem": "P", "decision": "D", "next": "N", "schedule": "A",
         "proposal": "I"}
# A task message to another session is at least this long; shorter ones are replies and notes.
TASK_CHARS = 300
SENDS = ("SendMessage", "__send_message", "__start_session")
STATUS = ("merged", "open PR", "in flight", "verified, uncommitted", "reverted", "planned, not started")
CAP = 40_000  # characters of LEDGER.md, about 10k tokens: one Read call takes the whole file
LINE, ASKS, NEWEST = 200, 3, 5
NOTE_DEPTH = 3  # folders below ignore/ that the note list looks into
BOARD, SILENT_MINUTES, SILENT_HOURS, REPORT_MINUTES = 900, 15, 6, 30
DUE = re.compile(r"^ran .*(?:git (?:-C \S+ )?(?:commit|merge)|gh pr (?:create|merge))\b")


# ---------------------------------------------------------------- where

def root_of(data: dict):
    """The folder the session started in. A `cd` changes the hook's folder, not the project."""
    start = ""
    try:
        with open(data.get("transcript_path"), "rb") as handle:
            for raw in handle:
                if b'"cwd"' in raw:
                    start = str(json.loads(raw).get("cwd") or "")
                    if start:
                        break
    except (OSError, TypeError, ValueError):
        pass
    start = re.sub(r"[/\\]\.claude[/\\]worktrees[/\\].*$", "", start or str(data.get("cwd") or "."))
    return h.Path(h.git_root(start) or start)


def folder(data: dict):
    return root_of(data) / "ignore" / "ledger"


def ready(data: dict):
    """The ledger folder, ignored by git whatever the project's own rules say."""
    here = folder(data)
    (here / "turns").mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (here / ".gitignore").exists():
        (here / ".gitignore").write_text("*\n", encoding="utf-8")
    return here


def private(path, text: str, mode: str = "w") -> None:
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if mode == "a" else os.O_TRUNC)
    with os.fdopen(os.open(path, flags, 0o600), mode, encoding="utf-8") as handle:
        handle.write(text)


def items(here) -> list[dict]:
    return history.load(here / "items.jsonl")


# ---------------------------------------------------------------- the day files

def write_days(here, rows: list[dict]) -> dict:
    """Append the rows the day files do not hold. Returns row number -> [file name, line]."""
    state = h.read_json(here / "state.json", {}) or {}
    places, done = state.get("places", {}), state.get("written", 0)
    days: dict[str, list] = {}
    for made in sorted((r for r in rows if r.get("n", 0) > done), key=lambda r: r["n"]):
        days.setdefault(dt.datetime.fromtimestamp(made["at"]).strftime("%Y-%m-%d"), []).append(made)
    for day, fresh in days.items():
        path = here / "turns" / f"{day}.md"
        count = path.read_bytes().count(b"\n") if path.exists() else 0
        for offset, made in enumerate(fresh, 1):
            places[str(made["n"])] = [f"turns/{day}.md", count + offset]
        private(path, "".join(f"[r{m['n']}] {history.line(m).split('] ', 1)[1]}\n" for m in fresh), "a")
    state.update(places=places, written=max([done] + [r.get("n", 0) for r in rows]),
                 managers=sorted(history.managers(rows)))
    h.write_json(here / "state.json", state)
    return places


# ---------------------------------------------------------------- adding an item

def resolve(ref: str, root, rows: list[dict]) -> dict | None:
    """The link of one piece of evidence, or nothing when the evidence does not exist."""
    if re.fullmatch(r"#\d+", ref) or re.fullmatch(r"https://\S+/pull/\d+", ref):
        number = ref.rsplit("#", 1)[-1].rsplit("/", 1)[-1]
        seen = any(f"#{number}" in r["text"] or f"/pull/{number}" in r["text"] for r in rows)
        return {"pr": ref} if seen or ref.startswith("https://") else None
    if re.fullmatch(r"[0-9a-f]{7,40}", ref):
        found = subprocess.run(["git", "-C", str(root), "cat-file", "-e", f"{ref}^{{commit}}"],
                               capture_output=True, timeout=10)
        return {"commit": ref} if not found.returncode else None
    name, _, at = ref.partition(":")
    path = h.Path(name) if os.path.isabs(name) else root / name
    if not path.is_file() or (at and not at.isdigit()):
        return None
    if at and not 1 <= int(at) <= path.read_bytes().count(b"\n") + 1:
        return None
    return {"file": str(path), "line": int(at) if at else 0}


def add_item(data: dict, kind: str, text: str, quote: str = "", why: str = "", evidence=(), status: str = "",
             replaces: str = "", at: str = "", full_force: bool = False) -> str:
    """Add one line to the ledger. Returns its number, or the reason it was refused."""
    if kind not in KINDS:
        return f"kind must be one of {', '.join(KINDS)}"
    quote, text = " ".join(quote.split()), " ".join(text.split())
    if kind == "rule":
        text = quote  # a rule is the user's words and nothing else
    if not text or (kind != "rule" and len(text) > LINE):
        return f"the line needs 1 to {LINE} characters" if kind != "rule" else "a rule needs --quote"
    if kind == "thread" and not status.startswith(STATUS):
        return f"a thread needs --status starting with one of: {', '.join(STATUS)}"
    due = sprint.deadline(at) if at else None
    if kind == "schedule" and due is None and status != "done":
        return 'a schedule line needs --at like "2026-12-29 19:30", or --status done with --replaces'
    if full_force and (kind != "schedule" or not quote or due is None or due <= time.time()):
        return "--full-force needs a schedule line with a later --at and --quote of the user's order"
    rows = history.load(history.keep(data))
    refs = []
    if quote:
        said = [r for r in rows if r["kind"] in ("you", "answer") and quote in r["text"]]
        if not said:
            return "the user never typed those words; quote a message or a dialog answer exactly"
        refs.append({"row": said[-1]["n"]})
    root = root_of(data)
    for ref in evidence:
        link = resolve(ref, root, rows)
        if not link:
            return f"evidence {ref} does not resolve: give path[:line], a commit, or a pull request"
        refs.append(link)
    if kind == "proposal" and not why:
        return 'a proposal needs --why naming who raised it, for example --why "team: screen reviewer"'
    if not refs and kind != "proposal":
        return "an item needs --quote or --evidence"
    here = ready(data)
    with h.lock(f"book-{h.safe_name(str(here))[-80:]}", timeout=8.0, stale=60.0):
        held = items(here)
        if replaces and not any(i["id"] == replaces for i in held):
            return f"no item {replaces}"
        number = 1 + sum(1 for i in held if i["kind"] == kind)
        made = {"id": f"{KINDS[kind]}-{number}", "kind": kind, "at": time.time(), "sid": data.get("session_id"),
                "text": text, "why": " ".join(why.split())[:LINE], "status": status, "replaces": replaces,
                "refs": refs, "due": due}
        private(here / "items.jsonl", json.dumps(made) + "\n", "a")
    if full_force:
        sprint.switch(root, at)
    render(data)
    return made["id"]


# ---------------------------------------------------------------- LEDGER.md

def link(ref: dict, here, places: dict) -> str:
    if "row" in ref:
        name, at = places.get(str(ref["row"]), ["", 0])
        return f"[r{ref['row']}]({name}#L{at})" if name else f"r{ref['row']}"
    if "file" in ref:
        name = os.path.relpath(ref["file"], here)
        tail = f":{ref['line']}" if ref["line"] else ""
        return f"[{os.path.basename(ref['file'])}{tail}]({name}{f'#L{ref['line']}' if ref['line'] else ''})"
    if "commit" in ref:
        return f"commit {ref['commit']}"
    number = ref["pr"].rsplit("#", 1)[-1].rsplit("/", 1)[-1]
    return f"[PR {number}]({ref['pr']})" if ref["pr"].startswith("https://") else f"PR {number}"


def entry_line(item: dict, here, places: dict) -> str:
    when = dt.datetime.fromtimestamp(item["at"]).strftime("%d/%m")
    status = f" [{item['status']}]" if item["status"] else ""
    why = f" Why: {item['why']}" if item["why"] else ""
    return f"- **{item['id']}**{status} {when} {item['text']}{why} {' '.join(link(r, here, places) for r in item['refs'])}"


def alive(here) -> list[dict]:
    held = items(here)
    gone = {i["replaces"] for i in held if i["replaces"]}
    return [i for i in held if i["id"] not in gone]


def schedule(found: list[dict]) -> list[dict]:
    """The deadlines that are not done, soonest first."""
    return sorted((i for i in found if i["kind"] == "schedule" and i["status"] != "done" and i.get("due")),
                  key=lambda i: i["due"])


def stamp(at: float) -> str:
    return dt.datetime.fromtimestamp(at).strftime("%d/%m %H:%M")


def demand_lines(data: dict, here, places: dict, rows: list[dict]) -> list[str]:
    import orders
    book = orders.read(data.get("cwd"), data.get("transcript_path"))
    out = []
    for order in book["orders"]:
        if order["status"] not in ("open", "unmarked"):
            continue
        said = next((r for r in rows if r["kind"] == "you" and abs(r["at"] - order["at"]) < 1), None)
        where = " " + link({"row": said["n"]}, here, places) if said else ""
        text = order["text"] if len(order["text"]) <= 2 * LINE else order["text"][:2 * LINE] + "..."
        mark = " (not marked yet)" if order["status"] == "unmarked" else ""
        out.append(f"- **O-{order['id']}**{mark} {text}{where}")
    return out


def session_files(here) -> list[str]:
    """The newest files of the project's ignore/ folder, where sessions keep their notes."""
    top = here.parent
    found = []
    for base, dirs, names in os.walk(top):
        below = os.path.relpath(base, top)
        depth = 0 if below == "." else len(below.split(os.sep))
        if depth and (".git" in dirs or ".git" in names):  # a checkout holds code, and walking it takes long
            dirs[:] = []
            continue
        dirs[:] = [] if depth >= NOTE_DEPTH else [
            d for d in dirs if d not in ("ledger", "node_modules", "__pycache__") and not d.startswith(".")]
        found +=[os.path.join(base, n) for n in names if n.endswith((".md", ".tsv", ".txt"))]
        if len(found) > 2000:
            break
    newest = sorted(found, key=os.path.getmtime, reverse=True)[:2 * NEWEST]
    return [f"- [{os.path.relpath(p, top)}]({os.path.relpath(p, here)})" for p in newest]


def render(data: dict) -> str:
    """Write the day files and LEDGER.md. Returns the path of LEDGER.md."""
    import plan
    here = ready(data)
    rows = history.load(history.keep(data))
    with h.lock(f"book-{h.safe_name(str(here))[-80:]}", timeout=8.0, stale=60.0):
        places = write_days(here, rows)
        current = alive(here)

        def of(kind, last=0):
            found = [entry_line(i, here, places) for i in current if i["kind"] == kind]
            return found[-last:] if last else found

        head = ["# Ledger. Read this whole file before any other tool.", "",
                "Read the trail and do not redo finished work. Check a claim against git or the linked text before "
                "you rely on the claim. A link `[rN]` opens the full words; read that one line of the file.",
                f"Add a line with `{h.ctl()} ledger add <{'|'.join(KINDS)}> \"<line>\" --quote \"<the user's "
                "words>\" --evidence <path:line|commit|#PR>`."]
        fixed = [("Capsule", of("summary", NEWEST)), ("The user's rules, word for word", of("rule")),
                 ("Open demands", demand_lines(data, here, places, rows)),
                 ("Plan", plan.ledger_lines(here, places)),
                 ("Schedule", [f"{entry_line(i, here, places)} **due {stamp(i['due'])}**" for i in schedule(current)]),
                 ("Next move", of("next", 1))]
        growing = [("Threads", of("thread")), ("Problems", of("problem", NEWEST)), ("Decisions", of("decision")),
                   ("Proposals from the team, not tasks until the user says so", of("proposal", NEWEST))]
        days = sorted((here / "turns").glob("*.md"), reverse=True)[:NEWEST]
        tail = [("Session files", session_files(here)),
                ("Conversation files", [f"- [{p.name}](turns/{p.name})" for p in days])]
        used = sum(len(x) + 1 for _, lines in fixed + tail for x in lines) + sum(map(len, head)) + 600
        dropped = 0
        while used + sum(len(x) + 1 for _, lines in growing for x in lines) > CAP:
            longest = max(growing, key=lambda part: len(part[1]))[1]
            if not longest:
                break
            longest.pop(0)  # the oldest line of the longest part stays in items.jsonl
            dropped += 1
        out = list(head)
        for title, lines in fixed[:-1] + growing + fixed[-1:] + tail:
            out += ["", f"## {title}", *(lines or ["- none"])]
        if dropped:
            out += ["", f"{dropped} older lines are in [items.jsonl](items.jsonl)."]
        private(here / "LEDGER.md", "\n".join(out) + "\n")
    return str(here / "LEDGER.md")


# ---------------------------------------------------------------- the board

def silent(data: dict, rows: list[dict], now: float) -> list[str]:
    """The sessions this line started whose transcript has been still for a while."""
    mine = history.line_of(history.title_of(data.get("transcript_path"), str(data.get("session_id"))))
    started = {r["text"][len("start session "):] for r in rows
               if r["kind"] == "act" and r["text"].startswith("start session ") and history.line_of(r["title"]) == mine}
    if not started:
        return []
    out = []
    folder_ = os.path.dirname(str(data.get("transcript_path")))
    titles = history.app_titles()
    for sid, title in titles.items():
        if title not in started or history.line_of(title) == mine:
            continue
        try:
            still = (now - os.path.getmtime(os.path.join(folder_, f"{sid}.jsonl"))) / 60
        except OSError:
            continue
        if SILENT_MINUTES < still < SILENT_HOURS * 60:
            out.append((int(still), title.split(":")[0]))
    return [f"{name} {minutes} min" for minutes, name in sorted(out, reverse=True)[:3]]


def board(data: dict, now: float | None = None) -> str:
    """Time, plan slots, open demands, deadlines and silent team leads in one short block."""
    import orders
    import plan
    now = now or time.time()
    root = root_of(data)
    cfg = sprint.settings(str(root))
    clock = sprint.clock(cfg, now) if cfg else f"now {stamp(now)}, no sprint"
    open_ = [o for o in orders.read(data.get("cwd"), data.get("transcript_path"))["orders"]
             if o["status"] in ("open", "unmarked")]
    marked = [o for o in open_ if o["status"] == "open"]
    slots = plan.board(folder(data), now)
    parts_ = [f"harness board: {clock}", *([slots] if slots else []),
              f"open demands {len(marked)}, unmarked {len(open_) - len(marked)}"
              + "".join(f"; O-{o['id']} {o['text'][:45]}" for o in marked[:3])]
    due = schedule(alive(folder(data)))[:3]
    if due:
        parts_.append("due " + "; ".join(f"{'OVERDUE ' if i['due'] < now else ''}{stamp(i['due'])} {i['text'][:40]}"
                                        for i in due))
    quiet = silent(data, history.load(history.record_path(data.get("cwd"), data.get("transcript_path"))), now)
    if quiet:
        parts_.append("silent: " + "; ".join(quiet))
    return f"[{' | '.join(parts_)}]"[:BOARD - 1] + ("]" if len(' | '.join(parts_)) + 2 > BOARD - 1 else "")


def last_report(transcript) -> float:
    try:
        lines, _ = rotation.tail_lines(transcript, 4 * 1024 * 1024)
    except (OSError, TypeError):
        return 0.0
    for entry in rotation.entries(lines):
        if entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        for block in (entry.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use" \
                    and str(block.get("name", "")).endswith("__wrap_up"):
                return history.stamp(entry.get("timestamp"))
    return 0.0


# ---------------------------------------------------------------- the forced read

def member(data: dict) -> bool:
    """Whether this session belongs to an orchestrator line of a project that has a ledger."""
    here = folder(data)
    if not (here / "LEDGER.md").is_file():
        return False
    title = history.title_of(data.get("transcript_path"), str(data.get("session_id")))
    return history.line_of(title) in (h.read_json(here / "state.json", {}) or {}).get("managers", [])


def version(here) -> int:
    return len(items(here))


def scan(state: dict, transcript, target: str) -> None:
    """Follow the new bytes of the transcript: a compaction forgets the read, a whole Read of the ledger counts."""
    try:
        with open(transcript, "rb") as handle:
            if state.get("offset", 0) > os.fstat(handle.fileno()).st_size:
                state["offset"] = 0
            handle.seek(state.get("offset", 0))
            for raw in handle:
                if not raw.endswith(b"\n"):
                    break
                state["offset"] = state.get("offset", 0) + len(raw)
                if b"compact_boundary" not in raw and b"LEDGER.md" not in raw and not state.get("calls"):
                    continue
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue
                if entry.get("isSidechain"):
                    continue
                if entry.get("subtype") == "compact_boundary":
                    state.update(read=False, calls=[])
                content = (entry.get("message") or {}).get("content")
                for block in content if isinstance(content, list) else []:
                    if not isinstance(block, dict):
                        continue
                    given = block.get("input") or {}
                    if block.get("type") == "tool_use" and block.get("name") == "Read" \
                            and os.path.realpath(str(given.get("file_path"))) == target \
                            and not given.get("offset") and not given.get("limit"):
                        state.setdefault("calls", []).append(block.get("id"))
                    elif block.get("type") == "tool_result" and block.get("tool_use_id") in state.get("calls", []):
                        state["calls"].remove(block.get("tool_use_id"))
                        if not block.get("is_error"):
                            state["read"] = True
    except (OSError, TypeError):
        pass


def has_read(data: dict) -> bool:
    here = folder(data)
    sid = str(data.get("session_id"))
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        state = ctx.session.setdefault("book", {})
        before = state.get("read", False)
        scan(state, data.get("transcript_path"), os.path.realpath(here / "LEDGER.md"))
        if state.get("read") and not before:
            state["version"] = version(here)
        # A waiting successor read at its start. It reads again if lines were added before its first work.
        if state.get("read") and not state.get("worked") and state.get("version") != version(here):
            state["read"] = False
        ctx.save()
        return bool(state.get("read"))


def gate(data: dict) -> str:
    """The reason to refuse this call, or nothing."""
    tool = data.get("tool_name")
    if data.get("agent_id") or tool == "ToolSearch" or not member(data):
        return ""
    target = os.path.realpath(folder(data) / "LEDGER.md")
    if tool == "Read" and os.path.realpath(str((data.get("tool_input") or {}).get("file_path"))) == target:
        return ""
    if has_read(data):
        sid = str(data.get("session_id"))
        with h.lock(sid):
            ctx = ledger.Ctx(sid)
            ctx.session.setdefault("book", {})["worked"] = True
            ctx.save()
        return unsourced(data)
    return (f"harness ledger: read {target} with the Read tool, the whole file (no offset or limit), before any "
            "other tool. The file holds the user's rules, the open demands and the decisions so far.")


def unsourced(data: dict) -> str:
    """During a sprint, a task the line gives to another session names where the task comes from."""
    if not str(data.get("tool_name")).endswith(SENDS) or not sprint.settings(str(root_of(data))):
        return ""
    given = data.get("tool_input") or {}
    text = str(given.get("message") or given.get("prompt") or "")
    if len(text) < TASK_CHARS or re.search(r"\bsource:", text, re.I):
        return ""
    return ("harness ledger: name the source of this task with 'Source:' followed by the user's words, a decision "
            "number, an acceptance row, or 'team: <who>'. An idea that only the team raised is not a task: file the "
            f"idea with `{h.ctl()} ledger add proposal \"<idea>\" --why \"team: <who>\"` and do not assign the idea.")


# ---------------------------------------------------------------- the turn end

def waiting(data: dict) -> bool:
    """A spare that only said it is ready: titled as a standby, no tool used yet, and no message handed it the role."""
    title = history.title_of(data.get("transcript_path"), str(data.get("session_id")))
    return "standby" in title.lower() and "<cross-session-message" not in str(data.get("prompt") or "") \
        and not ledger.Ctx(str(data.get("session_id"))).session.get("cwd")  # the tool gate sets it


def check(data: dict) -> str:
    """The reason to refuse the turn end: an unread ledger, or a decision or commit without a line."""
    import ask
    import plan
    if data.get("agent_id"):
        return ""
    render(data)
    if not member(data) or waiting(data):
        return ""
    sid = str(data.get("session_id"))
    unread = not has_read(data) and ask.turn(data.get("transcript_path"))[3]  # the user started the turn
    planned = plan.mine(data) and bool(plan.open_slots(plan.state(folder(data))))
    rows = history.load(history.record_path(data.get("cwd"), data.get("transcript_path")))
    added = [i["at"] for i in items(folder(data)) if i["sid"] == sid and not i["kind"].startswith("slot")]
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        state = ctx.session.setdefault("book", {})
        since = state.setdefault("noted", ctx.session.get("first_seen") or time.time() - 600)
        due = [r for r in rows if r["sid"] == sid and r["at"] > since
               and (r["kind"] == "answer" or r["kind"] == "act" and DUE.match(r["text"]))]
        missing = bool(due) and not any(at >= due[0]["at"] for at in added)
        # During a sprint the user gets a status at least this often. "stop" from the user pauses the rule, and a
        # session that stood down owes no status. With a plan, the hook shows the status itself.
        state_now = ctx.session.get("sprint", {})
        late = bool(sprint.settings(str(root_of(data)))) and not planned \
            and not (state_now.get("paused") or state_now.get("stood_down")) \
            and time.time() - last_report(data.get("transcript_path")) > REPORT_MINUTES * 60
        state["asks"] = state.get("asks", 0) + 1 if missing or unread or late else 0
        if not (missing or unread or late) or state["asks"] > ASKS:
            state.update(noted=time.time(), asks=0)
            ctx.save()
            return ""
        ctx.save()
    if unread:
        return f"harness ledger: read {folder(data) / 'LEDGER.md'} completely, then answer."
    if late and not missing:
        return (f"harness sprint: the user had no status for {REPORT_MINUTES} minutes. {board(data)} Give the status "
                "in the wrap_up recap: what moved, what is open, what comes next. Then end the turn.")
    named = "; ".join(r["text"][:80] for r in due[:3])
    return (f"harness ledger: this turn holds a dialog answer, a commit or a pull request with no ledger line "
            f"({named}). Add one with `{h.ctl()} ledger add decision|thread \"<line>\" --quote \"<words>\" "
            "--evidence <path:line|commit|#PR>`.")


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if h.gates_off() or action not in ("brief", "gate", "check"):
        return 0
    data = h.read_stdin_json()
    if not data.get("session_id") or data.get("agent_id"):
        return 0
    if action == "gate":
        reason = gate(data)
        if reason:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                     "permissionDecisionReason": reason}}))
    elif action == "check":
        rows = history.load(history.keep(data))
        if any(r.get("kind") == "report" for r in rows):  # one session works alone: no ledger
            import plan
            reason = "\n".join(part for part in (check(data), plan.check(data)) if part)
            shown = "" if reason else plan.report(data)  # a refused turn goes on, so its status comes later
            if reason:
                print(json.dumps({"decision": "block", "reason": reason}))
            elif shown:
                print(json.dumps({"systemMessage": shown}))
    else:
        rows = history.load(history.keep(data))
        if any(r.get("kind") == "report" for r in rows):
            # A message gets the board only. The files are rebuilt at a session start and at the turn end.
            path = render(data) if data.get("hook_event_name") == "SessionStart" else ""
            title = history.title_of(data.get("transcript_path"), str(data.get("session_id")))
            if not title or history.line_of(title) in history.managers(rows) and (path or not waiting(data)):
                if path:
                    print(f"[harness ledger: read {path} completely with the Read tool before any other tool. The "
                          "hooks refuse other tools until the file is read.]")
                print(board(data))
    return 0


if __name__ == "__main__":
    h.hook_safe(main)
